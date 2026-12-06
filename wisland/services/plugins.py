# -*- coding: utf-8 -*-
"""本地数据插件积木：监听 data/plugins/*/state.json，目录为空时零开销。"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6 import QtCore

from ..core.config import DATA_DIR, cfg

PLUGINS_DIR = DATA_DIR / "plugins"


class LocalPluginService(QtCore.QObject):
    """读取用户本地脚本写入的 state.json（支持 title / body / value / toast / accent）。"""
    plugin_updated = QtCore.Signal(dict)  # {id, name, title, body, value, accent, toast}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mtimes: dict[str, float] = {}
        self._states: dict[str, dict] = {}
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(3000)
        self._timer.timeout.connect(self._scan)

    def start(self):
        PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
        readme = PLUGINS_DIR / "README.txt"
        if not readme.exists():
            try:
                readme.write_text(
                    "Wisland 本地数据插件目录\n"
                    "在此目录下新建任意子文件夹（如 my_plugin/），放入 state.json 即可推送数据到灵动岛与左下角浮窗。\n"
                    "state.json 示例：\n"
                    '{"name": "服务器", "title": "CPU 32%", "body": "内存 4.2/16 GB", "accent": "#10b981", "toast": true}\n',
                    encoding="utf-8",
                )
            except OSError:
                pass
        if cfg.get("reminders.plugins_enabled", True):
            self._timer.start()

    def stop(self):
        self._timer.stop()

    def states(self) -> list[dict]:
        return list(self._states.values())

    def _scan(self):
        if not cfg.get("reminders.plugins_enabled", True) or not PLUGINS_DIR.is_dir():
            return
        for sub in PLUGINS_DIR.iterdir():
            if not sub.is_dir():
                continue
            sf = sub / "state.json"
            if not sf.is_file():
                continue
            try:
                mt = sf.stat().st_mtime
                key = sub.name
                if self._mtimes.get(key) == mt:
                    continue
                first = key not in self._mtimes
                self._mtimes[key] = mt
                data = json.loads(sf.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    continue
                item = {
                    "id": key,
                    "name": str(data.get("name") or key)[:20],
                    "title": str(data.get("title") or "")[:60],
                    "body": str(data.get("body") or data.get("value") or "")[:120],
                    "accent": str(data.get("accent") or "#4f8cff"),
                    "toast": bool(data.get("toast", True)),
                }
                self._states[key] = item
                if not first and (item["title"] or item["body"]):
                    self.plugin_updated.emit(item)
            except Exception:  # noqa: BLE001
                continue
