# -*- coding: utf-8 -*-
"""专注计时 + 轻量待办页面。"""
from __future__ import annotations

import datetime

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from ...core.config import DATA_DIR, cfg
from ..theme import G, theme
from .base import Page

NOTE_PATH = DATA_DIR / "quick_note.txt"


class FocusPage(Page):
    key = "focus"
    glyph = "\uE823"  # Segoe Fluent Icons: Clock / Timer
    title = "专注"
    height = 380

    def __init__(self, ctx):
        super().__init__(ctx)
        self._due_min = 0

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(12, 6, 12, 10)
        root.setSpacing(8)

        # ---- 1. 计时器卡片 ----
        top_box = QtWidgets.QFrame()
        top_box.setObjectName("focusCard")
        tl = QtWidgets.QVBoxLayout(top_box)
        tl.setContentsMargins(12, 10, 12, 10)
        tl.setSpacing(6)

        mode_row = QtWidgets.QHBoxLayout()
        mode_row.setSpacing(6)
        self._mode_btns: dict[str, QtWidgets.QPushButton] = {}
        for m, label in (("pomodoro", "番茄钟"), ("countdown", "倒计时"), ("stopwatch", "秒表")):
            b = QtWidgets.QPushButton(label)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, mode=m: self.ctx.focus.set_mode(mode))
            self._mode_btns[m] = b
            mode_row.addWidget(b)
        mode_row.addStretch(1)

        self._water_btn = QtWidgets.QPushButton("喝水 +1")
        self._water_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._water_btn.clicked.connect(self._drink)
        mode_row.addWidget(self._water_btn)
        tl.addLayout(mode_row)

        mid_row = QtWidgets.QHBoxLayout()
        mid_row.setSpacing(10)
        self._time_lbl = QtWidgets.QLabel("25:00")
        self._time_lbl.setStyleSheet("font-size: 28px; font-weight: 700; background: transparent;")
        mid_row.addWidget(self._time_lbl)

        self._phase_lbl = QtWidgets.QLabel("专注")
        self._phase_lbl.setStyleSheet("font-size: 12px; background: transparent;")
        mid_row.addWidget(self._phase_lbl)
        mid_row.addStretch(1)

        for mins in (15, 25, 45):
            pb = QtWidgets.QPushButton(f"{mins}m")
            pb.setFixedWidth(38)
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.clicked.connect(lambda _=False, m=mins: self.ctx.focus.set_minutes(m))
            mid_row.addWidget(pb)

        self._toggle_btn = QtWidgets.QPushButton("开始")
        self._toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle_btn.clicked.connect(self.ctx.focus.toggle)
        mid_row.addWidget(self._toggle_btn)

        self._reset_btn = QtWidgets.QPushButton("重置")
        self._reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reset_btn.clicked.connect(self.ctx.focus.reset)
        mid_row.addWidget(self._reset_btn)
        tl.addLayout(mid_row)
        root.addWidget(top_box)

        # ---- 2. 轻量待办 ----
        in_row = QtWidgets.QHBoxLayout()
        in_row.setSpacing(6)
        self._input = QtWidgets.QLineEdit()
        self._input.setPlaceholderText("记一条待办…（回车添加）")
        self._input.returnPressed.connect(self._add_todo)
        self._input.installEventFilter(self)
        in_row.addWidget(self._input, 1)

        self._due_btn = QtWidgets.QPushButton("不提醒")
        self._due_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._due_btn.clicked.connect(self._cycle_due)
        in_row.addWidget(self._due_btn)

        add_btn = QtWidgets.QPushButton("添加")
        add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_btn.clicked.connect(self._add_todo)
        in_row.addWidget(add_btn)
        root.addLayout(in_row)

        self._scroll = QtWidgets.QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list_host = QtWidgets.QWidget()
        self._list_layout = QtWidgets.QVBoxLayout(self._list_host)
        self._list_layout.setContentsMargins(0, 0, 2, 0)
        self._list_layout.setSpacing(4)
        self._list_layout.addStretch(1)
        self._scroll.setWidget(self._list_host)
        root.addWidget(self._scroll, 1)

        # ---- 3. 日程倒计时 + 随手便签 ----
        cd_row = QtWidgets.QHBoxLayout()
        cd_row.setSpacing(6)
        self._cd_lbl = QtWidgets.QLabel("")
        self._cd_lbl.setStyleSheet("font-size: 11.5px; font-weight: 600; background: transparent;")
        cd_row.addWidget(self._cd_lbl, 1)
        cd_btn = QtWidgets.QPushButton("设倒数日")
        cd_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cd_btn.clicked.connect(self._edit_countdown)
        cd_row.addWidget(cd_btn)
        root.addLayout(cd_row)

        self._note = QtWidgets.QPlainTextEdit()
        self._note.setPlaceholderText("随手便签（自动保存）…")
        self._note.setFixedHeight(48)
        self._note.installEventFilter(self)
        if NOTE_PATH.exists():
            try:
                self._note.setPlainText(NOTE_PATH.read_text(encoding="utf-8"))
            except OSError:
                pass
        self._note_save_t = QtCore.QTimer(self, singleShot=True, interval=600)
        self._note_save_t.timeout.connect(self._save_note)
        self._note.textChanged.connect(lambda: self._note_save_t.start())
        root.addWidget(self._note)

        self.ctx.focus.changed.connect(self._on_focus_changed)
        self.ctx.todos.changed.connect(self._render_todos)
        theme.changed.connect(self._apply_style)

        self._apply_style()
        self._on_focus_changed(self.ctx.focus.state())
        self._render_todos(self.ctx.todos.items())
        self._refresh_water_label()
        self._refresh_countdown()

    def eventFilter(self, obj, e):
        if obj in (getattr(self, "_input", None), getattr(self, "_note", None)) and e.type() == QtCore.QEvent.Type.MouseButtonPress:
            self.want_focus()
        return super().eventFilter(obj, e)

    def _save_note(self):
        try:
            NOTE_PATH.write_text(self._note.toPlainText()[:4000], encoding="utf-8")
        except OSError:
            pass

    def _refresh_countdown(self):
        title = str(cfg.get("focus.countdown_title") or "").strip()
        ds = str(cfg.get("focus.countdown_date") or "").strip()
        if not title or not ds:
            self._cd_lbl.setText("日程倒计时：未设置")
            return
        try:
            target = datetime.date.fromisoformat(ds)
            days = (target - datetime.date.today()).days
            if days > 0:
                self._cd_lbl.setText(f"距「{title}」还有 {days} 天（{ds}）")
            elif days == 0:
                self._cd_lbl.setText(f"今天就是「{title}」！")
            else:
                self._cd_lbl.setText(f"「{title}」已过 {-days} 天（{ds}）")
        except ValueError:
            self._cd_lbl.setText("日程倒计时：日期格式请用 YYYY-MM-DD")

    def _edit_countdown(self):
        self.want_focus()
        cur_t = str(cfg.get("focus.countdown_title") or "放假")
        cur_d = str(cfg.get("focus.countdown_date") or (datetime.date.today() + datetime.timedelta(days=30)).isoformat())
        title, ok1 = QtWidgets.QInputDialog.getText(self, "日程倒计时", "目标名称：", text=cur_t)
        if not ok1:
            return
        ds, ok2 = QtWidgets.QInputDialog.getText(self, "日程倒计时", "目标日期（YYYY-MM-DD）：", text=cur_d)
        if not ok2:
            return
        cfg.set("focus.countdown_title", title.strip(), save=False)
        cfg.set("focus.countdown_date", ds.strip())
        self._refresh_countdown()

    def _apply_style(self):
        fg = theme.text(0.92).name(QtGui.QColor.NameFormat.HexArgb)
        sub = theme.text(0.6).name(QtGui.QColor.NameFormat.HexArgb)
        card_bg = "rgba(255,255,255,0.06)" if theme.dark else "rgba(0,0,0,0.045)"
        btn_bg = "rgba(255,255,255,0.10)" if theme.dark else "rgba(0,0,0,0.06)"
        btn_hv = "rgba(255,255,255,0.18)" if theme.dark else "rgba(0,0,0,0.12)"
        acc = theme.accent.name()
        self.setStyleSheet(
            f"#focusCard {{ background: {card_bg}; border-radius: 12px; }}"
            f"QLabel {{ color: {fg}; background: transparent; }}"
            f"QLineEdit, QPlainTextEdit {{ color: {fg}; background: {card_bg}; border: 1px solid rgba(128,128,128,0.25);"
            "border-radius: 8px; padding: 5px 8px; font-size: 12px; }"
            f"QPushButton {{ color: {fg}; background: {btn_bg}; border: none; border-radius: 7px;"
            "padding: 4px 8px; font-size: 11px; }"
            f"QPushButton:hover {{ background: {btn_hv}; }}"
            "QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }"
        )
        self._phase_lbl.setStyleSheet(f"color: {sub}; font-size: 12px; background: transparent;")
        self._toggle_btn.setStyleSheet(
            f"QPushButton {{ background: {acc}; color: #fff; border: none; border-radius: 7px;"
            "padding: 4px 12px; font-size: 12px; font-weight: 600; }"
        )

    def _on_focus_changed(self, st: dict):
        self._time_lbl.setText(st["text"])
        self._phase_lbl.setText(st["label"])
        self._toggle_btn.setText("暂停" if st["running"] else "开始")
        acc = theme.accent.name()
        for m, b in self._mode_btns.items():
            if m == st["mode"]:
                b.setStyleSheet(
                    f"QPushButton {{ background: {acc}; color: #fff; border: none; border-radius: 7px;"
                    "padding: 3px 9px; font-size: 11px; font-weight: 600; }"
                )
            else:
                b.setStyleSheet("")

    def _refresh_water_label(self):
        if hasattr(self.ctx, "health"):
            ml = self.ctx.health.today_water_ml()
            self._water_btn.setText(f"💧 {ml}ml +1")

    def _drink(self):
        if hasattr(self.ctx, "health"):
            ml, goal = self.ctx.health.drink_cup()
            self._refresh_water_label()
            if hasattr(self.ctx, "toast"):
                self.ctx.toast.show_toast("已记录喝水", f"今日进度 {ml} / {goal} ml", accent="#38bdf8", badge="健康", duration_s=3.0)

    def _cycle_due(self):
        opts = [0, 10, 30, 60]
        i = (opts.index(self._due_min) + 1) % len(opts) if self._due_min in opts else 0
        self._due_min = opts[i]
        self._due_btn.setText("不提醒" if self._due_min == 0 else f"+{self._due_min}m")

    def _add_todo(self):
        txt = self._input.text().strip()
        if not txt:
            return
        self.ctx.todos.add(txt, due_minutes=self._due_min)
        self._input.clear()
        self._due_min = 0
        self._due_btn.setText("不提醒")

    def _render_todos(self, items: list[dict]):
        while self._list_layout.count() > 1:
            w = self._list_layout.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        if not items:
            empty = QtWidgets.QLabel("暂无待办，在上方输入一条吧")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet(f"color: {theme.text(0.45).name(QtGui.QColor.NameFormat.HexArgb)}; padding: 18px; font-size: 12px;")
            self._list_layout.insertWidget(0, empty)
            return
        fg = theme.text(0.9).name(QtGui.QColor.NameFormat.HexArgb)
        done_fg = theme.text(0.42).name(QtGui.QColor.NameFormat.HexArgb)
        sub_fg = theme.text(0.55).name(QtGui.QColor.NameFormat.HexArgb)
        for idx, it in enumerate(items[:40]):
            row = QtWidgets.QWidget()
            hl = QtWidgets.QHBoxLayout(row)
            hl.setContentsMargins(6, 3, 4, 3)
            hl.setSpacing(6)

            cb = QtWidgets.QCheckBox()
            cb.setChecked(bool(it.get("done")))
            cb.clicked.connect(lambda _=False, tid=it["id"]: self.ctx.todos.toggle(tid))
            hl.addWidget(cb)

            lbl = QtWidgets.QLabel(it["text"])
            lbl.setWordWrap(True)
            if it.get("done"):
                lbl.setStyleSheet(f"color: {done_fg}; text-decoration: line-through; font-size: 12px;")
            else:
                lbl.setStyleSheet(f"color: {fg}; font-size: 12px;")
            hl.addWidget(lbl, 1)

            if it.get("due_ts") and not it.get("done"):
                dt = datetime.datetime.fromtimestamp(it["due_ts"]).strftime("%H:%M")
                dl = QtWidgets.QLabel(dt)
                dl.setStyleSheet(f"color: {sub_fg}; font-size: 11px;")
                hl.addWidget(dl)

            rm = QtWidgets.QPushButton("×")
            rm.setFixedSize(20, 20)
            rm.setCursor(Qt.CursorShape.PointingHandCursor)
            rm.clicked.connect(lambda _=False, tid=it["id"]: self.ctx.todos.delete(tid))
            hl.addWidget(rm)
            self._list_layout.insertWidget(idx, row)
