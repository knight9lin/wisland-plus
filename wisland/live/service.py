# -*- coding: utf-8 -*-
"""实时字幕服务：包装移植来的 Pipeline，供翻译页和灵动岛收起态使用。"""
from __future__ import annotations

import json
import os

from PySide6 import QtCore

from ..core.config import cfg, expand


class _LiveConfig:
    """给 Pipeline / Translator 用的配置适配器：读 wisland config.json 的 live.* 节，
    翻译 Key 与 wisland 翻译页共用（translate.api_key，或 translate.import_from 指向的译声配置）。"""

    def get(self, path: str, default=None):
        if path == "translate.api_key":
            return _api_key()
        if path in ("translate.base_url", "translate.model"):
            v = cfg.get(path)
            if v:
                return v
        v = cfg.get("live." + path)
        return default if v is None else v

    def set(self, path, value, save=True):
        cfg.set("live." + path, value, save)


def _gemini_key() -> str:
    return str(
        cfg.get("usage.gemini_api_key")
        or cfg.get("translate.gemini_api_key")
        or os.getenv("GEMINI_API_KEY")
        or ""
    ).strip()


def _api_key() -> str:
    key = str(cfg.get("translate.api_key") or "").strip()
    if key:
        return key
    src = expand(cfg.get("translate.import_from") or "")
    if src and os.path.exists(src):
        try:
            return str(json.load(open(src, encoding="utf-8")).get("translate", {}).get("api_key") or "")
        except Exception:  # noqa: BLE001
            return ""
    return ""


class LiveService(QtCore.QObject):
    status = QtCore.Signal(str)
    error = QtCore.Signal(str)
    partial = QtCore.Signal(str)                 # 正在说的原文（流式草稿）
    segment = QtCore.Signal(str, str)            # (sid, 原文整句)
    live_zh = QtCore.Signal(str, str)            # (sid, 实时译文)
    final_zh = QtCore.Signal(str, str)           # (sid, 最终译文)
    level = QtCore.Signal(float)
    running_changed = QtCore.Signal(bool)
    downloading_changed = QtCore.Signal(bool)    # 正在下载识别模型

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pipe = None
        self.running = False
        self._dl = None

    def language(self) -> str:
        lang = str(cfg.get("live.language", "ja") or "ja").lower()
        return "en" if lang == "en" else "ja"

    def set_language(self, lang: str):
        lang = "en" if lang == "en" else "ja"
        if lang == self.language():
            return
        cfg.set("live.language", lang)
        if self.running:
            self.stop()
            QtCore.QTimer.singleShot(350, self.start_listen)

    def available(self) -> tuple[bool, str]:
        return True, ""

    @property
    def downloading(self) -> bool:
        return bool(self._dl and self._dl.running)

    def toggle(self):
        if self.downloading:
            self._dl.cancel()
        elif self.running:
            self.stop()
        else:
            self.start_listen()

    def start_listen(self):
        if self.running or self.downloading:
            return
        lang = self.language()
        ds_key = _api_key()
        ds_base = str(cfg.get("translate.base_url") or "https://api.deepseek.com").strip()
        ds_model = str(cfg.get("translate.model") or "deepseek-flash").strip()
        from .cloud_live import CloudLivePipeline
        p = CloudLivePipeline(ds_key=ds_key, ds_base=ds_base, ds_model=ds_model, lang=lang)
        p.sig_status.connect(self.status)
        p.sig_error.connect(self.error)
        p.sig_partial.connect(self.partial)
        p.sig_segment.connect(lambda seg: self.segment.emit(seg.sid, seg.jp))
        p.sig_live_zh.connect(self.live_zh)
        p.sig_final_zh.connect(self.final_zh)
        p.sig_level.connect(self.level)
        p.finished.connect(lambda p=p: self._finished() if self.pipe is p else None)
        self.pipe = p
        self.running = True
        p.start()
        self.running_changed.emit(True)

    def _download(self):
        """第一次使用：在后台下载模型，下完自动开始聆听。"""
        from .download import ModelDownloader
        if self._dl is None:
            self._dl = ModelDownloader(self)
            self._dl.progress.connect(lambda f, text: self.status.emit(text))
            self._dl.finished.connect(self._downloaded)
        self.status.emit("正在连接下载服务器…")
        self._dl.start()
        self.downloading_changed.emit(True)

    def _downloaded(self, ok: bool, msg: str):
        self.downloading_changed.emit(False)
        if ok:
            self.status.emit("模型下载完成")
            self.start_listen()
        else:
            self.error.emit(msg)

    def clip(self, sid: str):
        for pipe in (self.pipe, getattr(self, "_last_pipe", None)):
            if pipe is not None and sid:
                try:
                    a = pipe.get_clip(sid)
                    if a is not None:
                        return a
                except Exception:  # noqa: BLE001
                    pass
        return None

    def stop(self, wait: bool = False):
        """停止聆听。等待音频线程结束放到后台，不阻塞界面（退出程序时 wait=True）。"""
        p, self.pipe = self.pipe, None
        if p is not None:
            self._last_pipe = p
        self._finished()
        if p is None:
            return
        if wait:
            try:
                p.stop()
            except Exception:  # noqa: BLE001
                pass
            return
        from ..core.bg import run_bg
        self._stopping = p                     # 保持引用直到线程结束
        run_bg(lambda: p.stop(), on_done=lambda _r: setattr(self, "_stopping", None))

    def _finished(self):
        if self.running:
            self.running = False
            self.running_changed.emit(False)
        self.pipe = None

    def start(self):
        pass
