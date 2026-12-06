# -*- coding: utf-8 -*-
"""智能提醒服务集合：验证码提取、蓝牙设备电量监控、喝水/久坐健康提醒。"""
from __future__ import annotations

import ctypes
import datetime
import json
import re
import time
import unicodedata
from ctypes import wintypes

from PySide6 import QtCore

from ..core.bg import run_bg
from ..core.config import DATA_DIR, cfg

# ---------------- 1. 验证码识别 ----------------

_CODE_KEYWORDS = re.compile(
    r"(验证码|校验码|动态码|安全码|登录码|确认码|注册码|授权码|短信码|口令|"
    r"verification\s*code|verify\s*code|security\s*code|auth(?:entication)?\s*code|"
    r"passcode|one[- ]?time(?:\s+password|\s+code)?|\botp\b|\bcode\b)",
    re.I,
)
_NEG_CONTEXT = re.compile(r"(订单号|运单号|快递单号|金额|元|美元|USD|RMB|CNY|余额|消费|支出|转账|尾号)", re.I)
_CODE_NEAR = re.compile(
    r"(?:验证码|校验码|动态码|安全码|登录码|确认码|code|otp|passcode)\s*(?:为|是|：|:|is)?\s*"
    r"[\[\(【「\"']?\s*([0-9]{4,8}|[0-9]{3}[- ][0-9]{3})\s*[\]\)】」\"']?",
    re.I,
)
_CODE_BEFORE = re.compile(
    r"(?<![0-9a-zA-Z])([0-9]{4,8})(?![0-9a-zA-Z])\s*(?:是您的|为您的|is your)\s*"
    r"(?:验证码|校验码|动态码|verification|security|one[- ]?time)",
    re.I,
)
_DIGITS_FALLBACK = re.compile(r"(?<![0-9.\-+])([0-9]{4,8})(?![0-9.\-])")


def extract_verification_code(text: str) -> str:
    """从通知或邮件文本中提取 4~8 位验证码；非验证码语境返回空串。"""
    if not text:
        return ""
    norm = unicodedata.normalize("NFKC", text)
    norm = re.sub(r"[\u200b-\u200f\ufeff]", "", norm)
    if not _CODE_KEYWORDS.search(norm):
        return ""
    for pat in (_CODE_NEAR, _CODE_BEFORE):
        m = pat.search(norm)
        if m:
            code = re.sub(r"[- ]", "", m.group(1))
            if 4 <= len(code) <= 8 and not (len(code) == 4 and code.startswith(("19", "20"))):
                return code
    # 回退扫描：过滤明显年份、金额、订单号语境
    for m in _DIGITS_FALLBACK.finditer(norm):
        code = m.group(1)
        if len(code) == 4 and code.startswith(("19", "20")):
            continue
        ctx = norm[max(0, m.start() - 12):min(len(norm), m.end() + 12)]
        if _NEG_CONTEXT.search(ctx):
            continue
        return code
    return ""


# ---------------- 2. 蓝牙/无线设备电量 ----------------

class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _DEVPROPKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", wintypes.ULONG)]


# DEVPKEY_Bluetooth_Battery: {104EA319-6EE2-4701-BD47-8DDBF425BBE5}, 2
_DEVPKEY_BT_BATTERY = _DEVPROPKEY(
    _GUID(0x104EA319, 0x6EE2, 0x4701, (ctypes.c_ubyte * 8)(0xBD, 0x47, 0x8D, 0xDB, 0xF4, 0x25, 0xBB, 0xE5)),
    2,
)
# DEVPKEY_NAME: {B725F130-47EF-101A-A5F1-02608C9EEBAC}, 10
_DEVPKEY_NAME = _DEVPROPKEY(
    _GUID(0xB725F130, 0x47EF, 0x101A, (ctypes.c_ubyte * 8)(0xA5, 0xF1, 0x02, 0x60, 0x8C, 0x9E, 0xEB, 0xAC)),
    10,
)
# DEVPKEY_Device_DevNodeStatus: {4340A6C5-93FA-4706-972C-7B648008A5A7}, 2
_DEVPKEY_STATUS = _DEVPROPKEY(
    _GUID(0x4340A6C5, 0x93FA, 0x4706, (ctypes.c_ubyte * 8)(0x97, 0x2C, 0x7B, 0x64, 0x80, 0x08, 0xA5, 0xA7)),
    2,
)


