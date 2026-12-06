# -*- coding: utf-8 -*-
"""联动 Windows 11 原生「实时字幕（LiveCaptions.exe）」+ DeepSeek API 流式翻译。

- 零本地大模型、极低 CPU/内存占用、无需额外语音识别 API Key；
- 通过 Windows UI Automation 实时读取 LiveCaptions.exe 的英文/日文原文；
- 断句后立刻发给 DeepSeek API 流式翻译成简体中文。
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import psutil
from PySide6 import QtCore

from .segment import Segment
from .translate import DEFAULT_BASE_URL, friendly_error
from wisland.services.usage import record_usage

_SYS_JA = (
    "你是专业的日语实时字幕翻译。把用户给出的一句日语译成自然口语化的简体中文字幕。\n"
    "只输出译文，不加解释、原文、引号或多余前后缀；上文仅作参考，不要翻译上文。"
)
_SYS_EN = (
    "你是专业的英语实时字幕翻译。把用户给出的一句英语译成自然口语化的简体中文字幕。\n"
    "只输出译文，不加解释、原文、引号或多余前后缀；上文仅作参考，不要翻译上文。"
)

_IGNORE_PREFIXES = (
    "ready to caption",
    "准备就绪",
    "正在准备",
    "正在下载",
    "downloading",
    "no audio",
    "没有检测到",
)
_SENT_END = (".", "?", "!", "。", "？", "！", "…")


def _live_captions_running() -> bool:
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info.get("name") or "").lower() == "livecaptions.exe":
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _ensure_live_captions() -> bool:
    if _live_captions_running():
        return True
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "LiveCaptions.exe")
    if not os.path.isfile(exe):
        return False
    try:
        subprocess.Popen([exe], creationflags=0x00000008 | 0x00000200)
        return True
    except OSError:
        try:
            os.startfile(exe)  # noqa: S606
            return True
        except OSError:
            return False


class _UiaCaptionReader:
    """在后台线程中通过 COM UIAutomationCore 读取 LiveCaptions.exe 的实时文本。"""

    def __init__(self):
        self._uia = None
        self._mod = None
        self._u32 = ctypes.WinDLL("user32")
        self._u32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        self._u32.FindWindowW.restype = ctypes.c_void_p
        self._text_el = None

    def init(self):
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
        self._mod = comtypes.client.GetModule("UIAutomationCore.dll")
        self._uia = comtypes.client.CreateObject(
            "{ff48dba4-60ef-4201-aa87-54103eef594e}",
            interface=self._mod.IUIAutomation,
        )

    def close(self):
        self._text_el = None
        self._uia = None
        try:
            import comtypes
            comtypes.CoUninitialize()
        except Exception:  # noqa: BLE001
            pass

    def _find_caption_element(self):
        hwnd = self._u32.FindWindowW("LiveCaptionsDesktopWindow", None)
        if not hwnd:
            return None
        win = self._uia.ElementFromHandle(hwnd)
        if not win:
            return None
        # 优先按 AutomationId = CaptionsTextBlock 查找
        cond_id = self._uia.CreatePropertyCondition(30011, "CaptionsTextBlock")  # UIA_AutomationIdPropertyId
        el = win.FindFirst(4, cond_id)  # TreeScope_Descendants = 4
        if el:
            return el
        # 兜底：遍历所有 Text 控件找最长的字幕块
        cond_txt = self._uia.CreatePropertyCondition(30003, 50020)  # UIA_ControlTypePropertyId = Text
        arr = win.FindAll(4, cond_txt)
        if not arr or arr.Length == 0:
            return None
        best = None
        best_len = -1
        for i in range(arr.Length):
            it = arr.GetElement(i)
            try:
                aid = (it.CurrentAutomationId or "").lower()
                name = (it.CurrentName or "").strip()
                if "caption" in aid:
                    return it
                if len(name) > best_len:
                    best_len = len(name)
                    best = it
            except Exception:  # noqa: BLE001
                continue
        return best

    def read(self) -> str:
        if self._uia is None:
            return ""
        try:
            if self._text_el is None:
                self._text_el = self._find_caption_element()
            if self._text_el is None:
                return ""
            return (self._text_el.CurrentName or "").strip()
        except Exception:  # noqa: BLE001
            self._text_el = None
            return ""


class CloudLivePipeline(QtCore.QThread):
    """联动 Windows 11 实时字幕（LiveCaptions.exe）→ DeepSeek API 流式翻译。"""

    sig_status = QtCore.Signal(str)
    sig_error = QtCore.Signal(str)
    sig_partial = QtCore.Signal(str)
    sig_segment = QtCore.Signal(object)
    sig_live_zh = QtCore.Signal(str, str)
    sig_final_zh = QtCore.Signal(str, str)
    sig_level = QtCore.Signal(float)

    def __init__(self, ds_key: str, ds_base: str = DEFAULT_BASE_URL, ds_model: str = "deepseek-flash",
                 lang: str = "ja", parent=None):
        super().__init__(parent)
        self.ds_key = (ds_key or "").strip()
        self.ds_base = (ds_base or DEFAULT_BASE_URL).rstrip("/")
        self.ds_model = (ds_model or "deepseek-flash").strip()
        self.lang = "en" if lang == "en" else "ja"
        self._stop = threading.Event()
        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="ds-caption")
        self._ds_client = httpx.Client(timeout=httpx.Timeout(25.0, connect=8.0), follow_redirects=True, trust_env=False)
        self._ctx: list[str] = []
        self._ctx_lock = threading.Lock()

    def get_clip(self, _sid: str):
        return None

    def stop(self, max_wait: float = 1.5):
        self._stop.set()
        self.wait(int(max_wait * 1000))

    @staticmethod
    def _is_placeholder(text: str) -> bool:
        low = text.strip().lower()
        return not low or any(low.startswith(p) for p in _IGNORE_PREFIXES)

    def run(self):
        reader = _UiaCaptionReader()
        try:
            if not _ensure_live_captions():
                self.sig_error.emit("未找到 Windows 11 实时字幕（LiveCaptions.exe）")
                return
            reader.init()
            label = "英语" if self.lang == "en" else "日语"
            self.sig_status.emit(f"已联动 Win11 实时字幕 · DeepSeek {label}翻译中…")

            committed: list[str] = []       # 最近已提交的完整行（防重）
            active_line = ""
            active_changed_at = 0.0
            last_raw = ""

            while not self._stop.is_set():
                raw = reader.read()
                now = time.monotonic()
                if raw and raw != last_raw:
                    last_raw = raw
                    lines = [ln.strip() for ln in raw.splitlines() if ln.strip() and not self._is_placeholder(ln)]
                    if lines:
                        # 除最后一行外，前面已经滚上去的行全部提交翻译
                        for prev in lines[:-1]:
                            if prev not in committed:
                                self._commit(prev, committed)
                        tail = lines[-1]
                        if tail != active_line:
                            # 如果旧的 active_line 不是新 tail 的前缀（说明已经换新句了），先提交旧句
                            if active_line and not tail.startswith(active_line[:min(8, len(active_line))]) and active_line not in committed:
                                self._commit(active_line, committed)
                            active_line = tail
                            active_changed_at = now
                            self.sig_partial.emit(active_line)
                            self.sig_level.emit(0.55)
                            if len(active_line) >= 4 and active_line.endswith(_SENT_END) and active_line not in committed:
                                self._commit(active_line, committed)
                                active_line = ""
                                self.sig_partial.emit("")
                else:
                    # 停顿超过 1.1 秒则把当前这一句提交翻译
                    if active_line and (now - active_changed_at) >= 1.1:
                        if len(active_line) >= 3 and active_line not in committed:
                            self._commit(active_line, committed)
                        active_line = ""
                        self.sig_partial.emit("")
                    self.sig_level.emit(0.08 if active_line else 0.0)
                self._stop.wait(0.25)

            if active_line and len(active_line) >= 3 and active_line not in committed:
                self._commit(active_line, committed)
            self.sig_partial.emit("")
            self.sig_level.emit(0.0)
        except Exception as e:  # noqa: BLE001
            self.sig_error.emit(f"实时字幕联动异常：{str(e)[:80]}")
        finally:
            reader.close()
            self._pool.shutdown(wait=False, cancel_futures=True)
            try:
                self._ds_client.close()
            except Exception:  # noqa: BLE001
                pass

    def _commit(self, text: str, committed: list[str]):
        committed.append(text)
        del committed[:-30]
        sid = uuid.uuid4().hex[:10]
        seg = Segment(sid=sid, start=0.0, end=0.0, jp=text)
        self.sig_segment.emit(seg)
        try:
            self._pool.submit(self._translate_ds, sid, text)
        except RuntimeError:
            pass

    def _translate_ds(self, sid: str, src: str):
        if self._stop.is_set():
            return
        if not self.ds_key:
            self.sig_final_zh.emit(sid, "（未配置 DeepSeek API Key，仅显示原文）")
            return
        try:
            with self._ctx_lock:
                ctx = list(self._ctx[-3:])
            sys_p = _SYS_EN if self.lang == "en" else _SYS_JA
            user_msg = (("【上文】\n" + "\n".join(ctx) + "\n\n【台词】\n" + src) if ctx else src)
            payload = {
                "model": self.ds_model,
                "messages": [{"role": "system", "content": sys_p}, {"role": "user", "content": user_msg}],
                "temperature": 0.7,
                "max_tokens": 200,
                "stream": True,
            }
            if self.ds_base in (DEFAULT_BASE_URL, DEFAULT_BASE_URL + "/v1"):
                payload["thinking"] = {"type": "disabled"}
                payload["stream_options"] = {"include_usage": True}
            parts = []
            usage = None
            with self._ds_client.stream(
                "POST", self.ds_base + "/chat/completions", json=payload,
                headers={"Authorization": f"Bearer {self.ds_key}"}, timeout=20.0
            ) as r:
                if r.status_code >= 400:
                    r.read()
                    r.raise_for_status()
                for line in r.iter_lines():
                    if self._stop.is_set():
                        return
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except ValueError:
                        continue
                    if obj.get("usage"):
                        usage = obj["usage"]
                    choices = obj.get("choices") or []
                    piece = str((choices[0].get("delta") or {}).get("content") or "") if choices else ""
                    if piece:
                        parts.append(piece)
                        self.sig_live_zh.emit(sid, "".join(parts))
            zh = "".join(parts).strip()
            if usage:
                record_usage(self.ds_base, usage)
            if zh:
                self.sig_final_zh.emit(sid, zh)
            with self._ctx_lock:
                self._ctx.append(src)
                del self._ctx[:-6]
        except httpx.HTTPError as e:
            self.sig_error.emit(f"DeepSeek 翻译失败：{friendly_error(e)}")
        except Exception as e:  # noqa: BLE001
            self.sig_error.emit(f"翻译异常：{str(e)[:80]}")
