# -*- coding: utf-8 -*-
"""消息提醒：QQ / 微信 / 邮件。

三个来源：
  A. 轮询 Windows 通知数据库 wpndatabase.db（只读），新出现的 toast 按 PrimaryId 前缀映射。
  B. UI 收到 HSHELL_FLASH 时调用 on_flash(hwnd)，按进程名映射（8 秒内同类去重）。
  C. 邮件兜底：每 20 秒检查 Thunderbird 各账户 INBOX mbox 文件是否变大。

隐私：不对外暴露消息正文；邮件连发件人都不带。QQ/微信 仅可选带 "sender"（toast 第一行文字）。
"""
from __future__ import annotations

import configparser
import ctypes
import os
import re
import sqlite3
import threading
import time
from ctypes import wintypes
from pathlib import Path

from PySide6 import QtCore

from wisland.core.bg import launch, run_bg, ui
from wisland.core.config import cfg, expand

WPN_DB = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Windows\Notifications\wpndatabase.db")
POLL_MS = 1500
MAIL_FILE_MS = 20_000
FLASH_DEDUPE_S = 8.0
MAIL_TOAST_GRACE_S = 60.0
HISTORY_MAX = 50

_FILETIME_EPOCH_DIFF = 116444736000000000  # 1601 -> 1970，单位 100ns


def filetime_to_epoch(ft) -> float:
    try:
        ft = int(ft)
    except (TypeError, ValueError):
        return time.time()
    if ft <= 0:
        return time.time()
    return (ft - _FILETIME_EPOCH_DIFF) / 1e7


_TEXT_RE = re.compile(r"<text\b[^>]*>(.*?)</text>", re.S | re.I)


def toast_all_texts(payload) -> list[str]:
    """提取 toast XML 中所有 <text> 文本段落。"""
    try:
        s = payload.decode("utf-8", "replace") if isinstance(payload, (bytes, bytearray)) else str(payload or "")
        out = []
        for m in _TEXT_RE.finditer(s):
            t = re.sub(r"<[^>]+>", "", m.group(1))
            t = (t.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
                 .replace("&apos;", "'").replace("&amp;", "&")).strip()
            if t:
                out.append(t)
        return out
    except Exception:  # noqa: BLE001
        return []


def toast_first_text(payload) -> str:
    """toast XML 的第一个 <text>（通常是发送者 / 群名）。解析失败返回空串。"""
    texts = toast_all_texts(payload)
    return texts[0][:40] if texts else ""


# ---------------- hwnd -> exe ----------------

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                  ctypes.POINTER(wintypes.DWORD)]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _hwnd_title(hwnd: int) -> str:
    try:
        buf = ctypes.create_unicode_buffer(256)
        if _user32.GetWindowTextW(wintypes.HWND(int(hwnd)), buf, 256):
            return buf.value.strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


_IGNORED_TOAST_PREFIXES = (
    "Windows.SystemToast.SecurityAndMaintenance",
    "Windows.SystemToast.StartupApp",
    "Windows.SystemToast.AutoPlay",
    "Microsoft.Windows.Shell.RunDialog",
)


def _clean_app_name(primary: str) -> str:
    """把 Windows Notification PrimaryId 整理成易读软件名。"""
    s = str(primary or "").strip()
    if not s:
        return "系统通知"
    # 文件路径形式（如 D:\Weixin\Weixin.exe 或 {GUID}\app.exe）
    if "\\" in s or "/" in s:
        base = os.path.basename(s.replace("/", "\\"))
        return base[:-4] if base.lower().endswith(".exe") else (base or "应用")
    # UWP 包名形式（如 Telegram.TelegramDesktop_xxx!App）
    head = s.split("!")[0].split("_")[0]
    parts = [p for p in head.split(".") if p and p.lower() not in ("com", "org", "net", "app", "desktop", "squirrel", "microsoft", "windows")]
    name = parts[-1] if parts else head
    return name[:20] or "应用"


