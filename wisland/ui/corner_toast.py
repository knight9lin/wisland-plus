# -*- coding: utf-8 -*-
"""左下角轻提醒浮窗：不抢焦点、自动淡出、支持交互按钮（复制验证码 / 已喝水 / 稍后提醒等）。"""
from __future__ import annotations

from typing import Callable

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from ..core.config import cfg
from .theme import theme

CARD_W = 316
CARD_GAP = 10
EDGE_PAD = 18
MAX_CARDS = 3


class _ToastCard(QtWidgets.QWidget):
    closed = QtCore.Signal(object)

    def __init__(
        self,
        title: str,
        body: str = "",
        accent: str = "#4f8cff",
        badge: str = "",
        actions: list[tuple[str, Callable[[], None]]] | None = None,
        duration_s: float = 6.0,
        sticky: bool = False,
        on_dismiss: Callable[[], None] | None = None,
        tag: str = "",
    ):
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedWidth(CARD_W)

        self._accent = QtGui.QColor(accent or "#4f8cff")
        self._sticky = bool(sticky) or duration_s <= 0
        self._duration_ms = max(2000, int(duration_s * 1000)) if not self._sticky else 0
        self._hovered = False
        self._closing = False
        self._on_dismiss = on_dismiss
        self.tag = tag
        self._card_action = actions[0][1] if actions else None
        if self._card_action is not None or self._sticky:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(16, 12, 12, 12)
        root.setSpacing(6)

        top = QtWidgets.QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)

        if badge:
            b = QtWidgets.QLabel(badge)
            b.setStyleSheet(
                f"color: {self._accent.name()}; font-size: 11px; font-weight: 600;"
                "background: rgba(128,128,128,0.14); border-radius: 6px; padding: 1px 6px;"
            )
            top.addWidget(b)

        t = QtWidgets.QLabel(title)
        t.setWordWrap(True)
        t.setStyleSheet(
            f"color: {theme.text(0.95).name(QtGui.QColor.NameFormat.HexArgb)};"
            "font-size: 13px; font-weight: 600; background: transparent;"
        )
        top.addWidget(t, 1)

        close_btn = QtWidgets.QPushButton("×")
        close_btn.setFixedSize(22, 22)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(
            f"QPushButton {{ color: {theme.text(0.55).name(QtGui.QColor.NameFormat.HexArgb)};"
            "background: transparent; border: none; font-size: 15px; border-radius: 11px; }"
            "QPushButton:hover { background: rgba(128,128,128,0.18); }"
        )
        close_btn.clicked.connect(self.dismiss)
        top.addWidget(close_btn, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(top)

        if body:
            bl = QtWidgets.QLabel(body)
            bl.setWordWrap(True)
            bl.setStyleSheet(
                f"color: {theme.text(0.75).name(QtGui.QColor.NameFormat.HexArgb)};"
                "font-size: 12px; background: transparent;"
            )
            root.addWidget(bl)

        if actions:
            row = QtWidgets.QHBoxLayout()
            row.setContentsMargins(0, 2, 0, 0)
            row.setSpacing(8)
            for idx, (label, cb) in enumerate(actions[:3]):
                btn = QtWidgets.QPushButton(label)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                if idx == 0:
                    btn.setStyleSheet(
                        f"QPushButton {{ background: {self._accent.name()}; color: #ffffff;"
                        "border: none; border-radius: 7px; padding: 4px 12px; font-size: 12px; font-weight: 600; }"
                        "QPushButton:hover { opacity: 0.9; }"
                    )
                else:
                    btn.setStyleSheet(
                        f"QPushButton {{ background: rgba(128,128,128,0.18);"
                        f"color: {theme.text(0.9).name(QtGui.QColor.NameFormat.HexArgb)};"
                        "border: none; border-radius: 7px; padding: 4px 10px; font-size: 12px; }"
                        "QPushButton:hover { background: rgba(128,128,128,0.28); }"
                    )

                def _fire(_=False, fn=cb):
                    try:
                        fn()
                    finally:
                        self.dismiss()

                btn.clicked.connect(_fire)
                row.addWidget(btn)
            row.addStretch(1)
            root.addLayout(row)

        self.adjustSize()

        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        if not self._sticky:
            self._timer.start(self._duration_ms)

        self._anim = QtCore.QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(180)
        self.setWindowOpacity(0.0)

    def show_animated(self):
        self.setWindowOpacity(1.0)
        self.show()
        self.raise_()
        self._anim.stop()
        self._anim.setStartValue(0.15)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def dismiss(self, notify_dismiss: bool = True):
        if self._closing:
            return
        self._closing = True
        self._timer.stop()
        if notify_dismiss and callable(self._on_dismiss):
            cb = self._on_dismiss
            self._on_dismiss = None
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass
        self._anim.stop()
        self._anim.setDuration(150)
        self._anim.setStartValue(self.windowOpacity())
        self._anim.setEndValue(0.0)
        self._anim.finished.connect(self._finish_close)
        self._anim.start()

    def _finish_close(self):
        self.hide()
        self.closed.emit(self)
        self.deleteLater()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and (callable(self._card_action) or self._sticky):
            try:
                if callable(self._card_action):
                    self._card_action()
            finally:
                self.dismiss()
            return
        super().mouseReleaseEvent(e)

    def enterEvent(self, e):
        self._hovered = True
        self._timer.stop()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hovered = False
        if not self._closing and not self._sticky:
            self._timer.start(min(3000, self._duration_ms))
        super().leaveEvent(e)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        bg = QtGui.QColor(24, 26, 33, 236) if theme.dark else QtGui.QColor(250, 251, 254, 240)
        bd = QtGui.QColor(255, 255, 255, 28) if theme.dark else QtGui.QColor(0, 0, 0, 22)
        path = QtGui.QPainterPath()
        path.addRoundedRect(r, 14, 14)
        p.fillPath(path, bg)
        p.setPen(QtGui.QPen(bd, 1.0))
        p.drawPath(path)

        # 左侧主题强调竖条
        bar = QtCore.QRectF(r.left() + 4, r.top() + 12, 3.5, max(16.0, r.height() - 24))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._accent)
        p.drawRoundedRect(bar, 2, 2)
        p.end()


