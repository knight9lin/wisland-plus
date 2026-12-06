# -*- coding: utf-8 -*-
"""wisland 入口：创建服务、页面、灵动岛，把信号连成"活动"提示。"""
from __future__ import annotations

import os
import sys
import time
import traceback
import winreg
from types import SimpleNamespace

from PySide6 import QtCore, QtGui, QtWidgets

from .core import bg
from .core.config import CONFIG_PATH, DATA_DIR, ROOT, cfg, expand

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


class Actions(QtCore.QObject):
    """跨页面的动作（热键 / 快捷按钮共用）。"""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._trans_req = -1
        self._trans_show_page = False

    def translate_clipboard(self, show_page: bool = False):
        text = QtGui.QGuiApplication.clipboard().text().strip()
        if not text:
            self.ctx.island.activity({"glyph": _G().TRANSLATE, "title": "剪贴板里没有文字"}, 2.0)
            return
        self.translate_text(text, show_page)

    def translate_text(self, text: str, show_page: bool = False):
        from .ui.theme import G
        text = text.strip()[:4000]
        if not text:
            return
        rid = self.ctx.translate.translate(text)
        self._trans_req = rid
        self._trans_show_page = show_page
        self.ctx.pages["trans"].start(text, rid)
        isl = self.ctx.island
        if show_page:
            isl.expand("trans")
        elif not isl.expanded:
            isl.activity({"glyph": G.TRANSLATE, "title": "翻译中…", "sub": text[:30]}, 20)

    def on_translated(self, rid: int, out: str):
        from .ui.theme import G
        isl = self.ctx.island
        if rid != self._trans_req or isl.expanded:
            return
        first = " ".join(out.split())
        isl.activity({"glyph": G.TRANSLATE, "title": first[:60], "sub": ""}, min(12.0, 3.5 + len(first) * 0.12))

    def on_trans_failed(self, rid: int, err: str):
        from .ui.theme import G
        if rid == self._trans_req and not self.ctx.island.expanded:
            self.ctx.island.activity({"glyph": G.TRANSLATE, "title": "翻译失败", "sub": err}, 4)


def _G():
    from .ui.theme import G
    return G


def _registered_autostart() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, "wisland")[0]
    except OSError:
        return ""


FAST_TASK_NAME = "Wisland_FastStartup"


def _is_gui_exe(path) -> bool:
    try:
        import struct
        with open(path, "rb") as f:
            data = f.read(1024)
        if len(data) < 0x40 or data[:2] != b"MZ":
            return False
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        if pe + 0x5E > len(data) or data[pe:pe + 4] != b"PE\x00\x00":
            return False
        return struct.unpack_from("<H", data, pe + 0x5C)[0] == 2
    except OSError:
        return False


def _direct_pyw() -> tuple[str, str]:
    pyw = ROOT / "runtime" / "pythonw.exe"
    if pyw.is_file() and _is_gui_exe(pyw):
        return str(pyw), f'"{ROOT / "run.pyw"}"'
    venv_pyw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if venv_pyw.is_file() and _is_gui_exe(venv_pyw):
        return str(venv_pyw), f'"{ROOT / "run.pyw"}"'
    wscript = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "wscript.exe")
    return wscript, f'"{ROOT / "wisland.vbs"}"'


def _autostart_cmd() -> str:
    exe, args = _direct_pyw()
    return f'"{exe}" {args}'


def _sync_fast_task(on: bool):
    """同步零延迟登录计划任务，绕过 Windows 11 Explorer 对 HKCU\\Run 长达数十秒的队列节流。"""
    import subprocess
    exe, args = _direct_pyw()
    exe_ps = exe.replace("'", "''")
    args_ps = args.replace("'", "''")
    cwd_ps = str(ROOT).replace("'", "''")
    if on:
        ps = (
            "$svc = New-Object -ComObject 'Schedule.Service'; $svc.Connect(); "
            "$u = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name; "
            "$td = $svc.NewTask(0); "
            "$td.Settings.DisallowStartIfOnBatteries = $false; "
            "$td.Settings.StopIfGoingOnBatteries = $false; "
            "$td.Settings.ExecutionTimeLimit = 'PT0S'; "
            "$td.Settings.Priority = 4; "
            "$td.Settings.StartWhenAvailable = $true; "
            "$tr = $td.Triggers.Create(9); $tr.UserId = $u; $tr.Delay = 'PT0S'; "
            f"$ac = $td.Actions.Create(0); $ac.Path = '{exe_ps}'; $ac.Arguments = '{args_ps}'; $ac.WorkingDirectory = '{cwd_ps}'; "
            f"$null = $svc.GetFolder('\\').RegisterTaskDefinition('{FAST_TASK_NAME}', $td, 6, $u, $null, 3)"
        )
    else:
        ps = (
            "$svc = New-Object -ComObject 'Schedule.Service'; $svc.Connect(); "
            f"try {{ $svc.GetFolder('\\').DeleteTask('{FAST_TASK_NAME}', 0) }} catch {{}}"
        )
    try:
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
            creationflags=0x08000000,
        )
    except OSError:
        pass


def autostart_enabled() -> bool:
    cur = _registered_autostart().casefold()
    return bool(cur) and (str(ROOT / "run.pyw").casefold() in cur or str(ROOT / "wisland.vbs").casefold() in cur)