def query_bluetooth_batteries() -> list[dict]:
    """零子进程原生调用 cfgmgr32.dll 读取已连接蓝牙设备电量。返回 [{id, name, battery}]。"""
    results: list[dict] = []
    try:
        cm = ctypes.WinDLL("cfgmgr32")
        buf_len = wintypes.ULONG(0)
        # CM_GETIDLIST_FILTER_PRESENT = 0x100
        if cm.CM_Get_Device_ID_List_SizeW(ctypes.byref(buf_len), None, 0x100) != 0 or buf_len.value <= 1:
            return results
        buf = ctypes.create_unicode_buffer(buf_len.value)
        if cm.CM_Get_Device_ID_ListW(None, buf, buf_len.value, 0x100) != 0:
            return results
        raw = ctypes.wstring_at(buf, buf_len.value)
        ids = [x for x in raw.split("\x00") if x and x.upper().startswith(("BTHENUM\\", "BTHLE\\", "BTHLEDEVICE\\"))]
        seen_names: dict[str, dict] = {}
        for dev_id in ids:
            devinst = wintypes.DWORD(0)
            if cm.CM_Locate_DevNodeW(ctypes.byref(devinst), dev_id, 0) != 0:
                continue
            ptype = wintypes.ULONG(0)
            bval = ctypes.c_ubyte(0)
            bsize = wintypes.ULONG(1)
            rc = cm.CM_Get_DevNode_PropertyW(
                devinst, ctypes.byref(_DEVPKEY_BT_BATTERY),
                ctypes.byref(ptype), ctypes.byref(bval), ctypes.byref(bsize), 0,
            )
            if rc != 0:
                continue
            pct = int(bval.value)
            if not (0 <= pct <= 100):
                continue
            nbuf = ctypes.create_unicode_buffer(256)
            nsize = wintypes.ULONG(ctypes.sizeof(nbuf))
            name = dev_id
            if cm.CM_Get_DevNode_PropertyW(
                devinst, ctypes.byref(_DEVPKEY_NAME),
                ctypes.byref(ptype), nbuf, ctypes.byref(nsize), 0,
            ) == 0 and nbuf.value:
                name = nbuf.value.strip()
            # 清理常见后缀
            name = re.sub(r"\s+Hands-Free\b.*$|\s+Stereo\b.*$", "", name, flags=re.I).strip() or name
            if name not in seen_names or pct < seen_names[name]["battery"]:
                seen_names[name] = {"id": dev_id, "name": name, "battery": pct}
        results = list(seen_names.values())
    except Exception:  # noqa: BLE001
        pass
    return results


class DeviceBatteryService(QtCore.QObject):
    """低频监控蓝牙/无线设备连接与低电量（默认 60s 一次，零子进程）。"""
    devices_updated = QtCore.Signal(list)
    device_connected = QtCore.Signal(str, int)
    low_battery = QtCore.Signal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._devices: list[dict] = []
        self._known: dict[str, int] = {}
        self._warned: set[str] = set()
        self._initialized = False
        self._busy = False
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(60_000)
        self._timer.timeout.connect(self.refresh)

    def start(self):
        if cfg.get("reminders.bluetooth_enabled", True):
            self._timer.start()
            QtCore.QTimer.singleShot(4000, self.refresh)

    def stop(self):
        self._timer.stop()

    def refresh(self):
        if self._busy or not cfg.get("reminders.bluetooth_enabled", True):
            return
        self._busy = True
        run_bg(query_bluetooth_batteries, on_done=self._on_result, on_error=lambda _: setattr(self, "_busy", False))

    def _on_result(self, devs: list[dict]):
        self._busy = False
        self._devices = devs
        self.devices_updated.emit(devs)
        low_thr = int(cfg.get("reminders.bluetooth_low_pct", 20) or 20)
        cur = {d["name"]: d["battery"] for d in devs}
        if self._initialized:
            for name, pct in cur.items():
                if name not in self._known:
                    self.device_connected.emit(name, pct)
                if pct <= low_thr and name not in self._warned:
                    self._warned.add(name)
                    self.low_battery.emit(name, pct)
                elif pct > low_thr + 5:
                    self._warned.discard(name)
        else:
            for name, pct in cur.items():
                if pct <= low_thr:
                    self._warned.add(name)
            self._initialized = True
        self._known = cur


