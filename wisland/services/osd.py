# -*- coding: utf-8 -*-
"""系统状态 OSD：CapsLock / NumLock 切换、USB 外设插拔（事件驱动零轮询）。"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6 import QtCore, QtWidgets

from ..core.config import cfg

_u32 = ctypes.WinDLL("user32")
VK_CAPITAL = 0x14
VK_NUMLOCK = 0x90
WM_DEVICECHANGE = 0x0219
DBT_DEVICEARRIVAL = 0x8000
DBT_DEVICEREMOVECOMPLETE = 0x8004
DBT_DEVTYP_VOLUME = 0x00000002


class _DEV_BROADCAST_HDR(ctypes.Structure):
    _fields_ = [("dbch_size", wintypes.DWORD), ("dbch_devicetype", wintypes.DWORD), ("dbch_reserved", wintypes.DWORD)]


class _DEV_BROADCAST_VOLUME(ctypes.Structure):
    _fields_ = [
        ("dbcv_size", wintypes.DWORD),
        ("dbcv_devicetype", wintypes.DWORD),
        ("dbcv_reserved", wintypes.DWORD),
        ("dbcv_unitmask", wintypes.DWORD),
        ("dbcv_flags", wintypes.WORD),
    ]


def _drive_letters_from_mask(mask: int) -> list[str]:
    return [f"{chr(65 + i)}:" for i in range(26) if mask & (1 << i)]


class _DeviceWatcherWindow(QtWidgets.QWidget):
    """隐藏消息窗口，纯事件驱动监听 WM_DEVICECHANGE（零轮询 CPU 占用）。"""
    device_changed = QtCore.Signal(bool, str)  # (arrived, label)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self.winId()  # 确保创建原生 HWND

    def nativeEvent(self, eventType, message):
        try:
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == WM_DEVICECHANGE and msg.wParam in (DBT_DEVICEARRIVAL, DBT_DEVICEREMOVECOMPLETE):
                arrived = msg.wParam == DBT_DEVICEARRIVAL
                label = "外部设备"
                if msg.lParam:
                    hdr = _DEV_BROADCAST_HDR.from_address(int(msg.lParam))
                    if hdr.dbch_devicetype == DBT_DEVTYP_VOLUME:
                        vol = _DEV_BROADCAST_VOLUME.from_address(int(msg.lParam))
                        drives = _drive_letters_from_mask(vol.dbcv_unitmask)
                        if drives:
                            label = f"存储设备 ({' '.join(drives)})"
                self.device_changed.emit(arrived, label)
        except Exception:  # noqa: BLE001
            pass
        return super().nativeEvent(eventType, message)


class SystemOsdService(QtCore.QObject):
    """按键锁定状态（CapsLock / NumLock）与 USB/外设插拔提醒。"""
    key_toggled = QtCore.Signal(str, bool)      # ("大写锁定"|"小键盘", on)
    device_event = QtCore.Signal(bool, str)     # (arrived, label)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._caps = bool(_u32.GetKeyState(VK_CAPITAL) & 1)
        self._num = bool(_u32.GetKeyState(VK_NUMLOCK) & 1)
        self._watcher = _DeviceWatcherWindow()
        self._watcher.device_changed.connect(self._on_dev)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(180)
        self._timer.timeout.connect(self._poll_keys)

    def start(self):
        self._timer.start()

    def stop(self):
        self._timer.stop()
        self._watcher.close()

    def _poll_keys(self):
        if not cfg.get("reminders.osd_enabled", True):
            return
        caps = bool(_u32.GetKeyState(VK_CAPITAL) & 1)
        if caps != self._caps:
            self._caps = caps
            self.key_toggled.emit("大写锁定 CapsLock", caps)
        num = bool(_u32.GetKeyState(VK_NUMLOCK) & 1)
        if num != self._num:
            self._num = num
            self.key_toggled.emit("数字小键盘 NumLock", num)

    def _on_dev(self, arrived: bool, label: str):
        if cfg.get("reminders.usb_enabled", True):
            self.device_event.emit(arrived, label)