def exe_of_hwnd(hwnd: int) -> str:
    """窗口句柄 -> 小写 exe 文件名（失败返回空串）。"""
    try:
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(wintypes.HWND(int(hwnd)), ctypes.byref(pid))
        if not pid.value:
            return ""
        h = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if h:
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(1024)
                if _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    return os.path.basename(buf.value).lower()
            finally:
                _kernel32.CloseHandle(h)
        try:
            import psutil
            return psutil.Process(pid.value).name().lower()
        except Exception:  # noqa: BLE001
            return ""
    except Exception:  # noqa: BLE001
        return ""


# ---------------- Thunderbird ----------------

def thunderbird_profile() -> Path | None:
    root = Path(os.path.expandvars(r"%APPDATA%\Thunderbird"))
    ini = root / "profiles.ini"
    if not ini.exists():
        return None
    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read(ini, encoding="utf-8")
    except Exception:  # noqa: BLE001
        return None
    cand: list[tuple[str, bool]] = []
    for sec in cp.sections():
        if sec.lower().startswith("install") and cp[sec].get("default"):
            cand.append((cp[sec]["default"], True))
    for sec in cp.sections():
        s = cp[sec]
        if sec.lower().startswith("profile") and s.get("path") and s.get("default") == "1":
            cand.append((s["path"], s.get("isrelative", "1") == "1"))
    for sec in cp.sections():
        s = cp[sec]
        if sec.lower().startswith("profile") and s.get("path"):
            cand.append((s["path"], s.get("isrelative", "1") == "1"))
    for path, rel in cand:
        p = (root / path) if rel else Path(path)
        if (p / "ImapMail").is_dir() or (p / "Mail").is_dir():
            return p
    return None


def inbox_files(profile: Path) -> list[Path]:
    out = []
    for sub in ("ImapMail", "Mail"):
        base = profile / sub
        if not base.is_dir():
            continue
        for dirpath, _dirs, files in os.walk(base):
            for f in files:
                if f in ("INBOX", "Inbox"):
                    out.append(Path(dirpath) / f)
    return out


# ---------------- service ----------------