def fix_autostart():
    """若已开启开机自启，自动升级为直连 GUI pythonw.exe + 零延迟计划任务。"""
    cur = _registered_autostart()
    if not cur:
        return
    want = _autostart_cmd()
    if cur.casefold() != want.casefold():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, "wisland", 0, winreg.REG_SZ, want)
        except OSError:
            pass
    bg.run_bg(lambda: _sync_fast_task(True))


def set_autostart(on: bool):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, "wisland", 0, winreg.REG_SZ, _autostart_cmd())
        elif _registered_autostart():
            try:
                winreg.DeleteValue(k, "wisland")
            except OSError:
                pass
    _sync_fast_task(bool(on))


def _disable_power_throttling():
    """关闭 Windows 11 对后台无焦点窗口的定时器降频（EcoQoS / Timer Throttling），
    避免灵动岛不聚焦时逐字歌词和动画掉帧卡顿。"""
    import ctypes
    try:
        class _POWER_THROTTLING(ctypes.Structure):
            _fields_ = [("Version", ctypes.c_uint32),
                        ("ControlMask", ctypes.c_uint32),
                        ("StateMask", ctypes.c_uint32)]
        k32 = ctypes.windll.kernel32
        # ProcessPowerThrottling = 4; EXECUTION_SPEED = 0x1, IGNORE_TIMER_RESOLUTION = 0x4
        info = _POWER_THROTTLING(1, 0x1 | 0x4, 0)
        k32.SetProcessInformation(k32.GetCurrentProcess(), 4, ctypes.byref(info), ctypes.sizeof(info))
    except Exception:  # noqa: BLE001
        pass
    try:
        ctypes.windll.winmm.timeBeginPeriod(1)
    except Exception:  # noqa: BLE001
        pass


