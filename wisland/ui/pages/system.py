# -*- coding: utf-8 -*-
"""控制中心（音量 / 亮度 / WiFi / 蓝牙 / Clash Verge）、窗口切换、性能监控。"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from ...core.bg import run_bg
from ..anim import Spring, clamp
from ..theme import G, W, icon_font, theme, ui_font
from ..widgets import (Card, Hoverable, IconButton, Label, PillButton, ScrollArea, Segmented, Slider, Sparkline,
                       Themed, Tile, fmt_bytes, hbox, painter, vbox)
from .base import Page

Qt = QtCore.Qt
MODES = [("rule", "规则"), ("global", "全局"), ("direct", "直连")]


def short_node(name: str) -> str:
    """"JMS-1411881@c51s2.xxx:443" -> "c51s2"（@ 后面 5 个字符）。"""
    if "@" in name:
        return name.split("@", 1)[1][:5]
    return name


def _close_on_outside_click(m: QtWidgets.QMenu):
    """灵动岛不抢焦点，Qt 的"点外面关闭菜单"不会触发；这里轮询鼠标键，点到菜单外就关闭。"""
    import ctypes
    u32 = ctypes.WinDLL("user32")
    st = {"armed": False}
    t = QtCore.QTimer(m)
    t.setInterval(25)

    def down() -> bool:
        return any(u32.GetAsyncKeyState(k) & 0x8000 for k in (0x01, 0x02, 0x04))

    def tick():
        if not m.isVisible():
            t.stop()
            return
        if not st["armed"]:
            st["armed"] = not down()          # 先等打开菜单的那次按键松开
            return
        if down():
            pos = QtGui.QCursor.pos()
            menus = [w for w in QtWidgets.QApplication.topLevelWidgets()
                     if isinstance(w, QtWidgets.QMenu) and w.isVisible()]
            if not any(w.geometry().contains(pos) for w in menus):
                m.close()
                t.stop()
    t.timeout.connect(tick)
    m.aboutToShow.connect(lambda: (st.update(armed=False), t.start()))
    m.aboutToHide.connect(t.stop)


def styled_menu(parent=None) -> QtWidgets.QMenu:
    m = QtWidgets.QMenu(parent)
    _close_on_outside_click(m)
    m.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    m.setWindowFlag(Qt.WindowType.FramelessWindowHint)
    m.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint)
    bg, fg, sel = theme.menu_qss()
    m.setStyleSheet(
        f"QMenu{{background:{bg};border-radius:14px;padding:6px;color:{fg};font-family:'HarmonyOS Sans','Microsoft YaHei UI';font-size:13px}}"
        f"QMenu::item{{padding:6px 22px 6px 14px;border-radius:9px}}"
        f"QMenu::item:selected{{background:{sel}}}"
        f"QMenu::item:disabled{{color:gray}}"
        "QMenu::separator{height:6px;background:transparent}"
        "QMenu::indicator{width:0}")
    return m


class _SwitchPill(Hoverable):
    """胶囊开关按钮（Clash 卡片底部的 系统代理 / TUN）。"""
    def __init__(self, glyph: str, title: str, parent=None, height: int = 30):
        super().__init__(parent)
        self.glyph = glyph
        self.title = title
        self.on = False
        self._on_s = Spring(0, 420, 0.85, 0.005)
        self.setFixedHeight(height)

    def set_on(self, on: bool):
        on = bool(on)
        if on != self.on:
            self.on = on
            self._on_s.to(1.0 if on else 0.0)
            self._kick()

    def _tick(self):
        self._on_s.step(0.016)
        super()._tick()
        if not self._on_s.rest and not self._timer.isActive():
            self._timer.start()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        t = clamp(self._on_s.x, 0.0, 1.0)
        off = theme.card(1.0 + 0.4 * self._hover.x)
        on_c = theme.on_color()
        bg = QtGui.QColor(
            round(off.red() + (on_c.red() - off.red()) * t),
            round(off.green() + (on_c.green() - off.green()) * t),
            round(off.blue() + (on_c.blue() - off.blue()) * t),
            round(off.alpha() + (245 - off.alpha()) * t))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        fg = theme.on_fg() if t > 0.5 else theme.text(0.88)
        p.setPen(fg)
        x = r.x() + 10
        p.setFont(icon_font(12.5))
        p.drawText(QtCore.QRectF(x, r.y(), 16, r.height()), Qt.AlignmentFlag.AlignCenter, self.glyph)
        x += 19
        sw_w, sw_h = 26.0, 14.0
        sw_r = QtCore.QRectF(r.right() - sw_w - 8, r.center().y() - sw_h / 2, sw_w, sw_h)
        p.setFont(ui_font(12, W.Medium))
        tw = max(0, sw_r.left() - x - 6)
        p.drawText(QtCore.QRectF(x, r.y(), tw, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   QtGui.QFontMetrics(p.font()).elidedText(self.title, Qt.TextElideMode.ElideRight, int(tw)))
        # 右侧小拨动开关
        p.setBrush(QtGui.QColor(255, 255, 255, 85) if t > 0.5 else theme.track())
        p.drawRoundedRect(sw_r, sw_h / 2, sw_h / 2)
        kd = sw_h - 4
        kx = sw_r.x() + 2 + (sw_w - sw_h) * t
        p.setBrush(QtGui.QColor(255, 255, 255, 240))
        p.drawEllipse(QtCore.QRectF(kx, sw_r.y() + 2, kd, kd))


class _AppIconBtn(Hoverable):
    """音量合成器行左侧的应用图标，点击静音。"""
    def __init__(self, pm: QtGui.QPixmap | None, muted: bool = False, parent=None):
        super().__init__(parent)
        self.pm = pm
        self.muted = muted
        self.setFixedSize(24, 24)
        self.setToolTip("点击静音 / 取消静音")

    def set_data(self, pm: QtGui.QPixmap | None, muted: bool):
        if pm is not None:
            self.pm = pm
        self.muted = muted
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        if self._hover.x > 0.01:
            bg = QtGui.QColor(theme.hover())
            bg.setAlphaF(bg.alphaF() * self._hover.x)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(r, 6, 6)
        if self.muted:
            p.setOpacity(0.38)
        if self.pm and not self.pm.isNull():
            ir = r.adjusted(2, 2, -2, -2)
            p.drawPixmap(ir.toRect(), self.pm)
        else:
            p.setFont(icon_font(14))
            p.setPen(theme.text(0.85))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, G.APPS)
        if self.muted:
            p.setOpacity(1.0)
            p.setPen(QtGui.QPen(theme.up(), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QtCore.QPointF(r.left() + 4, r.bottom() - 4), QtCore.QPointF(r.right() - 4, r.top() + 4))


class _MiniSlider(Slider):
    """无左侧图标的紧凑型音量滑块（音量合成器用）。"""
    def __init__(self, parent=None, height: int = 24):
        super().__init__("", parent, height=height)

    def mousePressEvent(self, e):
        self._icon_press = False
        self.dragging = True
        self.value = self._val_at(e.position().x())
        self.shown.to(self.value)
        self._kick()
        self.moved.emit(self.value)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        rad = r.height() / 2
        path = QtGui.QPainterPath()
        path.addRoundedRect(r, rad, rad)
        p.fillPath(path, theme.track())
        v = clamp(self.shown.x, 0, 1)
        if v > 0:
            fw = max(r.height(), r.width() * v)
            fr = QtCore.QRectF(r.x(), r.y(), fw, r.height())
            fp = QtGui.QPainterPath()
            fp.addRoundedRect(fr, rad, rad)
            p.fillPath(fp, theme.fill())
        txt = self.label or f"{round(v * 100)}"
        p.setFont(ui_font(11, W.Medium, num=True))
        p.setPen(QtGui.QColor(30, 30, 34, 180) if v > 0.72 else theme.text2())
        p.drawText(r.adjusted(0, 0, -10, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, txt)


class _MixerRow(QtWidgets.QWidget):
    def __init__(self, key: str, name: str, pm: QtGui.QPixmap | None, vol: float, muted: bool,
                 on_vol, on_mute, parent=None):
        super().__init__(parent)
        self.key = key
        self.icon_btn = _AppIconBtn(pm, muted)
        self.icon_btn.clicked.connect(lambda: on_mute(self.key))
        self.name_lbl = Label(name, 12, W.Medium)
        self.name_lbl.setFixedWidth(84)
        self.slider = _MiniSlider(height=24)
        self.slider.set_value(0.0 if muted else vol, animate=False)
        self.slider.label = "静音" if muted else ""
        self.slider.moved.connect(lambda v: on_vol(self.key, v))
        self.setFixedHeight(28)
        self.setLayout(hbox(self.icon_btn, self.name_lbl, (self.slider, 1), spacing=6))

    def sync(self, name: str, pm: QtGui.QPixmap | None, vol: float, muted: bool):
        self.name_lbl.setText(name)
        self.icon_btn.set_data(pm, muted)
        if not self.slider.dragging:
            self.slider.label = "静音" if muted else ""
            self.slider.set_value(0.0 if muted else vol)


class ControlsPage(Page):
    key, glyph, title, height = "ctl", G.SLIDERS, "控制", 290

    def __init__(self, ctx):
        super().__init__(ctx)
        self.vol = Slider(G.VOLUME)
        self.bri = Slider(G.SUN)
        self.vol.moved.connect(self._set_vol)
        self.vol.icon_clicked.connect(lambda: ctx.audio.toggle_mute())
        self.bri.moved.connect(lambda v: ctx.brightness.set(None, round(v * 100)))

        # 右上 2x2 磁贴：WLAN / 蓝牙 / 移动热点 / 声音输出
        self.wifi = Tile(G.WIFI, "WLAN")
        self.bt = Tile(G.BT, "蓝牙")
        self.hotspot = Tile(G.HOTSPOT, "移动热点")
        self.output = Tile(G.HEADPHONE, "声音输出")
        self._radio = {}
        self._clash = {}
        self.wifi.clicked.connect(lambda: self._toggle("wifi"))
        self.bt.clicked.connect(lambda: self._toggle("bt"))
        self.hotspot.clicked.connect(self._toggle_hotspot)
        self.output.clicked.connect(self._output_menu)
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(8)
        grid.setContentsMargins(0, 0, 0, 0)
        for i, t in enumerate((self.wifi, self.bt, self.hotspot, self.output)):
            grid.addWidget(t, i // 2, i % 2)
        gw = QtWidgets.QWidget()
        gw.setLayout(grid)

        # 左下 Clash 卡片（集成系统代理与 TUN 开关）
        self.card = Card(radius=18)
        self.mode = Segmented([n for _, n in MODES], height=28)
        self.mode.changed.connect(lambda i: ctx.clash.set_mode(MODES[i][0]))
        self.node = PillButton("节点", G.GLOBE, height=30)
        self.node.clicked.connect(self._node_menu)
        self.node.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        self.proxy_sw = _SwitchPill(G.GLOBE, "系统代理", height=30)
        self.tun_sw = _SwitchPill(G.BOLT, "TUN", height=30)
        self.proxy_sw.clicked.connect(lambda: ctx.clash.set_sysproxy(not self._clash.get("sysproxy")))
        self.tun_sw.clicked.connect(lambda: ctx.clash.set_tun(not self._clash.get("tun")))
        self.speed = Label("", 11.5, level=2, num=True)
        self.clash_state = Label("Clash Verge", 13, W.DemiBold)
        openv = IconButton(G.OPEN, 26, 12, "打开 Clash Verge")
        openv.clicked.connect(lambda: ctx.clash.open_app())
        self.card.setLayout(vbox(
            hbox(self.clash_state, None, self.speed, openv, spacing=6),
            self.mode,
            self.node,
            hbox((self.proxy_sw, 1), (self.tun_sw, 1), spacing=8),
            spacing=8, margins=(14, 12, 12, 12)))
        self.card.hide()

        # 左下 硬件温控卡片（无 Clash Verge 时显示，参考温控卡片风格）
        self.hw_card = Card(radius=18)
        self.hw_head_r = Label("CPU --%  GPU --°", 11.5, level=2, num=True)
        self.hw_gpu_v = Label("--", 12, W.Medium, num=True)
        self.hw_vram_v = Label("--", 12, W.Medium, num=True)
        self.hw_bat_v = Label("--", 12, W.Medium, num=True)
        self.hw_card.setLayout(vbox(
            hbox(Label("硬件状态", 13, W.DemiBold), None, self.hw_head_r),
            hbox(Label("显卡负载 / 功耗", 12, level=2), None, self.hw_gpu_v),
            hbox(Label("显存占用", 12, level=2), None, self.hw_vram_v),
            hbox(Label("电源 / 电池", 12, level=2), None, self.hw_bat_v),
            spacing=6, margins=(14, 11, 14, 11)))
        self._hw_busy = False

        # 右下 音量合成器卡片
        self.mixer_card = Card(radius=18)
        self._mix_rows: dict[str, _MixerRow] = {}
        self._mix_box = vbox(spacing=6, margins=(0, 0, 4, 0))
        self._mix_box.addStretch(1)
        self._mix_empty = Label("暂无发声应用", 11.5, level=3, align=Qt.AlignmentFlag.AlignCenter)
        self._mix_box.insertWidget(0, self._mix_empty)
        mix_wrap = QtWidgets.QWidget()
        mix_wrap.setLayout(self._mix_box)
        self._mix_scroll = ScrollArea()
        self._mix_scroll.setWidget(mix_wrap)
        self.mixer_card.setLayout(vbox(
            hbox(Label("音量合成器", 12.5, W.DemiBold), None, Label("点击应用图标静音", 10.5, level=3)),
            (self._mix_scroll, 1),
            spacing=6, margins=(12, 10, 10, 10)))

        self._mix_timer = QtCore.QTimer(self, interval=3000, timeout=self._on_tick)

        left = vbox(self.vol, self.bri, self.card, (self.hw_card, 1), spacing=8)
        right = vbox(gw, (self.mixer_card, 1), spacing=8)
        rw = QtWidgets.QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(288)
        self.setLayout(hbox((left, 1), rw, spacing=10))

    def _toggle(self, kind: str):
        """可用就切换开关；检测不到（台式机没蓝牙 / 驱动不支持）时打开对应的系统设置页。"""
        import os
        if not self._radio.get(f"{kind}_available", False):
            os.startfile("ms-settings:" + ("bluetooth" if kind == "bt" else "network-wifi"))  # noqa: S606
            if self.island:
                self.island.collapse()
            return
        if kind == "bt":
            self.ctx.radio.set_bluetooth(not self._radio.get("bt_on"))
        else:
            self.ctx.radio.set_wifi(not self._radio.get("wifi_on"))

    def _toggle_hotspot(self):
        import os
        if not self._radio.get("hotspot_available", False):
            os.startfile("ms-settings:network-mobilehotspot")  # noqa: S606
            if self.island:
                self.island.collapse()
            return
        target = not self._radio.get("hotspot_on", False)
        self.hotspot.set_state(target, "切换中…")
        self.ctx.radio.set_hotspot(target)

    def _output_menu(self):
        devs = self.ctx.audio.list_outputs()
        if not devs:
            import os
            os.startfile("ms-settings:sound")  # noqa: S606
            if self.island:
                self.island.collapse()
            return
        m = styled_menu(self)
        for d in devs:
            a = m.addAction(("✓  " if d["active"] else "    ") + d["name"])
            a.triggered.connect(lambda _=False, did=d["id"]: self.ctx.audio.set_output(did))
        if self.island:
            self.island.locks.add("menu")
            m.aboutToHide.connect(lambda: self.island.locks.discard("menu"))
        m.popup(QtGui.QCursor.pos())

    def _set_vol(self, v: float):
        a = self.ctx.audio
        a.set_volume(v)
        if v > 0.001 and a.muted():
            a.set_muted(False)          # 调大音量时顺便取消静音（否则看起来"没反应"）

    def _set_app_vol(self, key: str, v: float):
        self.ctx.audio.set_app_volume(key, v)
        row = self._mix_rows.get(key)
        if row and v > 0.001 and row.icon_btn.muted:
            row.icon_btn.set_data(None, False)
            row.slider.label = ""

    def _toggle_app_mute(self, key: str):
        res = self.ctx.audio.toggle_app_mute(key)
        row = self._mix_rows.get(key)
        if res is not None and row is not None:
            vol, muted = res
            row.sync(row.name_lbl.text(), None, vol, muted)

    def _on_tick(self):
        self._refresh_mixer()
        self._poll_hw()

    def _refresh_mixer(self):
        if any(r.slider.dragging for r in self._mix_rows.values()):
            return
        sessions = self.ctx.audio.list_sessions()
        seen = set()
        for idx, s in enumerate(sessions):
            key = s["key"]
            seen.add(key)
            img = self.ctx.windows._exe_icon(s["exe"]) if s.get("exe") else None
            pm = QtGui.QPixmap.fromImage(img) if isinstance(img, QtGui.QImage) and not img.isNull() else None
            row = self._mix_rows.get(key)
            if row is None:
                row = _MixerRow(key, s["name"], pm, s["volume"], s["muted"],
                                self._set_app_vol, self._toggle_app_mute)
                self._mix_rows[key] = row
                self._mix_box.insertWidget(self._mix_box.count() - 1, row)
            else:
                row.sync(s["name"], pm, s["volume"], s["muted"])
        for key in list(self._mix_rows):
            if key not in seen:
                w = self._mix_rows.pop(key)
                self._mix_box.removeWidget(w)
                w.deleteLater()
        self._mix_empty.setVisible(not sessions)

    # --- 数据 ---
    def set_volume(self, v: float, muted: bool):
        self.vol.glyph = G.MUTE if muted else (G.VOLUME_LOW if v < 0.34 else G.VOLUME)
        self.vol.label = "静音" if muted else ""
        self.vol.set_value(v)

    def set_output(self, _dev_id: str, name: str):
        self.output.set_state(bool(name), name or "无输出设备", bool(name))

    def set_brightness(self, mons: list):
        if not mons:
            self.bri.label = "不支持"
            self.bri.update()
            return
        vals = [m.get("brightness") for m in mons if m.get("brightness") is not None]
        if vals:
            self.bri.label = ""
            self.bri.set_value(sum(vals) / len(vals) / 100)

    def set_radio(self, d: dict):
        self._radio = d
        self.wifi.set_state(bool(d.get("wifi_on")),
                            (d.get("wifi_ssid") or ("已开启" if d.get("wifi_on") else "已关闭"))
                            + (f" · {d['wifi_signal']}%" if d.get("wifi_signal") and d.get("wifi_ssid") else ""),
                            d.get("wifi_available", True))
        bt_ok = d.get("bt_available", True)
        self.bt.set_state(bool(d.get("bt_on")),
                          ("已开启" if d.get("bt_on") else "已关闭") if bt_ok else "未检测到 · 点击打开设置", bt_ok)
        hs_ok = d.get("hotspot_available", False)
        hs_on = bool(d.get("hotspot_on"))
        hs_ssid = d.get("hotspot_ssid") or ""
        hs_sub = (hs_ssid or "已开启") if hs_on else (hs_ssid or ("已关闭" if hs_ok else "不可用"))
        self.hotspot.set_state(hs_on, hs_sub, hs_ok)

    def set_clash(self, d: dict):
        self._clash = d
        ok = bool(d.get("ok"))
        self.card.setVisible(ok)
        self.hw_card.setVisible(not ok)
        self.proxy_sw.set_on(bool(d.get("sysproxy")))
        self.tun_sw.set_on(bool(d.get("tun")))
        if ok:
            self.clash_state.setText("Clash Verge")
            self.speed.setText(f"↑ {fmt_bytes(d.get('up', 0), True)}   ↓ {fmt_bytes(d.get('down', 0), True)}")
            keys = [k for k, _ in MODES]
            if d.get("mode") in keys:
                self.mode.set_index(keys.index(d["mode"]))
            delay = d.get("delay")
            node = short_node(d.get("node") or "—")
            self.node.set_text(f"{node}" + (f"  {delay}ms" if delay else ""))
        else:
            self.clash_state.setText("Clash 未运行")
            self.speed.setText(d.get("error") or "")
            self.node.set_text("—")

    def _node_menu(self):
        d = self._clash
        nodes = d.get("nodes") or []
        if not nodes:
            return
        m = styled_menu(self)
        group = d.get("group")
        for n in nodes[:60]:
            a = m.addAction(("✓  " if n == d.get("node") else "    ") + short_node(n) + ("" if "@" not in n else f"    {n.split('@')[0]}"))
            a.triggered.connect(lambda _=False, n=n: self.ctx.clash.select(group, n))
        m.addSeparator()
        t = m.addAction("    测试当前节点延迟")
        t.triggered.connect(lambda: self.ctx.clash.test_delay(d.get("node"), lambda ms: self.node.set_text(
            f"{short_node(d.get('node') or '')}  {ms}ms" if ms else f"{short_node(d.get('node') or '')}  超时")))
        if self.island:
            self.island.locks.add("menu")
            m.aboutToHide.connect(lambda: self.island.locks.discard("menu"))
        m.popup(QtGui.QCursor.pos())

    def on_show(self):
        super().on_show()
        self.ctx.brightness.refresh()
        self.ctx.radio.refresh()
        did, name = self.ctx.audio.current_output()
        self.set_output(did, name)
        # 延迟到页面切换动画完成后再扫描音频会话，避免主线程卡顿掉帧
        QtCore.QTimer.singleShot(240, self._refresh_if_active)
        self._mix_timer.start()

    def _refresh_if_active(self):
        if self.active:
            self._refresh_mixer()
            self._poll_hw()

    def _poll_hw(self):
        if self._hw_busy or not self.hw_card.isVisible():
            return
        from ...services.system import sample_hw_snapshot
        self._hw_busy = True

        def done(d):
            self._hw_busy = False
            cpu = d.get("cpu")
            gt = d.get("gpu_temp")
            self.hw_head_r.setText(f"CPU {cpu if cpu is not None else '--'}%   GPU {gt if gt is not None else '--'}°")
            gu = d.get("gpu")
            gp = d.get("gpu_power")
            gc = d.get("gpu_clock")
            if gu is not None:
                pw = f"{gp:.1f}W" if gp is not None else "--"
                clk = f" · {gc}MHz" if gc is not None else ""
                self.hw_gpu_v.setText(f"{gu}% · {pw}{clk}")
            else:
                self.hw_gpu_v.setText("--")
            mu, mt = d.get("gpu_mem_used"), d.get("gpu_mem_total")
            self.hw_vram_v.setText(f"{mu / 1024:.1f} / {mt / 1024:.1f} GB" if mu is not None and mt else "--")
            bat, plug = d.get("battery"), d.get("plugged")
            if bat is not None:
                self.hw_bat_v.setText(f"{bat}% · {'已接通电源' if plug else '电池供电'}")
            else:
                self.hw_bat_v.setText(f"内存 {d.get('mem', '--')}%")

        def err(_e):
            self._hw_busy = False

        run_bg(sample_hw_snapshot, on_done=done, on_error=err)

    def on_hide(self):
        super().on_hide()
        self._mix_timer.stop()


# ======================================================================== 窗口切换
class WinCard(Hoverable):
    closed = QtCore.Signal()

    def __init__(self, info: dict, parent=None):
        super().__init__(parent)
        self.info = info
        img = info.get("icon")
        self.pm = QtGui.QPixmap.fromImage(img) if isinstance(img, QtGui.QImage) and not img.isNull() else None
        self.setFixedHeight(54)
        self.setToolTip(f"{info.get('title')}\n{info.get('exe')}")

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.MiddleButton or (
                e.button() == Qt.MouseButton.LeftButton and self._close_rect().contains(e.position())):
            self.closed.emit()
            return
        super().mouseReleaseEvent(e)

    def _close_rect(self):
        return QtCore.QRectF(self.width() - 26, 6, 20, 20)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.card(1.0 + 0.7 * self._hover.x) if not self.info.get("active") else theme.active_pill())
        p.drawRoundedRect(r, 14, 14)
        ir = QtCore.QRectF(r.x() + 10, r.center().y() - 14, 28, 28)
        if self.pm is not None:
            p.drawPixmap(ir.toRect(), self.pm)
        else:
            p.setFont(icon_font(18))
            p.setPen(theme.text(0.8))
            p.drawText(ir, Qt.AlignmentFlag.AlignCenter, G.APPS)
        tx = ir.right() + 9
        tw = r.right() - tx - (26 if self._hover.x > 0.3 else 8)
        p.setFont(ui_font(12.5, W.Medium))
        p.setPen(theme.text())
        fm = QtGui.QFontMetrics(p.font())
        p.drawText(QtCore.QRectF(tx, r.y() + 8, tw, 20), Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(self.info.get("title", ""), Qt.TextElideMode.ElideRight, int(tw)))
        p.setFont(ui_font(10.5))
        p.setPen(theme.text3())
        p.drawText(QtCore.QRectF(tx, r.y() + 27, tw, 18), Qt.AlignmentFlag.AlignVCenter,
                   (self.info.get("exe") or "").removesuffix(".exe"))
        if self._hover.x > 0.05:
            cr = self._close_rect()
            c = theme.text(0.55 * self._hover.x)
            p.setFont(icon_font(10))
            p.setPen(c)
            p.drawText(cr, Qt.AlignmentFlag.AlignCenter, G.CLOSE)


class TasksPage(Page):
    key, glyph, title, height = "tasks", G.WINDOWS, "窗口", 300

    def __init__(self, ctx):
        super().__init__(ctx)
        self.sc = ScrollArea()
        self.grid = QtWidgets.QGridLayout(self.sc.inner)
        self.grid.setContentsMargins(0, 0, 4, 0)
        self.grid.setSpacing(8)
        self.count = Label("", 12, level=3)
        self.setLayout(vbox(hbox(Label("点击切换 · 中键或 × 关闭", 12, level=2), None, self.count), (self.sc, 1), spacing=8))
        self.timer = QtCore.QTimer(self, interval=2000, timeout=self.refresh)
        self._sig = None

    def refresh(self):
        wins = self.ctx.windows.list_windows()
        sig = tuple((w["hwnd"], w["title"], w.get("active")) for w in wins)
        if sig == self._sig:
            return
        self._sig = sig
        while self.grid.count():
            it = self.grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        cols = 3
        for i, w in enumerate(wins):
            c = WinCard(w)
            c.clicked.connect(lambda h=w["hwnd"]: self._activate(h))
            c.closed.connect(lambda h=w["hwnd"]: self._close(h))
            self.grid.addWidget(c, i // cols, i % cols)
        for k in range(cols):
            self.grid.setColumnStretch(k, 1)
        self.grid.setRowStretch(len(wins) // cols + 1, 1)
        self.count.setText(f"{len(wins)} 个窗口")
        rows = (len(wins) + cols - 1) // cols
        self.set_height(int(clamp(30 + rows * 62, 120, 330)))

    def _activate(self, hwnd):
        if self.island:
            self.island.collapse()
        QtCore.QTimer.singleShot(60, lambda: self.ctx.windows.activate(hwnd))

    def _close(self, hwnd):
        self.ctx.windows.close(hwnd)
        QtCore.QTimer.singleShot(400, self.refresh)

    def on_show(self):
        super().on_show()
        self._sig = None
        self.refresh()
        self.timer.start()

    def on_hide(self):
        super().on_hide()
        self.timer.stop()


# ======================================================================== 性能
class Meter(Card):
    def __init__(self, title: str, color: str, parent=None):
        super().__init__(parent, 18)
        self.t = Label(title, 12, W.DemiBold, level=2)
        self.v = Label("--", 22, W.DemiBold, num=True)
        self.v.setFixedHeight(30)
        self.sub = Label("", 10.5, level=3)
        self.spark = Sparkline(color=QtGui.QColor(color), fixed_max=100)
        self.spark.setFixedHeight(40)
        self.setLayout(vbox(hbox(self.t, None, self.sub), self.v, self.spark, spacing=0, margins=(12, 8, 12, 8)))


class PerfPage(Page):
    key, glyph, title, height = "perf", G.PULSE, "性能", 296

    def __init__(self, ctx):
        super().__init__(ctx)
        self.cpu = Meter("CPU", "#4f8cff")
        self.gpu = Meter("GPU", "#bf5af2")
        self.mem = Meter("内存", "#30d158")
        self.net = Card(radius=18)
        self.net_up = Label("", 12, W.Medium, num=True)
        self.net_dn = Label("", 12, W.Medium, num=True)
        self.disk = Label("", 11, level=3, num=True)
        self.sp_up = Sparkline(color=QtGui.QColor("#ff9f0a"))
        self.sp_dn = Sparkline(color=QtGui.QColor("#64d2ff"))
        for s in (self.sp_up, self.sp_dn):
            s.setFixedHeight(28)
        self.net.setLayout(vbox(hbox(Label("网络", 12, W.DemiBold, level=2), None, self.disk),
                                hbox(self.net_up, (self.sp_up, 1), spacing=6),
                                hbox(self.net_dn, (self.sp_dn, 1), spacing=6), spacing=2, margins=(12, 8, 12, 8)))
        self.top = Label("", 11.5, level=2, wrap=True)
        self.top.setFixedHeight(84)
        topcard = Card(radius=18)
        topcard.setLayout(vbox(Label("占用最高", 12, W.DemiBold, level=2), self.top, spacing=2, margins=(12, 8, 12, 8)))
        self.setLayout(vbox(hbox(self.cpu, self.gpu, self.mem, spacing=8),
                            hbox((self.net, 3), (topcard, 2), spacing=8), spacing=8))
        self.ttimer = QtCore.QTimer(self, interval=3000, timeout=self._top)
        for l in (self.net_up, self.net_dn):
            l.setFixedWidth(84)

    def set_data(self, d: dict):
        if not self.active:
            return
        h = d.get("history") or {}
        self.cpu.v.setText(f"{d.get('cpu', 0):.0f}%")
        self.cpu.spark.set_values(h.get("cpu") or [])
        cores = d.get("cpu_per_core") or []
        self.cpu.sub.setText(f"{len(cores)} 线程" if cores else "")
        g = d.get("gpu")
        self.gpu.v.setText("--" if g is None else f"{g:.0f}%")
        self.gpu.spark.set_values([x for x in (h.get("gpu") or []) if x is not None])
        gm = d.get("gpu_mem")
        self.gpu.sub.setText(f"显存 {fmt_bytes(gm)}" if gm else "")
        self.mem.v.setText(f"{d.get('mem_pct', 0):.0f}%")
        self.mem.spark.set_values(h.get("mem") or [])
        self.mem.sub.setText(f"{fmt_bytes(d.get('mem_used', 0))} / {fmt_bytes(d.get('mem_total', 0))}")
        self.net_up.setText(f"↑ {fmt_bytes(d.get('net_up', 0), True)}")
        self.net_dn.setText(f"↓ {fmt_bytes(d.get('net_down', 0), True)}")
        self.sp_up.set_values(h.get("net_up") or [])
        self.sp_dn.set_values(h.get("net_down") or [])
        self.disk.setText(f"磁盘 读 {fmt_bytes(d.get('disk_r', 0), True)} · 写 {fmt_bytes(d.get('disk_w', 0), True)}")

    def _top(self):
        def done(rows):
            if rows:
                self.top.setText("\n".join(f"{r['name'].removesuffix('.exe')[:18]:<18}  {r['cpu']:.1f}%  {fmt_bytes(r['mem'])}"
                                           for r in rows[:4]))
        run_bg(self.ctx.perf.top_processes, 4, on_done=done)

    def on_show(self):
        super().on_show()
        st = getattr(self.ctx.perf, "state", None)
        if st:
            self.set_data(st)
        self._top()
        self.ttimer.start()

    def on_hide(self):
        super().on_hide()
        self.ttimer.stop()
