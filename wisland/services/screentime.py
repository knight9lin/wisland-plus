# -*- coding: utf-8 -*-
"""轻量用机时长统计：每 5 秒记录当前活跃窗口进程，闲置超过 2 分钟自动暂停，只写本地 JSON。"""
from __future__ import annotations

import ctypes
import datetime
import json
from ctypes import wintypes

from PySide6 import QtCore

from ..core.config import DATA_DIR, cfg
from .notify import exe_of_hwnd

SCREENTIME_PATH = DATA_DIR / "screentime.json"
POLL_SEC = 5
IDLE_LIMIT_MS = 120_000


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def _idle_ms() -> int:
    try:
        lii = _LASTINPUTINFO(ctypes.sizeof(_LASTINPUTINFO), 0)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            tick = ctypes.windll.kernel32.GetTickCount()
            return int((tick - lii.dwTime) & 0xFFFFFFFF)
    except Exception:  # noqa: BLE001
        pass
    return 0


def format_duration(sec: int) -> str:
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m = rem // 60
    if h > 0:
        return f"{h}h {m}m"
    return f"{m}m"


class ScreenTimeService(QtCore.QObject):
    """记录今日活跃用机时长与常用应用排行。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._data: dict = self._load()
        self._ticks_since_save = 0
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(POLL_SEC * 1000)
        self._timer.timeout.connect(self._tick)

    def start(self):
        if cfg.get("reminders.screentime_enabled", True):
            self._timer.start()

    def stop(self):
        self._timer.stop()
        self._save()

    def _today(self) -> str:
        return datetime.date.today().isoformat()

    def _load(self) -> dict:
        try:
            if SCREENTIME_PATH.exists():
                d = json.loads(SCREENTIME_PATH.read_text(encoding="utf-8"))
                if isinstance(d, dict):
                    return d
        except Exception:  # noqa: BLE001
            pass
        return {}

    def _save(self):
        try:
            # 仅保留最近 14 天，防止文件膨胀
            keys = sorted(self._data.keys())
            for old in keys[:-14]:
                self._data.pop(old, None)
            SCREENTIME_PATH.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _tick(self):
        if not cfg.get("reminders.screentime_enabled", True):
            return
        if _idle_ms() >= IDLE_LIMIT_MS:
            return
        fg = ctypes.windll.user32.GetForegroundWindow()
        if not fg:
            return
        exe = exe_of_hwnd(int(fg))
        if not exe:
            return
        name = exe[:-4] if exe.lower().endswith(".exe") else exe
        day = self._data.setdefault(self._today(), {"total": 0, "apps": {}})
        day["total"] = int(day.get("total", 0)) + POLL_SEC
        apps = day.setdefault("apps", {})
        apps[name] = int(apps.get(name, 0)) + POLL_SEC
        self._ticks_since_save += 1
        if self._ticks_since_save >= 12:  # 每 60 秒落盘一次
            self._ticks_since_save = 0
            self._save()

    def today_summary(self) -> tuple[int, list[tuple[str, int]]]:
        day = self._data.get(self._today()) or {}
        total = int(day.get("total", 0))
        apps = day.get("apps") or {}
        top = sorted(((k, int(v)) for k, v in apps.items()), key=lambda kv: kv[1], reverse=True)[:4]
        return total, top

    def summary_text(self) -> str:
        total, top = self.today_summary()
        if total <= 0:
            return "今日活跃时长：刚开始统计…"
        top_str = " · ".join(f"{k} {format_duration(v)}" for k, v in top)
        return f"今日活跃 {format_duration(total)}" + (f"\n常用：{top_str}" if top_str else "")
