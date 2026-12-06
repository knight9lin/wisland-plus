# -*- coding: utf-8 -*-
"""基于 Gemini 多模态 API 的英语 / 日语实时语音识别 + 翻译流水线（免下载本地模型）。"""
from __future__ import annotations

import base64
import collections
import io
import json
import queue
import threading
import time
import uuid
import wave
from concurrent.futures import ThreadPoolExecutor

import httpx
import numpy as np
from PySide6 import QtCore

from .audio import AudioCapture, normalize_gain
from .http_util import make_client
from .segment import Segment

GEMINI_API = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


def _pcm_to_wav_b64(samples: np.ndarray, sr: int = 16000) -> str:
    norm = normalize_gain(samples)
    pcm = np.clip(norm * 32767.0, -32768, 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _prompt_for(lang: str, context: list[str]) -> str:
    lang_name = "英语" if lang == "en" else "日语"
    ctx_txt = ("\n参考上文（仅用于理解语境，不要重复翻译）：\n" + "\n".join(context[-3:])) if context else ""
    return (
        f"请听这段{lang_name}音频，识别说话内容并翻译成自然口语化的简体中文字幕。{ctx_txt}\n"
        "严格只输出一个 JSON 对象，不要包含 Markdown 代码块或任何多余文字，格式为：\n"
        '{"src": "识别出的原文", "zh": "简体中文译文"}\n'
        '如果音频里没有人声或只是音乐/噪声，返回 {"src": "", "zh": ""}。'
    )


def _parse_json_reply(text: str) -> tuple[str, str]:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`").lstrip("json").strip()
    a, b = text.find("{"), text.rfind("}")
    if a >= 0 and b > a:
        try:
            obj = json.loads(text[a:b + 1])
            return str(obj.get("src") or "").strip(), str(obj.get("zh") or "").strip()
        except ValueError:
            pass
    return "", text


class GeminiLivePipeline(QtCore.QThread):
    """系统回环音频 → 能量断句 → Gemini 实时识别并翻译（支持英语 / 日语）。"""

    sig_status = QtCore.Signal(str)
    sig_error = QtCore.Signal(str)
    sig_partial = QtCore.Signal(str)
    sig_segment = QtCore.Signal(object)
    sig_live_zh = QtCore.Signal(str, str)
    sig_final_zh = QtCore.Signal(str, str)
    sig_level = QtCore.Signal(float)

    def __init__(self, api_key: str, lang: str = "ja", model: str = DEFAULT_GEMINI_MODEL, parent=None):
        super().__init__(parent)
        self.api_key = api_key.strip()
        self.lang = "en" if lang == "en" else "ja"
        self.model = (model or DEFAULT_GEMINI_MODEL).strip()
        self._stop = threading.Event()
        self._queue: queue.Queue = queue.Queue(maxsize=200)
        self._capture: AudioCapture | None = None
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="gemini-live")
        self._client = make_client("https://generativelanguage.googleapis.com", timeout=25.0)
        self._ctx: list[str] = []
        self._ctx_lock = threading.Lock()
        self.clips: collections.OrderedDict = collections.OrderedDict()
        self._clips_lock = threading.Lock()

    def get_clip(self, sid: str):
        with self._clips_lock:
            return self.clips.get(sid)

    def stop(self, max_wait: float = 1.5):
        self._stop.set()
        if self._capture:
            self._capture.stop()
        self.wait(int(max_wait * 1000))

    def _on_audio(self, chunk: np.ndarray, rms: float):
        if self._stop.is_set():
            return
        try:
            self._queue.put_nowait((chunk, rms))
        except queue.Full:
            pass

    def run(self):
        try:
            self._capture = AudioCapture(self._on_audio, source="loopback", block_ms=80)
            self._capture.start()
            label = "英语" if self.lang == "en" else "日语"
            self.sig_status.emit(f"Gemini {label}实时翻译中…")

            pre_roll: collections.deque = collections.deque(maxlen=6)   # ~0.48s 预卷
            buf: list[np.ndarray] = []
            speaking = False
            silence_s = 0.0
            speech_s = 0.0
            lvl_i = 0
            thresh = 0.012
            min_speech = 0.45
            end_silence = 0.50
            max_seg = 7.5

            while not self._stop.is_set():
                try:
                    chunk, rms = self._queue.get(timeout=0.15)
                except queue.Empty:
                    continue
                lvl_i += 1
                if lvl_i % 2 == 0:
                    self.sig_level.emit(min(1.0, rms * 6.0))
                dur = len(chunk) / 16000.0
                if not speaking:
                    pre_roll.append(chunk)
                    if rms >= thresh:
                        speaking = True
                        buf = list(pre_roll)
                        speech_s = dur
                        silence_s = 0.0
                        self.sig_partial.emit("聆听中…")
                else:
                    buf.append(chunk)
                    speech_s += dur
                    if rms < thresh * 0.75:
                        silence_s += dur
                    else:
                        silence_s = 0.0
                    if silence_s >= end_silence or speech_s >= max_seg:
                        samples = np.concatenate(buf)
                        buf = []
                        speaking = False
                        pre_roll.clear()
                        self.sig_partial.emit("")
                        if speech_s >= min_speech:
                            self._dispatch(samples)
                        speech_s = silence_s = 0.0

            if speaking and buf and speech_s >= min_speech:
                self._dispatch(np.concatenate(buf))
            self.sig_level.emit(0.0)
        except Exception as e:  # noqa: BLE001
            self.sig_error.emit(f"实时录音启动失败：{e}")
        finally:
            if self._capture:
                self._capture.stop()
                self._capture.join(timeout=2.0)
            self._pool.shutdown(wait=False, cancel_futures=True)
            try:
                self._client.close()
            except Exception:  # noqa: BLE001
                pass

    def _dispatch(self, samples: np.ndarray):
        sid = uuid.uuid4().hex[:10]
        with self._clips_lock:
            self.clips[sid] = samples
            while len(self.clips) > 40:
                self.clips.popitem(last=False)
        try:
            self._pool.submit(self._call_gemini, sid, samples)
        except RuntimeError:
            pass

    def _call_gemini(self, sid: str, samples: np.ndarray):
        if self._stop.is_set():
            return
        try:
            b64 = _pcm_to_wav_b64(samples)
            with self._ctx_lock:
                ctx = list(self._ctx[-3:])
            url = f"{GEMINI_API}/{self.model}:generateContent"
            payload = {
                "contents": [{
                    "parts": [
                        {"text": _prompt_for(self.lang, ctx)},
                        {"inlineData": {"mimeType": "audio/wav", "data": b64}},
                    ]
                }],
                "generationConfig": {"temperature": 0.2, "maxOutputTokens": 256},
            }
            r = self._client.post(url, params={"key": self.api_key}, json=payload, timeout=20.0)
            if r.status_code in (400, 401, 403):
                self.sig_error.emit(f"Gemini API Key 无效或无权限（HTTP {r.status_code}）")
                return
            r.raise_for_status()
            data = r.json()
            cands = data.get("candidates") or []
            parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
            raw_text = "".join(str(p.get("text") or "") for p in parts)
            src, zh = _parse_json_reply(raw_text)
            if not src and not zh:
                return
            seg = Segment(sid=sid, start=0.0, end=len(samples) / 16000.0, jp=src or zh)
            self.sig_segment.emit(seg)
            if zh:
                self.sig_final_zh.emit(sid, zh)
            with self._ctx_lock:
                if src:
                    self._ctx.append(src)
                    del self._ctx[:-6]
        except httpx.HTTPError as e:
            self.sig_error.emit(f"Gemini 连接失败：{str(e)[:80]}")
        except Exception as e:  # noqa: BLE001
            self.sig_error.emit(f"Gemini 识别失败：{str(e)[:80]}")