def main():
    _disable_power_throttling()
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)
    app = QtWidgets.QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("wisland")
    bg.init()

    lock = QtCore.QLockFile(str(DATA_DIR / "wisland.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        print("wisland 已在运行")
        return 0
    fix_autostart()

    from .services.audio import AudioService, BrightnessService
    from .services.clash import ClashService
    from .services.clipboard import ClipboardService
    from .services.mailcheck import MailCheckService
    from .services.media import MediaService
    from .services.notify import NotifyService
    from .services.system import RadioService, WindowService
    from .services.lyrics import LyricsService
    from .services.focus import FocusTimerService, TodoService
    from .services.osd import SystemOsdService
    from .services.plugins import PLUGINS_DIR, LocalPluginService
    from .services.reminders import DeviceBatteryService, HealthReminderService
    from .services.screentime import ScreenTimeService
    from .services.sound import play_chime
    from .services.translate import TranslateService
    from .services.usage import AgentWatchService
    from .services.weather import WeatherService, weather_glyph
    from .ui.corner_toast import CornerToastManager
    from .ui.island import Island
    from .ui.pages.focus import FocusPage
    from .ui.pages.home import HomePage, MessagesPage
    from .ui.pages.info import WeatherPage
    from .ui.pages.system import ControlsPage, styled_menu
    from .ui.pages.tools import ClipboardPage, TranslatePage
    from .ui.pages.usage import UsagePage
    from .ui.taskbar_lyrics import TaskbarLyricsBar
    from .ui.theme import KIND_COLORS, THEME_NAMES, G, extract_album_accent, theme
    from .ui.widgets import glyph_pixmap

    theme.set_mode(cfg.get("island.theme", "auto"))
    ctx = SimpleNamespace()
    ctx.media = MediaService()
    ctx.audio = AudioService()
    ctx.brightness = BrightnessService()
    ctx.radio = RadioService()
    ctx.windows = WindowService()
    ctx.notify = NotifyService()
    ctx.stocks = None
    ctx.weather = WeatherService()
    ctx.clash = ClashService()
    ctx.translate = TranslateService()
    ctx.lyrics = LyricsService()
    ctx.clipboard = ClipboardService()
    ctx.mailcheck = MailCheckService()
    ctx.focus = FocusTimerService()
    ctx.todos = TodoService()
    ctx.bt_battery = DeviceBatteryService()
    ctx.health = HealthReminderService(dnd_fn=lambda: bool(getattr(ctx, "is_fullscreen", lambda: False)()))
    ctx.toast = CornerToastManager(dnd_fn=lambda: bool(getattr(ctx, "is_fullscreen", lambda: False)()))
    ctx.osd = SystemOsdService()
    ctx.screentime = ScreenTimeService()
    ctx.plugins = LocalPluginService()
    ctx.agent_watch = AgentWatchService(
        lambda name, summary: ctx.toast.show_toast(
            f"{name} 已启动",
            summary[:140],
            accent="#6366f1",
            badge="AI 额度",
            actions=[("查看用量", lambda: island.expand("usage"))],
            duration_s=7.0,
        )
    )
    from .live.service import LiveService
    ctx.live = LiveService()
    from .learn.service import LearnService
    ctx.learn = LearnService()
    ctx.actions = Actions(ctx)
    ctx.notify.opener = lambda path: ctx.windows.open_or_focus(path)
    ctx.windows.notice.connect(lambda t: ctx.island and ctx.island.activity({"glyph": _G().MESSAGE, "title": t}, 5.0))
    ctx.island = None

    pages = [HomePage(ctx), FocusPage(ctx), MessagesPage(ctx), WeatherPage(ctx), ControlsPage(ctx),
             ClipboardPage(ctx), TranslatePage(ctx), UsagePage(ctx)]
    ctx.pages = {p.key: p for p in pages}
    P = ctx.pages

    def peak():
        try:
            return ctx.audio.peak()
        except Exception:  # noqa: BLE001
            return 0.0

    island = Island(pages, peak_fn=peak)
    ctx.island = island
    compact = island.compact
    ctx.taskbar_lyrics = TaskbarLyricsBar(compact, dnd_fn=lambda: bool(getattr(ctx, "is_fullscreen", lambda: False)()))

    # ---------------- 媒体 ----------------
    media_st = {"key": None, "lyr": None, "prev_view": None, "playing": False}
    back_timer = QtCore.QTimer(app, singleShot=True, interval=8000)

    def update_lyrics(m):
        k = ctx.lyrics.key(m) if m.get("title") else None
        if k != media_st["lyr"]:
            media_st["lyr"] = k
            compact.set_lyrics(None)
        if k:
            lyr = ctx.lyrics.get(m)
            if lyr is not None:
                if compact.lyrics is not lyr:
                    compact.set_lyrics(lyr)
                # 网易云 SMTC 不提供歌曲总时长时，用歌词接口拿到的真实时长补全进度条
                if (m.get("duration") or 0) <= 0 and getattr(lyr, "duration", 0) > 0:
                    m2 = dict(m, duration=lyr.duration)
                    compact.set_media(m2)
                    P["home"].media.set_media(m2)

    def on_lyrics_ready(k):
        if k == media_st["lyr"]:
            update_lyrics(compact.media)
            island._kick()
    ctx.lyrics.ready.connect(on_lyrics_ready)

    def back_to_view():
        # 暂停一段时间后回到原来的收起视图（时间天气 / 小形象）
        if not compact.playing() and media_st["prev_view"] and compact.view == "music":
            compact.set_view(media_st["prev_view"])
            island._kick()
        media_st["prev_view"] = None
    back_timer.timeout.connect(back_to_view)

    def on_media(m):
        compact.set_media(m)
        P["home"].media.set_media(m)
        update_lyrics(m)
        playing = bool(m.get("playing") and m.get("title"))
        key = (m.get("app_id"), m.get("title"), m.get("artist"))
        if cfg.get("media.auto_show", True):
            if playing and (not media_st["playing"] or key != media_st["key"]):
                back_timer.stop()
                if compact.view in ("clock", "pet"):
                    media_st["prev_view"] = compact.view
                    compact.set_view("music")
            elif not playing and media_st["playing"] and media_st["prev_view"]:
                back_timer.start()
        media_st["playing"], media_st["key"] = playing, key
        island._kick()
    ctx.media.changed.connect(on_media)

    def on_cover(img):
        compact.set_cover(img)
        P["home"].media.set_cover(img)
        if cfg.get("island.album_accent", True):
            theme.set_dynamic_accent(extract_album_accent(img, dark=theme.dark) if img is not None else None)
        island._kick()
    ctx.media.cover_changed.connect(on_cover)

    # ---------------- 音量（外部改动也弹出提示，像手机一样） ----------------
    vol_state = {"init": True, "last": None}

    def on_volume(v, muted):
        P["ctl"].set_volume(v, muted)
        P["home"].set_muted(muted)
        key = (round(v, 3), muted)
        if vol_state["init"]:
            vol_state["init"] = False
        elif key != vol_state["last"] and not island.expanded:
            act = {"type": "volume", "glyph": G.MUTE if muted else G.VOLUME, "value": v, "muted": muted}
            if compact.activity and compact.activity.get("type") == "volume":
                compact.update_activity(**act, until=time.monotonic() + 1.8)
            else:
                island.activity(act, 1.8)
            island._kick()
        vol_state["last"] = key
    ctx.audio.volume_changed.connect(on_volume)
    ctx.audio.output_changed.connect(P["ctl"].set_output)
    compact.set_view(cfg.get("island.compact_view", "clock"))

    def on_wheel(d):
        import ctypes
        if ctypes.windll.user32.GetAsyncKeyState(0x12) & 0x8000:  # Alt + 滚轮：直接调节系统音量
            try:
                cur_v = float(ctx.audio.volume())
                ctx.audio.set_volume(max(0.0, min(1.0, cur_v + (0.05 if d > 0 else -0.05))))
                return
            except Exception:  # noqa: BLE001
                pass
        v = compact.cycle_view(d)
        cfg.set("island.compact_view", v)
        island._kick()
    island.wheel_compact.connect(on_wheel)
    ctx.brightness.changed.connect(P["ctl"].set_brightness)
    ctx.radio.changed.connect(P["ctl"].set_radio)

    # ---------------- Clash ----------------
    clash_state = {"mode": None}

    def on_clash(d):
        P["ctl"].set_clash(d)
        m = d.get("mode")
        if d.get("ok") and clash_state["mode"] and m != clash_state["mode"] and not island.expanded:
            names = {"rule": "规则模式", "global": "全局模式", "direct": "直连模式"}
            island.activity({"glyph": G.GLOBE, "title": "Clash", "sub": names.get(m, m)}, 2.2)
        if d.get("ok"):
            clash_state["mode"] = m
    ctx.clash.updated.connect(on_clash)


    # ---------------- 消息提醒 + 左下角浮窗（验证码 / 飞书钉钉 / 蓝牙 / 健康 / 专注待办） ----------------
    def _on_code(code: str, src: str):
        def _copy():
            QtGui.QGuiApplication.clipboard().setText(code)
            island.activity({"glyph": G.CHECK, "title": f"已复制验证码 {code}"}, 2.2)
        ctx.toast.show_toast(
            f"验证码：{code}",
            f"来自 {src}",
            accent="#10b981",
            badge="验证码",
            actions=[("一键复制", _copy)],
            duration_s=10.0,
        )
        if not island.expanded:
            island.activity({"glyph": G.CHECK, "color": "#10b981", "title": f"验证码 {code}", "sub": src}, 4.5)

    ctx.notify.code_detected.connect(_on_code)
    ctx.mailcheck.code_detected.connect(_on_code)

    ctx.bt_battery.device_connected.connect(
        lambda name, pct: ctx.toast.show_toast(f"{name} 已连接", f"当前电量 {pct}%", accent="#3b82f6", badge="蓝牙", duration_s=4.5)
    )
    ctx.bt_battery.low_battery.connect(
        lambda name, pct: ctx.toast.show_toast(f"{name} 电量不足", f"剩余电量 {pct}%，请及时充电", accent="#ef4444", badge="低电量", duration_s=8.0)
    )

    def _chime(kind: str = "soft"):
        play_chime(kind, dnd=bool(getattr(ctx, "is_fullscreen", lambda: False)()))

    ctx.osd.key_toggled.connect(
        lambda name, on: (
            ctx.toast.show_toast(f"{name} {'已开启' if on else '已关闭'}", accent="#3b82f6" if on else "#64748b", badge="按键", duration_s=2.2, sticky=False)
            if cfg.get("reminders.corner_toast", True)
            else island.activity({"glyph": G.BOLT, "title": name, "sub": "已开启" if on else "已关闭"}, 2.0)
        )
    )
    ctx.osd.device_event.connect(
        lambda arrived, label: ctx.toast.show_toast(
            f"{label} {'已接入' if arrived else '已拔出'}",
            accent="#10b981" if arrived else "#94a3b8",
            badge="设备",
            duration_s=3.5,
            sticky=False,
        )
    )
    ctx.plugins.plugin_updated.connect(
        lambda it: (
            ctx.toast.show_toast(it["title"] or it["name"], it["body"], accent=it["accent"], badge=it["name"], duration_s=6.0)
            if it.get("toast", True)
            else island.activity({"glyph": G.BOLT, "color": it["accent"], "title": it["title"] or it["name"], "sub": it["body"][:40]}, 4.0)
        )
    )

    def _on_water_due(today_ml: int, goal_ml: int, cup_ml: int):
        _chime("soft")
        def _drink():
            ml, goal = ctx.health.drink_cup(cup_ml)
            if "focus" in P:
                P["focus"]._refresh_water_label()
            ctx.toast.show_toast("已记录喝水", f"今日进度 {ml} / {goal} ml", accent="#38bdf8", badge="健康", duration_s=3.0)
        ctx.toast.show_toast(
            "该喝水啦",
            f"今日已喝 {today_ml} / {goal_ml} ml（+{cup_ml} ml）",
            accent="#38bdf8",
            badge="喝水",
            actions=[("已喝水", _drink), ("稍后 10m", lambda: ctx.health.snooze_water(10))],
            duration_s=12.0,
        )

    ctx.health.water_due.connect(_on_water_due)
    ctx.health.sit_due.connect(
        lambda mins: (_chime("soft"), ctx.toast.show_toast(
            "起来活动一下吧",
            f"已经连续坐了 {mins} 分钟，伸个懒腰吧",
            accent="#f59e0b",
            badge="久坐",
            actions=[("知道了", lambda: None), ("稍后 10m", lambda: ctx.health.snooze_sit(10))],
            duration_s=10.0,
        ))
    )

    def _on_focus_changed(st: dict):
        compact.set_focus(st["text"] if st["running"] else "", st["label"])
        island.update()

    ctx.focus.changed.connect(_on_focus_changed)
    ctx.focus.finished.connect(
        lambda title, detail: (_chime("done"), ctx.toast.show_toast(
            title,
            detail,
            accent="#f97316",
            badge="专注",
            actions=[("下一阶段", ctx.focus.next_phase)] if ctx.focus.mode == "pomodoro" else None,
            duration_s=10.0,
        ))
    )
    ctx.todos.due.connect(
        lambda it: (_chime("alert"), ctx.toast.show_toast(
            "待办到点提醒",
            it.get("text", ""),
            accent="#8b5cf6",
            badge="待办",
            actions=[
                ("完成", lambda tid=it["id"]: ctx.todos.mark_done(tid)),
                ("推迟 10m", lambda tid=it["id"]: ctx.todos.snooze(tid, 10)),
            ],
            duration_s=12.0,
        ))
    )

    def _clear_notification_ui(kind: str):
        """同步消除顶部灵动岛横幅、未读红点/计数，以及左下角同类卡片。"""
        if kind:
            ctx.notify.clear(kind)
            ctx.toast.dismiss_tag(f"msg:{kind}")
        if compact.activity and compact.activity.get("msg_kind") == kind:
            compact.activity = None
            island.unsetCursor()
            island._kick()

    def _jump_to_notification(n: dict):
        """点击顶部灵动岛通知、左下角卡片或消息列表时，同步消红点并直接切到对应软件窗口。"""
        kind = str(n.get("kind") or "")
        _clear_notification_ui(kind)
        hwnd = int(n.get("hwnd") or 0)
        if hwnd and ctx.windows.activate(hwnd):
            return
        exe = str(n.get("exe") or "").strip()
        if exe and ctx.windows.restore_running(exe):
            return
        if kind in ("qq", "wechat", "feishu", "dingtalk", "mail", "gmail"):
            ctx.notify.open("mail" if kind == "gmail" else kind)
            return
        # 通用软件：先按应用名 / PrimaryId 匹配当前打开的窗口并激活
        hints = [s.lower() for s in (n.get("name"), n.get("primary")) if s]
        try:
            for w in ctx.windows.list_windows():
                wexe = (w.get("exe") or "").lower()
                wtitle = (w.get("title") or "").lower()
                wstem = wexe[:-4] if wexe.endswith(".exe") else wexe
                for h in hints:
                    if (wstem and (wstem in h or h in wstem)) or (len(h) >= 2 and h in wtitle):
                        if ctx.windows.activate(w["hwnd"]):
                            return
        except Exception:  # noqa: BLE001
            pass
        # 兜底 1：若目标软件缩在托盘里没有可见窗口，尝试匹配启动器配置并用 open_or_focus 唤起
        for item in cfg.get("launcher") or []:
            lp = expand(item.get("path", ""))
            lname = str(item.get("name") or "").lower()
            lexe = os.path.basename(lp).lower()
            lstem = lexe[:-4] if lexe.endswith(".exe") else lexe
            for h in hints:
                if (lname and (lname in h or h in lname)) or (lstem and (lstem in h or h in lstem)):
                    if lp:
                        ctx.windows.open_or_focus(lp, item.get("exe"))
                        return
        # 兜底 2：通用 Windows AUMID（PrimaryId）唤醒——无需逐个软件适配，直接交由系统 Shell 切到对应应用
        primary = str(n.get("primary") or "").strip()
        if primary:
            try:
                if "\\" in primary and os.path.exists(primary):
                    ctx.windows.open_or_focus(primary)
                    return
                import subprocess
                subprocess.Popen(
                    ["explorer.exe", f"shell:AppsFolder\\{primary}"],
                    creationflags=0x08000000,
                )
            except Exception:  # noqa: BLE001
                pass

    ctx.jump_to_notification = _jump_to_notification

    def on_notified(n):
        kind = n.get("kind", "other")
        glyph = {"mail": G.MAIL, "gmail": G.MAIL, "qq": G.CHAT, "wechat": G.MESSAGE}.get(kind, G.BELL)
        if kind in ("mail", "gmail"):
            sub = "新邮件"
        elif n.get("body"):
            sub = f"{n.get('sender') or ''}：{n['body']}" if n.get("sender") else n["body"]
        else:
            sub = n.get("sender") or "新消息"
        compact.pet.react("surprise")
        P["home"].pet.face.react("surprise")
        col = KIND_COLORS.get(kind, KIND_COLORS["other"])
        accent_hex = col.name() if isinstance(col, QtGui.QColor) else str(col)
        island.activity({
            "glyph": glyph,
            "color": col,
            "title": n.get("name", kind),
            "sub": sub[:48],
            "msg_kind": kind,
            "on_click": lambda item=dict(n): _jump_to_notification(item),
        }, 15.0)
        # 所有软件消息同时在左下角弹出常驻轻卡片（点击卡片或关闭 × 都会同步清除灵动岛未读提示）
        ctx.toast.show_toast(
            f"{n.get('name', kind)}",
            sub[:100],
            accent=accent_hex,
            badge="消息",
            actions=[("打开软件", lambda item=dict(n): _jump_to_notification(item))],
            duration_s=8.0,
            tag=f"msg:{kind}",
            on_dismiss=lambda k=kind: _clear_notification_ui(k),
        )
        if P["msg"].active:
            P["msg"].refresh()

    def on_counts(c):
        compact.badges = dict(c)
        island.nav.set_badge("msg", sum(c.values()))
        if P["msg"].active:
            P["msg"].refresh()
        island._kick()
    ctx.notify.notified.connect(on_notified)
    ctx.notify.counts_changed.connect(on_counts)
    island.flash.connect(ctx.notify.on_flash)
    def _on_new_mail(user, n):
        is_gmail = "gmail" in str(user or "").lower()
        ctx.notify._emit({
            "kind": "gmail" if is_gmail else "mail",
            "name": "Gmail" if is_gmail else "邮件",
            "source": "imap",
            "time": time.time(),
        })
    ctx.mailcheck.new_mail.connect(_on_new_mail)

    # ---------------- 股票（已移除） ----------------

    # ---------------- 天气（含未来降雨/降雪预警） ----------------
    rain_st = {"last": 0.0}

    def on_weather(d):
        P["weather"].set_data(d)
        if d.get("ok") or d.get("temp") is not None:
            g, fam = weather_glyph(d.get("icon"))
            compact.weather = (g, f"{round(d.get('temp', 0))}°", fam)
        if d.get("ok") and cfg.get("reminders.rain_alert", True):
            now = time.time()
            if now - rain_st["last"] > 3 * 3600:
                nxt = (d.get("hourly") or [])[:1]
                for h in nxt:
                    ic = str(h.get("icon") or "")
                    pop = float(h.get("pop") or 0.0)
                    if ic.startswith(("09", "10", "11", "13")) or pop >= 0.55:
                        rain_st["last"] = now
                        kind_txt = "降雪" if ic.startswith("13") else "降雨"
                        ctx.toast.show_toast(
                            f"未来 3 小时有{kind_txt}（{round(pop * 100)}%）",
                            f"{d.get('city') or ''} 出门记得带伞",
                            accent="#0ea5e9",
                            badge="天气预警",
                            duration_s=8.0,
                        )
        island._kick()
    ctx.weather.updated.connect(on_weather)

    # ---------------- 翻译 ----------------
    ctx.translate.finished.connect(ctx.actions.on_translated)
    ctx.translate.failed.connect(ctx.actions.on_trans_failed)

    # ---------------- 实时字幕：收起态显示最新一句 ----------------
    # 收起态两行显示：上面日语、下面中文；有人说话时优先显示，安静几秒后回到原视图（不打断音乐）
    sub_st = {"sid": None}

    def on_partial(jp):
        if jp:
            compact.set_sub(jp=jp)
            island._kick()

    def on_segment(sid, jp):
        if sid != sub_st["sid"]:
            sub_st["sid"] = sid
        compact.set_sub(jp=jp)
        island._kick()

    def on_zh(sid, zh):
        if zh:
            compact.set_sub(zh=zh)
            island._kick()

    def on_running(on):
        compact.set_sub_running(on)
        island._kick()
    ctx.live.partial.connect(on_partial)
    ctx.live.segment.connect(on_segment)
    ctx.live.live_zh.connect(on_zh)
    ctx.live.final_zh.connect(on_zh)
    ctx.live.running_changed.connect(on_running)
    island.play_pause_requested.connect(lambda: ctx.media.play_pause())
    ctx.learn.notice.connect(lambda t: island.activity({"glyph": _G().CHECK, "title": t}, 2.6))
    ctx.live.error.connect(lambda m: island.activity({"glyph": G.LIVE, "title": "实时字幕", "sub": m}, 4))

    # ---------------- 热键 ----------------
    def on_hotkey(name):
        if name == "toggle":
            island.toggle()
        elif name == "translate":
            ctx.actions.translate_clipboard()
        elif name == "clipboard":
            island.toggle("clip")
    island.hotkey.connect(on_hotkey)

    # ---------------- 菜单 / 托盘 ----------------
    def apply_pages():
        island.refresh_pages()
        if ctx.stocks is not None:
            if "stock" in island.nav.keys():
                ctx.stocks.start()
            else:
                ctx.stocks.stop()

    def set_page_enabled(key, enabled):
        hidden = list(cfg.get("island.hidden_pages") or [])
        if enabled:
            hidden = [k for k in hidden if k != key]
        elif key not in hidden:
            hidden.append(key)
        cfg.set("island.hidden_pages", hidden)
        if key == "stock":
            apply_pages()
        else:
            island.refresh_pages()

    def reload_cfg():
        cfg.load()
        apply_pages()
        theme.set_mode(cfg.get("island.theme", "auto"))
        island.register_hotkeys()
        P["home"].build_launcher()
        ctx.weather.refresh()
        island.activity({"glyph": G.CHECK, "title": "配置已重新加载"}, 1.8)

    def build_menu(menu: QtWidgets.QMenu):
        pm = menu.addMenu("显示页面")
        for page in pages:
            if page.key != "home":
                action = pm.addAction(page.title)
                action.setCheckable(True)
                action.setChecked(page.key in island.nav.keys())
                action.triggered.connect(lambda checked, k=page.key: set_page_enabled(k, checked))
        menu.addAction("编辑配置 config.json").triggered.connect(lambda: os.startfile(str(CONFIG_PATH)))  # noqa: S606
        menu.addAction("重新加载配置").triggered.connect(reload_cfg)
        tm = menu.addMenu("主题")
        for mode, label in THEME_NAMES:
            a = tm.addAction(("✓  " if cfg.get("island.theme") == mode else "    ") + label)
            a.triggered.connect(lambda _=False, m=mode: (cfg.set("island.theme", m), theme.set_mode(m)))
        em = menu.addMenu("展开方式")
        for mode, label in (("hover", "悬停展开"), ("always", "常驻展开"), ("never", "长关")):
            a = em.addAction(("✓  " if island.expand_mode() == mode else "    ") + label)
            a.triggered.connect(lambda _=False, m=mode: island.set_expand_mode(m))
        a = menu.addAction("收起时显示极简细边")
        a.setCheckable(True)
        a.setChecked(island.edge_strip)
        a.triggered.connect(island.set_edge_strip)
        a = menu.addAction(("✓  " if island.position_locked() else "    ") + "锁定位置（按住 Alt 拖动）")
        a.triggered.connect(lambda: island.set_position_locked(not island.position_locked()))
        a = menu.addAction(("✓  " if island.eco_mode() else "    ") + "轻量节能模式")
        a.triggered.connect(lambda: island.set_eco_mode(not island.eco_mode()))
        a = menu.addAction(("✓  " if island.simple_glass() else "    ") + "纯磨砂背景（免截屏）")
        a.triggered.connect(lambda: island.set_simple_glass(not island.simple_glass()))
        a = menu.addAction(("✓  " if island.float_rounded() else "    ") + "展开时全圆角悬浮")
        a.triggered.connect(lambda: island.set_float_rounded(not island.float_rounded()))
        a = menu.addAction(("✓  " if bool(cfg.get("island.album_accent", True)) else "    ") + "专辑封面动态取色")
        a.triggered.connect(lambda: (
            cfg.set("island.album_accent", not bool(cfg.get("island.album_accent", True))),
            theme.set_dynamic_accent(None) if not cfg.get("island.album_accent", True) else None,
        ))
        a = menu.addAction(("✓  " if ctx.taskbar_lyrics.enabled() else "    ") + "任务栏歌词模式")
        a.triggered.connect(lambda: ctx.taskbar_lyrics.set_enabled(not ctx.taskbar_lyrics.enabled()))
        a = menu.addAction(("✓  " if island.hide_fullscreen() else "    ") + "全屏时自动隐藏")
        a.triggered.connect(lambda: island.set_hide_fullscreen(not island.hide_fullscreen()))
        rm = menu.addMenu("提醒与左下角浮窗")
        for rkey, rlabel, rdef in (
            ("notify.all_apps", "所有软件通知上岛（点击跳转）", True),
            ("reminders.corner_toast", "左下角提醒浮窗", True),
            ("reminders.toast_sticky", "左下角提醒常驻（点击后消失）", True),
            ("reminders.sound_enabled", "轻柔提示音效", True),
            ("reminders.code_enabled", "验证码自动识别", True),
            ("reminders.osd_enabled", "CapsLock / NumLock 提示", True),
            ("reminders.usb_enabled", "USB / 外设插拔提醒", True),
            ("reminders.bluetooth_enabled", "蓝牙设备电量提醒", True),
            ("reminders.rain_alert", "降雨/降雪提前提醒", True),
            ("reminders.agent_quota_toast", "AI Agent 启动自动播报额度", True),
            ("reminders.water_enabled", "喝水提醒", False),
            ("reminders.sit_enabled", "久坐提醒", False),
        ):
            cur_on = bool(cfg.get(rkey, rdef))
            ra = rm.addAction(("✓  " if cur_on else "    ") + rlabel)
            ra.triggered.connect(lambda _=False, k=rkey, d=rdef: cfg.set(k, not bool(cfg.get(k, d))))
        rm.addSeparator()
        rm.addAction("打开本地插件目录").triggered.connect(lambda: os.startfile(str(PLUGINS_DIR)))  # noqa: S606
        rm.addAction("测试左下角提醒").triggered.connect(
            lambda: (_chime("soft"), ctx.toast.show_toast(
                "Wisland 左下角提醒",
                "验证码、飞书/钉钉、蓝牙/USB、降雨、AI 额度、喝水与待办都会在这里轻柔弹出",
                accent="#4f8cff",
                badge="预览",
                actions=[("收到", lambda: None)],
                duration_s=5.0,
                ignore_dnd=True,
                force=True,
            ))
        )
        a = menu.addAction(("✓  " if island.passthrough() else "    ") + "可穿透")
        a.triggered.connect(lambda: island.set_passthrough(not island.passthrough()))
        a = menu.addAction(("✓  " if island.capture_visible() else "    ") + "参与截图")
        a.triggered.connect(lambda: island.set_capture_visible(not island.capture_visible()))
        a = menu.addAction(("✓  " if autostart_enabled() else "    ") + "开机自启")
        a.triggered.connect(lambda: set_autostart(not autostart_enabled()))
        menu.addAction("打开数据目录").triggered.connect(lambda: os.startfile(str(DATA_DIR)))  # noqa: S606
        menu.addSeparator()
        menu.addAction("退出 wisland").triggered.connect(app.quit)

    def show_menu(pos):
        m = styled_menu(island)
        build_menu(m)
        island.locks.add("menu")
        m.aboutToHide.connect(lambda: island.locks.discard("menu"))
        m.popup(pos)
    island.menu_requested.connect(show_menu)
    # 导航：「主页」标签放在播放器封面正上方
    def nav_anchor():
        m = P["home"].media
        if m.width() < 10:
            return None
        g = m.mapToGlobal(QtCore.QPoint(m.width() // 2, 0))
        return island.nav.mapFromGlobal(g).x()
    island.nav.anchor_fn = nav_anchor

    # 主页的「保持展开」「可穿透」按钮
    home = P["home"]
    MODE_UI = {"hover": (G.EYE, "悬停展开"), "always": (G.PIN, "常驻展开"), "never": (G.EYE_OFF, "长关")}
    NEXT = {"hover": "always", "always": "never", "never": "hover"}
    # 按钮只在 常驻展开 ↔ 悬停展开 之间切换；长关用双击灵动岛切换
    home.a_pin.clicked.connect(lambda: island.set_expand_mode("hover" if island.expand_mode() == "always" else "always"))
    home.a_pt.clicked.connect(lambda: island.set_passthrough(not island.passthrough()))

    def on_mode(mode):
        # 按钮只表示 常驻展开 / 悬停展开；长关不在按钮上显示
        if mode == "never":
            mode = "hover"
        g, label = MODE_UI.get(mode, MODE_UI["hover"])
        home.a_pin.set_on(mode == "always", g, label)

    def on_pt(on):
        home.a_pt.set_on(on, None, "可穿透")
        if on:
            compact.set_view("pet")            # 穿透时直接显示小形象
            island._kick()
    island.mode_changed.connect(on_mode)
    island.passthrough_changed.connect(on_pt)
    on_mode(island.expand_mode())
    home.a_pt.set_on(island.passthrough(), None, "可穿透")
    if island.passthrough():
        compact.set_view("pet")
    island.nav.add_right_button(G.GEAR, "设置", lambda: show_menu(QtGui.QCursor.pos()))

    tray = QtWidgets.QSystemTrayIcon(QtGui.QIcon(glyph_pixmap(G.APPS, 32, QtGui.QColor("#4f8cff"))), app)
    tray.setToolTip("wisland 灵动岛")
    tmenu = QtWidgets.QMenu()
    def foreground_island():
        island._manual_wake = True
        island.set_fullscreen_hidden(False)
        island.showNormal()
        island.expand()
        island.raise_()
        island.request_focus()

    def build_apps_menu(menu):
        import psutil
        menu.clear()
        windows = ctx.windows.list_windows()
        for window in windows:
            action = menu.addAction(window["title"].replace("&", "&&"))
            action.triggered.connect(lambda _, h=window["hwnd"]: ctx.windows.activate(h))
        visible = {w["exe"].lower() for w in windows}
        running = {(p.info["name"] or "").lower() for p in psutil.process_iter(["name"])}
        for exe in cfg.get("apps.restore_hotkey") or {}:
            if exe.lower() in running - visible:
                action = menu.addAction(exe)
                action.triggered.connect(lambda _, e=exe: ctx.windows.restore_running(e))
        if not menu.actions():
            menu.addAction("没有可唤醒的窗口").setEnabled(False)

    def build_tray_menu():
        tmenu.clear()
        tmenu.addAction("唤醒灵动岛").triggered.connect(foreground_island)
        tmenu.addAction("展开 / 收起").triggered.connect(lambda: island.toggle())
        apps_menu = tmenu.addMenu("唤醒应用窗口")
        apps_menu.aboutToShow.connect(lambda: build_apps_menu(apps_menu))
        build_menu(tmenu)

    tmenu.aboutToShow.connect(build_tray_menu)
    tray.setContextMenu(tmenu)
    tray.activated.connect(lambda r: island.toggle() if r == QtWidgets.QSystemTrayIcon.ActivationReason.Trigger else None)
    tray.show()

    # ---------------- 收起态：时间天气与小形象每隔几十秒自动轮换 ----------------
    def auto_cycle():
        if island.expanded or island.passthrough() or compact.view not in ("clock", "pet"):
            return
        compact.set_view("pet" if compact.view == "clock" else "clock")
        island._kick()
    cyc = int(cfg.get("island.auto_cycle_s", 30) or 0)
    if cyc > 0:
        QtCore.QTimer(app, interval=cyc * 1000, timeout=auto_cycle).start()

    # ---------------- 全屏时隐藏 + 空闲内存回收 ----------------
    def is_fullscreen() -> bool:
        try:
            return bool(ctx.windows.foreground_is_fullscreen(int(island.winId())))
        except Exception:  # noqa: BLE001
            return False

    ctx.is_fullscreen = is_fullscreen

    def _trim_working_set():
        if island.expanded or not island.eco_mode():
            return
        try:
            import ctypes
            import gc
            gc.collect()
            k32 = ctypes.windll.kernel32
            k32.SetProcessWorkingSetSize(k32.GetCurrentProcess(), ctypes.c_size_t(-1), ctypes.c_size_t(-1))
        except Exception:  # noqa: BLE001
            pass

    def check_fullscreen():
        if not cfg.get("island.hide_fullscreen", True):
            island.set_fullscreen_hidden(False)
            return
        if getattr(island, "_manual_wake", False) and island.expanded:
            return
        island._manual_wake = False
        try:
            hide = bool(ctx.windows.should_hide_island(int(island.winId())))
        except Exception:  # noqa: BLE001
            hide = False
        island.set_fullscreen_hidden(hide)
    fs_timer = QtCore.QTimer(app, interval=200, timeout=check_fullscreen)
    QtCore.QTimer.singleShot(25000, _trim_working_set)
    trim_timer = QtCore.QTimer(app, interval=300000, timeout=_trim_working_set)
    trim_timer.start()

    # ---------------- 启动（先把灵动岛画上桌面，再分两阶段异步拉起服务） ----------------
    island.show()
    check_fullscreen()
    app.processEvents()
    fs_timer.start()

    def _start_wave_1():
        for s in (ctx.windows, ctx.media, ctx.audio, ctx.notify, ctx.taskbar_lyrics):
            try:
                if hasattr(s, "start"):
                    s.start()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _start_wave_2():
        for s in (ctx.weather, ctx.brightness, ctx.radio, ctx.translate, ctx.clipboard,
                  ctx.mailcheck, ctx.todos, ctx.bt_battery, ctx.health, ctx.osd,
                  ctx.screentime, ctx.plugins, ctx.agent_watch):
            try:
                if hasattr(s, "start"):
                    s.start()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    QtCore.QTimer.singleShot(40, _start_wave_1)
    QtCore.QTimer.singleShot(900, _start_wave_2)

    def shutdown():
        ctx.live.stop(wait=True)
        ctx.toast.clear_all()
        for s in (ctx.media, ctx.audio, ctx.brightness, ctx.radio, ctx.notify, ctx.stocks,
                  ctx.weather, ctx.clash, ctx.translate, ctx.clipboard, ctx.mailcheck, ctx.learn,
                  ctx.focus, ctx.todos, ctx.bt_battery, ctx.health, ctx.osd, ctx.screentime,
                  ctx.plugins, ctx.agent_watch, ctx.taskbar_lyrics):
            try:
                if s is not None and hasattr(s, "stop"):
                    s.stop()
            except Exception:  # noqa: BLE001
                pass
        cfg.save()
        lock.unlock()
    app.aboutToQuit.connect(shutdown)
    return app.exec()