# ---------------- 3. 健康提醒（喝水 / 久坐） ----------------

HEALTH_PATH = DATA_DIR / "health.json"


def _workstation_locked() -> bool:
    try:
        u32 = ctypes.WinDLL("user32")
        return u32.GetForegroundWindow() == 0
    except Exception:  # noqa: BLE001
        return False


class HealthReminderService(QtCore.QObject):
    """喝水与久坐提醒：锁屏/全屏时不触发也不补发，点击「已喝」才计入今日进度。"""
    water_due = QtCore.Signal(int, int, int)  # (today_ml, goal_ml, cup_ml)
    sit_due = QtCore.Signal(int)              # (interval_min)

    def __init__(self, dnd_fn=None, parent=None):
        super().__init__(parent)
        self._dnd_fn = dnd_fn
        self._last_water = time.monotonic()
        self._last_sit = time.monotonic()
        self._data = self._load()
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(30_000)  # 每 30 秒检查一次，极低开销
        self._timer.timeout.connect(self._tick)

    def start(self):
        self._timer.start()

    def stop(self):
        self._timer.stop()

    def _today_key(self) -> str:
        return datetime.date.today().isoformat()

    def _load(self) -> dict:
        try:
            if HEALTH_PATH.exists():
                return json.loads(HEALTH_PATH.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
        return {}

    def _save(self):
        try:
            HEALTH_PATH.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def today_water_ml(self) -> int:
        return int(self._data.get(self._today_key(), {}).get("water_ml", 0))

    def drink_cup(self, ml: int | None = None) -> tuple[int, int]:
        cup = int(ml or cfg.get("reminders.water_cup_ml", 250) or 250)
        goal = int(cfg.get("reminders.water_goal_ml", 2000) or 2000)
        k = self._today_key()
        day = self._data.setdefault(k, {})
        day["water_ml"] = int(day.get("water_ml", 0)) + cup
        self._save()
        self._last_water = time.monotonic()
        return day["water_ml"], goal

    def snooze_water(self, minutes: int = 10):
        w_min = max(10, int(cfg.get("reminders.water_interval_min", 45) or 45))
        self._last_water = time.monotonic() - (w_min - minutes) * 60

    def snooze_sit(self, minutes: int = 10):
        s_min = max(15, int(cfg.get("reminders.sit_interval_min", 60) or 60))
        self._last_sit = time.monotonic() - (s_min - minutes) * 60

    def _tick(self):
        now = time.monotonic()
        blocked = _workstation_locked() or bool(self._dnd_fn and self._dnd_fn())
        if cfg.get("reminders.water_enabled", False):
            w_min = max(10, int(cfg.get("reminders.water_interval_min", 45) or 45))
            if now - self._last_water >= w_min * 60:
                self._last_water = now  # 不补发已错过的提醒
                if not blocked:
                    goal = int(cfg.get("reminders.water_goal_ml", 2000) or 2000)
                    cup = int(cfg.get("reminders.water_cup_ml", 250) or 250)
                    self.water_due.emit(self.today_water_ml(), goal, cup)
        if cfg.get("reminders.sit_enabled", False):
            s_min = max(15, int(cfg.get("reminders.sit_interval_min", 60) or 60))
            if now - self._last_sit >= s_min * 60:
                self._last_sit = now
                if not blocked:
                    self.sit_due.emit(s_min)
