# -*- coding: utf-8 -*-
"""专注计时（番茄钟 / 倒计时 / 秒表）与轻量待办服务。空闲时零定时器开销。"""
from __future__ import annotations

import json
import time
import uuid

from PySide6 import QtCore

from ..core.config import DATA_DIR

TODOS_PATH = DATA_DIR / "todos.json"


def format_mmss(sec: float) -> str:
    s = max(0, int(round(sec)))
    h, rem = divmod(s, 3600)
    m, sec_i = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{sec_i:02d}"
    return f"{m:02d}:{sec_i:02d}"


class FocusTimerService(QtCore.QObject):
    """番茄钟 / 倒计时 / 秒表。仅在计时运行中启动 1 秒定时器。"""
    changed = QtCore.Signal(dict)
    finished = QtCore.Signal(str, str)  # (title, detail)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode: str = "pomodoro"     # pomodoro / countdown / stopwatch
        self.phase: str = "work"        # work / break
        self.work_min: int = 25
        self.break_min: int = 5
        self.countdown_min: int = 15
        self.running: bool = False
        self.total_s: float = self.work_min * 60.0
        self.remaining_s: float = self.total_s
        self.elapsed_s: float = 0.0
        self._last_t: float = 0.0
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

    def state(self) -> dict:
        if self.mode == "stopwatch":
            text = format_mmss(self.elapsed_s)
            label = "秒表"
            progress = 0.0
        elif self.mode == "countdown":
            text = format_mmss(self.remaining_s)
            label = "倒计时"
            progress = 1.0 - (self.remaining_s / max(1.0, self.total_s))
        else:
            text = format_mmss(self.remaining_s)
            label = "专注" if self.phase == "work" else "休息"
            progress = 1.0 - (self.remaining_s / max(1.0, self.total_s))
        return {
            "mode": self.mode,
            "phase": self.phase,
            "running": self.running,
            "remaining_s": self.remaining_s,
            "elapsed_s": self.elapsed_s,
            "total_s": self.total_s,
            "text": text,
            "label": label,
            "progress": max(0.0, min(1.0, progress)),
        }

    def set_mode(self, mode: str):
        if mode not in ("pomodoro", "countdown", "stopwatch"):
            return
        self.stop_timer()
        self.mode = mode
        self.phase = "work"
        self.reset()

    def set_minutes(self, minutes: int):
        minutes = max(1, min(180, int(minutes)))
        self.stop_timer()
        if self.mode == "pomodoro":
            self.work_min = minutes
            self.phase = "work"
        elif self.mode == "countdown":
            self.countdown_min = minutes
        self.reset()

    def toggle(self):
        if self.running:
            self.pause()
        else:
            self.start_timer()

    def start_timer(self):
        if self.running:
            return
        if self.mode != "stopwatch" and self.remaining_s <= 0:
            self.reset()
        self.running = True
        self._last_t = time.monotonic()
        self._timer.start()
        self.changed.emit(self.state())

    def pause(self):
        if not self.running:
            return
        self._advance()
        self.running = False
        self._timer.stop()
        self.changed.emit(self.state())

    def stop_timer(self):
        self.running = False
        self._timer.stop()

    def reset(self):
        self.stop_timer()
        self.elapsed_s = 0.0
        if self.mode == "pomodoro":
            self.total_s = (self.work_min if self.phase == "work" else self.break_min) * 60.0
            self.remaining_s = self.total_s
        elif self.mode == "countdown":
            self.total_s = self.countdown_min * 60.0
            self.remaining_s = self.total_s
        else:
            self.total_s = 0.0
            self.remaining_s = 0.0
        self.changed.emit(self.state())

    def next_phase(self):
        if self.mode == "pomodoro":
            self.phase = "break" if self.phase == "work" else "work"
            self.reset()
            self.start_timer()

    def _advance(self):
        now = time.monotonic()
        dt = max(0.0, now - self._last_t)
        self._last_t = now
        if self.mode == "stopwatch":
            self.elapsed_s += dt
        else:
            self.remaining_s = max(0.0, self.remaining_s - dt)

    def _tick(self):
        if not self.running:
            return
        self._advance()
        if self.mode != "stopwatch" and self.remaining_s <= 0.0:
            self.running = False
            self._timer.stop()
            if self.mode == "pomodoro":
                if self.phase == "work":
                    self.finished.emit("番茄专注完成", f"已完成 {self.work_min} 分钟专注，休息 {self.break_min} 分钟吧")
                else:
                    self.finished.emit("休息结束", "准备好开始下一轮专注了吗？")
            else:
                self.finished.emit("倒计时结束", f"{self.countdown_min} 分钟倒计时已到点")
        self.changed.emit(self.state())

    def stop(self):
        self.stop_timer()


class TodoService(QtCore.QObject):
    """轻量本地待办：支持到期提醒，无待提醒项时零定时开销。"""
    changed = QtCore.Signal(list)
    due = QtCore.Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[dict] = self._load()
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(15_000)
        self._timer.timeout.connect(self._check_due)

    def start(self):
        self._sync_timer()

    def stop(self):
        self._timer.stop()

    def items(self) -> list[dict]:
        return list(self._items)

    def _load(self) -> list[dict]:
        try:
            if TODOS_PATH.exists():
                data = json.loads(TODOS_PATH.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return data
        except Exception:  # noqa: BLE001
            pass
        return []

    def _save(self):
        try:
            TODOS_PATH.write_text(json.dumps(self._items, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _sync_timer(self):
        need = any(not it.get("done") and it.get("due_ts") and not it.get("reminded") for it in self._items)
        if need and not self._timer.isActive():
            self._timer.start()
        elif not need and self._timer.isActive():
            self._timer.stop()

    def add(self, text: str, due_minutes: int = 0) -> dict | None:
        t = text.strip()
        if not t:
            return None
        now = time.time()
        item = {
            "id": uuid.uuid4().hex[:10],
            "text": t[:120],
            "done": False,
            "due_ts": (now + due_minutes * 60) if due_minutes > 0 else 0.0,
            "reminded": False,
            "created": now,
        }
        self._items.insert(0, item)
        self._save()
        self._sync_timer()
        self.changed.emit(self.items())
        return item

    def toggle(self, tid: str):
        for it in self._items:
            if it["id"] == tid:
                it["done"] = not it.get("done", False)
                break
        self._save()
        self._sync_timer()
        self.changed.emit(self.items())

    def mark_done(self, tid: str):
        for it in self._items:
            if it["id"] == tid:
                it["done"] = True
                it["reminded"] = True
                break
        self._save()
        self._sync_timer()
        self.changed.emit(self.items())

    def snooze(self, tid: str, minutes: int = 10):
        for it in self._items:
            if it["id"] == tid:
                it["due_ts"] = time.time() + minutes * 60
                it["reminded"] = False
                break
        self._save()
        self._sync_timer()
        self.changed.emit(self.items())

    def delete(self, tid: str):
        self._items = [it for it in self._items if it["id"] != tid]
        self._save()
        self._sync_timer()
        self.changed.emit(self.items())

    def _check_due(self):
        now = time.time()
        fired = False
        for it in self._items:
            if not it.get("done") and it.get("due_ts") and not it.get("reminded") and now >= it["due_ts"]:
                it["reminded"] = True
                fired = True
                self.due.emit(dict(it))
        if fired:
            self._save()
            self._sync_timer()
            self.changed.emit(self.items())
