# -*- coding: utf-8 -*-
"""任务栏歌词悬浮条：完全鼠标穿透、不抢焦点、仅在开启且播放音乐时更新。"""
from __future__ import annotations

import ctypes

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from ..core.config import cfg
from .theme import W, theme, ui_font

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000


class TaskbarLyricsBar(QtWidgets.QWidget):
    """贴在 Windows 任务栏区域的极简实时歌词条（支持主行 + 译文）。"""

    def __init__(self, compact_ref, dnd_fn=None, parent=None):
        super().__init__(
            parent,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._compact = compact_ref
        self._dnd_fn = dnd_fn
        self._line = ""
        self._tr = ""
        self._enabled = bool(cfg.get("media.taskbar_lyrics", False))

        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(260)
        self._timer.timeout.connect(self._sync)
        theme.changed.connect(self.update)

    def _apply_clickthrough(self):
        try:
            u32 = ctypes.windll.user32
            hwnd = int(self.winId())
            ex = u32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
            u32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        except Exception:  # noqa: BLE001
            pass

    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, on: bool):
        self._enabled = bool(on)
        cfg.set("media.taskbar_lyrics", self._enabled)
        if self._enabled:
            self._place()
            self._timer.start()
            self._sync()
        else:
            self._timer.stop()
            self.hide()

    def start(self):
        if self._enabled:
            self._place()
            self._timer.start()

    def stop(self):
        self._timer.stop()
        self.hide()

    def _place(self):
        scr = QtGui.QGuiApplication.primaryScreen()
        if not scr:
            return
        full = scr.geometry()
        avail = scr.availableGeometry()
        bar_h = max(36, full.bottom() - avail.bottom())
        if bar_h > 90:
            bar_h = 44
        w = min(460, max(260, int(full.width() * 0.28)))
        x = full.left() + 18
        y = full.bottom() - bar_h + 1
        self.setGeometry(x, y, w, bar_h)

    def _sync(self):
        if not self._enabled or (self._dnd_fn and self._dnd_fn()):
            if self.isVisible():
                self.hide()
            return
        if not self._compact.playing():
            if self.isVisible():
                self.hide()
            return
        _idx, line, tr, _frac = self._compact.lyric_now_progress()
        if not line:
            title = self._compact.media.get("title", "")
            artist = self._compact.media.get("artist", "")
            line = f"{title} - {artist}" if artist else title
            tr = ""
        if not line:
            if self.isVisible():
                self.hide()
            return
        if not self.isVisible():
            self._place()
            self.show()
            self._apply_clickthrough()
        if line != self._line or tr != self._tr:
            self._line, self._tr = line, tr
            self.update()

    def paintEvent(self, e):
        if not self._line:
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        r = QtCore.QRectF(self.rect()).adjusted(6, 2, -6, -2)
        fg = theme.text(0.95)
        sub = theme.text2(0.85)
        shadow = QtGui.QColor(0, 0, 0, 140) if theme.dark else QtGui.QColor(255, 255, 255, 160)

        def draw_text(rect: QtCore.QRectF, font: QtGui.QFont, color: QtGui.QColor, text: str):
            p.setFont(font)
            fm = QtGui.QFontMetrics(font)
            elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, int(rect.width()))
            p.setPen(shadow)
            p.drawText(rect.translated(0, 1), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
            p.setPen(color)
            p.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

        if self._tr:
            h1 = r.height() * 0.56
            draw_text(QtCore.QRectF(r.left(), r.top(), r.width(), h1), ui_font(12.5, W.DemiBold), fg, self._line)
            draw_text(QtCore.QRectF(r.left(), r.top() + h1 - 2, r.width(), r.height() - h1 + 2), ui_font(10.5), sub, self._tr)
        else:
            draw_text(r, ui_font(13, W.DemiBold), fg, self._line)
        p.end()
