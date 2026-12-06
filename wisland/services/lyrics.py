# -*- coding: utf-8 -*-
"""歌词：优先使用网易云音乐（含翻译），缺少时间轴歌词时回退到 LRCLIB。

- 网易云（读本地日志得到歌曲 id）：直接按 id 取歌词
- 其它播放器（QQ 音乐、Spotify、浏览器等）：按「歌名 + 歌手」搜索，取时长最接近的一首

信号 ready(key)：某首歌的歌词取到了（或确认没有），界面收到后重新查询 line()。
"""
from __future__ import annotations

import bisect
import re
import threading
import time
import unicodedata

import httpx
from PySide6 import QtCore

from wisland.core.bg import run_bg, ui
from wisland.core.config import cfg

API = "https://music.163.com/api"
HEADERS = {"Referer": "https://music.163.com/", "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
_TS = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
# 开头的制作信息（作词 / 作曲 / 编曲 …）不当作歌词显示
_CREDIT = re.compile(r"^\s*[^\s:：]{1,12}\s*[:：]")
# 网络失败（超时、代理不可用）不当成“这首歌没有歌词”：先冷却，再重试几次
RETRY_DELAY = 15.0
MAX_TRIES = 3


def _name(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def parse_lrc(text: str) -> list[tuple[float, str]]:
    out = []
    for raw in (text or "").splitlines():
        stamps = list(_TS.finditer(raw))
        if not stamps:
            continue
        body = raw[stamps[-1].end():].strip()
        for m in stamps:
            frac = m.group(3) or "0"
            t = int(m.group(1)) * 60 + int(m.group(2)) + int(frac) / (10 ** len(frac))
            out.append((t, body))
    out.sort(key=lambda x: x[0])
    # 去掉开头连续的制作信息行
    i = 0
    while i < len(out) and (not out[i][1] or (out[i][0] < 40 and _CREDIT.match(out[i][1]))):
        i += 1
    return out[i:]


_YRC_LINE = re.compile(r"^\[(\d+),(\d+)\](.*)$")
_YRC_WORD = re.compile(r"\((\d+),(\d+),\d+\)([^(]*)")


def parse_yrc(text: str) -> tuple[list[tuple[float, str]], list[list[tuple[float, float, str]]]]:
    """解析网易云 YRC 逐字歌词，返回 (lines[(start_s, full_text)], words_per_line[[(w_start_s, w_dur_s, word)]])。"""
    rows = []
    for raw in (text or "").splitlines():
        m = _YRC_LINE.match(raw.strip())
        if not m:
            continue
        t0 = int(m.group(1)) / 1000.0
        body = m.group(3)
        words = []
        buf = []
        for wm in _YRC_WORD.finditer(body):
            ws = int(wm.group(1)) / 1000.0
            wd = max(0.02, int(wm.group(2)) / 1000.0)
            wtxt = wm.group(3)
            if wtxt:
                words.append((ws, wd, wtxt))
                buf.append(wtxt)
        full = "".join(buf).strip()
        if full:
            rows.append((t0, full, words))
    rows.sort(key=lambda x: x[0])
    i = 0
    while i < len(rows) and (not rows[i][1] or (rows[i][0] < 40 and _CREDIT.match(rows[i][1]))):
        i += 1
    rows = rows[i:]
    return [(t, s) for t, s, _ in rows], [w for _, _, w in rows]


class Lyrics:
    def __init__(self, lines: list[tuple[float, str]], trans: list[tuple[float, str]],
                 words: list[list[tuple[float, float, str]]] | None = None, duration: float = 0.0):
        self.times = [t for t, _ in lines]
        self.lines = [s for _, s in lines]
        self.words = words if words and len(words) == len(lines) else None
        self.duration = float(duration or 0.0) or ((self.times[-1] + 6.0) if self.times else 0.0)
        tmap = {round(t, 1): s for t, s in trans if s}
        self.trans = [tmap.get(round(t, 1), "") for t in self.times]

    def __bool__(self):
        return bool(self.lines)

    def at(self, pos: float) -> tuple[int, str, str]:
        """-> (行号, 歌词, 翻译)；还没到第一行时行号为 -1。"""
        i = bisect.bisect_right(self.times, pos + 0.15) - 1
        if i < 0:
            return -1, "", ""
        return i, self.lines[i], self.trans[i]

    def progress_at(self, pos: float) -> tuple[int, str, str, float]:
        """-> (行号, 歌词, 翻译, 逐字进度 0..1)。优先使用 YRC 逐字时间戳，否则按行时长平滑插值。"""
        i, line, tr = self.at(pos)
        if i < 0 or not line:
            return -1, "", "", 0.0
        if self.words and self.words[i]:
            ws = self.words[i]
            total_chars = sum(len(w) for _, _, w in ws) or 1
            done_chars = 0.0
            for start_s, dur_s, wtxt in ws:
                if pos >= start_s + dur_s:
                    done_chars += len(wtxt)
                elif pos > start_s:
                    done_chars += len(wtxt) * ((pos - start_s) / dur_s)
                    break
                else:
                    break
            return i, line, tr, max(0.0, min(1.0, done_chars / total_chars))
        t0 = self.times[i]
        t1 = self.times[i + 1] if i + 1 < len(self.times) else t0 + 4.5
        dur = max(1.2, min(8.0, t1 - t0))
        frac = max(0.0, min(1.0, (pos - t0) / dur))
        return i, line, tr, frac


class LyricsService(QtCore.QObject):
    ready = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        ui(lambda: None)
        self._client = httpx.Client(timeout=httpx.Timeout(8.0, connect=4.0), headers=HEADERS)
        self._cache: dict[str, Lyrics | None] = {}
        self._pending: set[str] = set()
        self._tries: dict[str, int] = {}        # 网络失败次数
        self._retry_at: dict[str, float] = {}   # 下一次允许重试的时间
        self._lock = threading.Lock()

    @staticmethod
    def key(m: dict) -> str:
        if m.get("song_id"):
            return "id:" + str(m["song_id"])
        return "q:" + repr((m.get("title"), m.get("artist"), m.get("album"), round(m.get("duration") or 0)))

    def get(self, m: dict) -> Lyrics | None:
        """返回已缓存的歌词；没有时在后台获取，取到后发 ready(key)。"""
        if not cfg.get("media.lyrics", True) or not m.get("title"):
            return None
        k = self.key(m)
        with self._lock:
            if k in self._cache:
                return self._cache[k]
            if k in self._pending:
                return None
            if self._tries.get(k, 0) >= MAX_TRIES or time.monotonic() < self._retry_at.get(k, 0.0):
                return None
            self._pending.add(k)
        run_bg(self._fetch, dict(m), on_done=lambda res, k=k: self._done(k, res),
               on_error=lambda e, k=k: self._failed(k))
        return None

    def _done(self, k: str, res):
        with self._lock:
            self._pending.discard(k)
            self._tries.pop(k, None)
            self._retry_at.pop(k, None)
            self._cache[k] = res
            if len(self._cache) > 200:
                self._cache.pop(next(iter(self._cache)))
        self.ready.emit(k)

    def _failed(self, k: str):
        """网络失败：按次数冷却后重试，重试用尽才把这首歌记为没有歌词。"""
        with self._lock:
            self._pending.discard(k)
            tries = self._tries.get(k, 0) + 1
            self._tries[k] = tries
            if tries >= MAX_TRIES:
                self._retry_at.pop(k, None)
                self._cache[k] = None
                if len(self._cache) > 200:
                    self._cache.pop(next(iter(self._cache)))
            else:
                self._retry_at[k] = time.monotonic() + RETRY_DELAY * tries

    # ---------------- 网络 ----------------
    def _fetch(self, m: dict) -> Lyrics | None:
        try:
            lyrics = self._netease(m)
        except (httpx.HTTPError, ValueError):
            lyrics = None
        return lyrics or self._lrclib(m)

    def _netease(self, m: dict) -> Lyrics | None:
        sid = str(m.get("song_id") or "") or self._search(m)
        if not sid:
            return None
        r = self._client.get(API + "/song/lyric", params={"id": sid, "lv": 1, "tv": -1, "yv": 1})
        r.raise_for_status()
        j = r.json()
        if j.get("nolyric") or j.get("uncollected"):
            return None
        trans = parse_lrc((j.get("tlyric") or {}).get("lyric", ""))
        dur = float(m.get("_found_duration") or m.get("duration") or 0.0)
        yrc_raw = (j.get("yrc") or {}).get("lyric", "")
        if yrc_raw:
            ylines, ywords = parse_yrc(yrc_raw)
            if ylines:
                return Lyrics(ylines, trans, ywords, duration=dur)
        lines = parse_lrc((j.get("lrc") or {}).get("lyric", ""))
        lyr = Lyrics(lines, trans, duration=dur)
        return lyr if lyr else None

    def _search(self, m: dict) -> str:
        dur = float(m.get("duration") or 0)
        artist = (m.get("artist") or "").strip()
        if dur > 0 and not (30 <= dur <= 15 * 60):
            return ""  # 避免把很长的视频误配为歌曲
        if dur <= 0 and not artist:
            return ""  # 无时长且无歌手信息时（多为浏览器视频）不搜索
        title = re.sub(r"\s*[\(（\[【].*?[\)）\]】]\s*", " ", m.get("title") or "").strip() or m.get("title", "")
        q = f"{title} {artist}".strip()
        r = self._client.get(API + "/search/get/web", params={"s": q, "type": 1, "limit": 8})
        r.raise_for_status()
        songs = ((r.json().get("result") or {}).get("songs")) or []
        names = {_name(title), _name(m.get("title"))}
        matches = []
        for idx, song in enumerate(songs):
            if not song.get("id") or _name(song.get("name")) not in names:
                continue
            sdur = float(song.get("duration") or 0) / 1000.0
            if dur > 0:
                delta = abs(sdur - dur)
                if delta <= 8:
                    matches.append((delta, str(song["id"]), sdur))
            else:
                matches.append((float(idx), str(song["id"]), sdur))
        if not matches:
            return ""
        _, best_id, best_dur = min(matches)
        if best_dur > 0:
            m["_found_duration"] = best_dur
        return best_id

    def _lrclib(self, m: dict) -> Lyrics | None:
        dur = float(m.get("duration") or 0)
        artist = m.get("artist") or ""
        if not artist.strip() or not (30 <= dur <= 15 * 60):
            return None
        params = {"track_name": m["title"], "artist_name": artist}
        response = self._client.get("https://lrclib.net/api/search", params=params,
                                    headers={"User-Agent": "Wisland (https://github.com/AsamiAkito/wisland)",
                                             "Referer": "https://lrclib.net/"})
        response.raise_for_status()
        matches = []
        for record in response.json():
            if (_name(record.get("trackName")) != _name(m["title"])
                    or _name(record.get("artistName")) != _name(artist)):
                continue
            delta = abs((record.get("duration") or 0) - dur)
            if delta <= 8:
                same_album = _name(record.get("albumName")) == _name(m.get("album"))
                matches.append((not same_album, delta, record))
        for _, _, record in sorted(matches, key=lambda item: item[:2]):
            lines = parse_lrc(record.get("syncedLyrics"))
            if lines:
                return Lyrics(lines, [])
        return None