class CornerToastManager(QtCore.QObject):
    """管理屏幕左下角堆叠提醒卡片，空队列时零定时器、零 CPU 占用。"""

    def __init__(self, dnd_fn: Callable[[], bool] | None = None, parent=None):
        super().__init__(parent)
        self._cards: list[_ToastCard] = []
        self._dnd_fn = dnd_fn

    def enabled(self) -> bool:
        return bool(cfg.get("reminders.corner_toast", True))

    def show_toast(
        self,
        title: str,
        body: str = "",
        *,
        accent: str = "#4f8cff",
        badge: str = "",
        actions: list[tuple[str, Callable[[], None]]] | None = None,
        duration_s: float = 6.5,
        ignore_dnd: bool = False,
        force: bool = False,
        sticky: bool | None = None,
        on_dismiss: Callable[[], None] | None = None,
        tag: str = "",
    ) -> bool:
        if not force and not self.enabled():
            return False
        if not ignore_dnd and self._dnd_fn and self._dnd_fn():
            return False
        # 同 tag 卡片直接替换旧的，避免同一软件刷屏堆叠
        if tag:
            for c in list(self._cards):
                if c.tag == tag:
                    self._cards.remove(c)
                    c.dismiss(notify_dismiss=False)
        while len(self._cards) >= MAX_CARDS:
            oldest = self._cards.pop(0)
            oldest.dismiss(notify_dismiss=False)
        is_sticky = bool(cfg.get("reminders.toast_sticky", True)) if sticky is None else bool(sticky)
        card = _ToastCard(title, body, accent=accent, badge=badge, actions=actions,
                          duration_s=duration_s, sticky=is_sticky, on_dismiss=on_dismiss, tag=tag)
        card.closed.connect(self._on_closed)
        self._cards.append(card)
        self._layout_cards()
        card.show_animated()
        return True

    def dismiss_tag(self, tag: str):
        if not tag:
            return
        changed = False
        for c in list(self._cards):
            if c.tag == tag:
                self._cards.remove(c)
                c.dismiss(notify_dismiss=False)
                changed = True
        if changed:
            self._layout_cards()

    def _on_closed(self, card: _ToastCard):
        if card in self._cards:
            self._cards.remove(card)
            self._layout_cards()

    def _layout_cards(self):
        scr = QtGui.QGuiApplication.primaryScreen()
        if not scr:
            return
        avail = scr.availableGeometry()
        y = avail.bottom() - EDGE_PAD
        x = avail.left() + EDGE_PAD
        for card in reversed(self._cards):
            h = card.sizeHint().height()
            y -= h
            card.move(x, y)
            y -= CARD_GAP

    def clear_all(self):
        for c in list(self._cards):
            c.dismiss()