class NotifyService(QtCore.QObject):
    notified = QtCore.Signal(dict)        # {kind, name, source:'toast'|'flash'|'file', time, [sender], [body]}
    counts_changed = QtCore.Signal(dict)  # {kind: n}
    code_detected = QtCore.Signal(str, str)  # (code, source_name)

    def __init__(self, parent=None):
        super().__init__(parent)
        ui(lambda: None)  # 让 bg 的 invoker 在主线程创建（否则 on_done 回调发不回来）
        self.counts: dict[str, int] = {}
        self.history: list[dict] = []
        self._recent_codes: dict[str, float] = {}
        self._last_by_kind: dict[str, float] = {}
        self._last_mail_toast = 0.0
        self._max_id: int | None = None
        self._busy = False
        self._mail_busy = False
        self._lock = threading.Lock()
        self._inbox_state: dict[str, tuple[int, float]] | None = None
        self._profile: Path | None = None
        self._running = False

        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._tick)
        self._mail_timer = QtCore.QTimer(self)
        self._mail_timer.setInterval(MAIL_FILE_MS)
        self._mail_timer.timeout.connect(self._mail_tick)

    # ---------- lifecycle ----------
    def start(self):
        self._running = True
        self._timer.start()
        self._mail_timer.start()
        self._tick()
        self._mail_tick()

    def stop(self):
        self._running = False
        self._timer.stop()
        self._mail_timer.stop()

    # ---------- public ----------
    def clear(self, kind: str):
        if self.counts.get(kind):
            self.counts[kind] = 0
            self.counts_changed.emit(dict(self.counts))

    def open(self, kind: str):
        path = cfg.get(f"notify.open.{kind}") or next(
            (exe for exe, m in (cfg.get("notify.flash_processes") or {}).items() if m.get("kind") == kind), "")
        if path:
            opener = getattr(self, "opener", None)     # app.py 注入：已打开则切换窗口
            if opener is not None:
                opener(expand(path))
            else:
                launch(expand(path))
        self.clear(kind)

    def on_flash(self, hwnd: int):
        try:
            ihwnd = int(hwnd)
            exe = exe_of_hwnd(ihwnd)
            if not exe:
                return
            now = time.time()
            m = (cfg.get("notify.flash_processes") or {}).get(exe)
            if m:
                kind = m.get("kind", exe)
                if now - self._last_by_kind.get(kind, 0) < FLASH_DEDUPE_S:
                    return
                self._emit({"kind": kind, "name": m.get("name", kind), "source": "flash",
                            "hwnd": ihwnd, "exe": exe, "time": now})
                return
            if not cfg.get("notify.all_apps", True):
                return
            # 跳过前台窗口和自身进程
            if _user32.GetForegroundWindow() == ihwnd:
                return
            pid = wintypes.DWORD(0)
            _user32.GetWindowThreadProcessId(wintypes.HWND(ihwnd), ctypes.byref(pid))
            if pid.value == os.getpid():
                return
            kind = f"app:{exe}"
            if now - self._last_by_kind.get(kind, 0) < FLASH_DEDUPE_S:
                return
            title = _hwnd_title(ihwnd)
            app_name = exe[:-4] if exe.lower().endswith(".exe") else exe
            self._emit({
                "kind": kind,
                "name": app_name[:20],
                "sender": title[:40] if title else "有新提醒",
                "source": "flash",
                "hwnd": ihwnd,
                "exe": exe,
                "time": now,
            })
        except Exception:  # noqa: BLE001
            pass

    def _fg_kind(self) -> str:
        """返回当前前台窗口对应的消息类型（qq / wechat / mail），无匹配返回空串。"""
        try:
            fg = ctypes.windll.user32.GetForegroundWindow()
            if not fg:
                return ""
            exe = exe_of_hwnd(int(fg))
            if not exe:
                return ""
            m = (cfg.get("notify.flash_processes") or {}).get(exe)
            return str(m.get("kind") or "") if isinstance(m, dict) else ""
        except Exception:  # noqa: BLE001
            return ""

    # ---------- internal ----------
    def _emit(self, d: dict):
        kind = d["kind"]
        self._last_by_kind[kind] = time.time()
        if kind == "mail":
            d.pop("sender", None)
            if d.get("source") == "toast":
                self._last_mail_toast = time.time()
        self.history.insert(0, d)
        del self.history[HISTORY_MAX:]
        # 如果用户此刻正在前台使用该应用聊天/看邮件，直接视为已读，不再亮未读红点
        if self._fg_kind() == kind:
            self.clear(kind)
            return
        self.counts[kind] = self.counts.get(kind, 0) + 1
        self.notified.emit(d)
        self.counts_changed.emit(dict(self.counts))

    @staticmethod
    def _map_handler(primary: str, apps: dict):
        # 前缀后必须是结尾或非字母数字（'ThunderbirdToast-990…' 命中，'QQExtension_…' 不命中）
        for prefix, m in apps.items():
            if primary and primary.startswith(prefix):
                rest = primary[len(prefix):]
                if not rest or not rest[0].isalnum():
                    return m
        return None

    def _tick(self):
        if any(self.counts.values()):
            fg_k = self._fg_kind()
            if fg_k and self.counts.get(fg_k):
                self.clear(fg_k)
        if self._busy or not self._running:
            return
        self._busy = True
        run_bg(self._poll_db, on_done=self._on_rows, on_error=lambda e: setattr(self, "_busy", False))

    def _query(self, sql: str, args=()):
        uri = "file:" + WPN_DB.replace("\\", "/") + "?mode=ro"
        last = None
        for _ in range(4):
            try:
                con = sqlite3.connect(uri, uri=True, timeout=1.0)
                try:
                    return con.execute(sql, args).fetchall()
                finally:
                    con.close()
            except sqlite3.OperationalError as e:
                last = e
                if "locked" in str(e).lower() or "busy" in str(e).lower():
                    time.sleep(0.15)
                    continue
                raise
        raise last  # type: ignore[misc]

    def _poll_db(self):
        if not os.path.exists(WPN_DB):
            return []
        if self._max_id is None:
            r = self._query("SELECT MAX(Id) FROM Notification")
            self._max_id = int(r[0][0] or 0) if r else 0
            return []
        rows = self._query(
            "SELECT n.Id, h.PrimaryId, n.ArrivalTime, n.Type, n.Payload FROM Notification n "
            "JOIN NotificationHandler h ON h.RecordId = n.HandlerId WHERE n.Id > ? ORDER BY n.Id",
            (self._max_id,))
        if rows:
            self._max_id = max(int(r[0]) for r in rows)
        return rows

    def _on_rows(self, rows):
        self._busy = False
        if not rows:
            return
        from .reminders import extract_verification_code
        apps = cfg.get("notify.toast_apps") or {}
        now = time.time()
        code_on = bool(cfg.get("reminders.code_enabled", True))
        for _id, primary, arrival, ntype, payload in rows:
            try:
                if str(ntype or "").lower() not in ("toast", ""):
                    continue
                texts = toast_all_texts(payload)
                m = self._map_handler(str(primary or ""), apps)
                if code_on and texts:
                    code = extract_verification_code(" ".join(texts))
                    if code and now - self._recent_codes.get(code, 0.0) > 30.0:
                        self._recent_codes[code] = now
                        src = (m.get("name") if m else "") or str(primary or "").split("!")[0].split(".")[-1] or "系统通知"
                        self.code_detected.emit(code, src[:20])
                if not m:
                    if not cfg.get("notify.all_apps", True) or not texts:
                        continue
                    prim = str(primary or "")
                    if any(prim.startswith(p) for p in _IGNORED_TOAST_PREFIXES) or "wisland" in prim.lower():
                        continue
                    app_name = _clean_app_name(prim)
                    d = {
                        "kind": f"app:{app_name.lower()}",
                        "name": app_name,
                        "sender": texts[0][:40],
                        "body": " ".join(texts[1:])[:100] if len(texts) > 1 else "",
                        "source": "toast",
                        "primary": prim,
                        "time": filetime_to_epoch(arrival),
                    }
                    self._emit(d)
                    continue
                kind = m.get("kind", "other")
                d = {"kind": kind, "name": m.get("name", kind), "source": "toast",
                     "primary": str(primary or ""), "time": filetime_to_epoch(arrival)}
                if kind in ("qq", "wechat") and texts:
                    d["sender"] = texts[0][:40]
                elif kind in ("feishu", "dingtalk") and texts:
                    d["sender"] = texts[0][:40]
                    if len(texts) > 1:
                        d["body"] = " ".join(texts[1:])[:120]
                self._emit(d)
            except Exception:  # noqa: BLE001
                continue

    # ---------- recent (debug / test) ----------
    def recent_mapped(self, n: int = 3) -> list[dict]:
        """数据库里最近 n 条已映射通知（阻塞，供测试；不含正文）。"""
        apps = cfg.get("notify.toast_apps") or {}
        rows = self._query(
            "SELECT n.Id, h.PrimaryId, n.ArrivalTime, n.Type, n.Payload FROM Notification n "
            "JOIN NotificationHandler h ON h.RecordId = n.HandlerId ORDER BY n.Id DESC LIMIT 500")
        out = []
        for _id, primary, arrival, ntype, payload in rows:
            m = self._map_handler(str(primary or ""), apps)
            if m and str(ntype or "").lower() == "toast":
                d = {"id": _id, "kind": m.get("kind"), "time": filetime_to_epoch(arrival),
                     "sender_len": len(toast_first_text(payload))}
                out.append(d)
                if len(out) >= n:
                    break
        return out

    # ---------- mail file fallback ----------
    def _mail_tick(self):
        if self._mail_busy or not self._running:
            return
        self._mail_busy = True
        run_bg(self._scan_inbox, on_done=self._on_inbox, on_error=lambda e: setattr(self, "_mail_busy", False))

    def _scan_inbox(self):
        if self._profile is None:
            self._profile = thunderbird_profile()
        if self._profile is None:
            return None
        st = {}
        for p in inbox_files(self._profile):
            try:
                s = p.stat()
                st[str(p)] = (s.st_size, s.st_mtime)
            except OSError:
                continue
        return st

    def _on_inbox(self, st):
        self._mail_busy = False
        if st is None:
            return
        prev = self._inbox_state
        self._inbox_state = st
        if prev is None:
            return
        grew = any(path in prev and size > prev[path][0] for path, (size, _m) in st.items())
        if grew and time.time() - self._last_mail_toast > MAIL_TOAST_GRACE_S:
            m = (cfg.get("notify.toast_apps") or {}).get("ThunderbirdToast") or {}
            self._emit({"kind": "mail", "name": m.get("name", "邮件"), "source": "file", "time": time.time()})
