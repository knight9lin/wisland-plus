# -*- coding: utf-8 -*-
"""轻柔内置提示音效：纯标准库生成短正弦波 WAV 缓存在内存，零外部文件、零额外依赖。"""
from __future__ import annotations

import math
import struct
import winsound

from ..core.config import cfg


def _make_chime_wav(notes: list[tuple[float, float]], rate: int = 22050, gain: float = 0.16) -> bytes:
    """生成柔和淡入淡出的多音阶 16-bit PCM WAV 字节流。"""
    samples = bytearray()
    for freq, dur in notes:
        n = int(rate * dur)
        attack = max(1, int(rate * 0.015))
        release = max(1, int(rate * 0.08))
        for i in range(n):
            env = 1.0
            if i < attack:
                env = i / attack
            elif i > n - release:
                env = max(0.0, (n - i) / release)
            val = math.sin(2.0 * math.pi * freq * (i / rate)) * gain * env
            samples.extend(struct.pack("<h", max(-32767, min(32767, int(val * 32767)))))
    data_len = len(samples)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + data_len, b"WAVE",
        b"fmt ", 16, 1, 1, rate, rate * 2, 2, 16,
        b"data", data_len,
    )
    return header + bytes(samples)


_CHIMES: dict[str, bytes] = {}


def play_chime(kind: str = "soft", dnd: bool = False) -> None:
    """异步播放轻柔提示音（不阻塞 UI 线程）；全屏或关闭音效时静默。"""
    if dnd or not cfg.get("reminders.sound_enabled", True):
        return
    try:
        if kind not in _CHIMES:
            presets = {
                "soft": [(587.33, 0.11), (880.0, 0.18)],             # D5 -> A5
                "done": [(523.25, 0.10), (659.25, 0.10), (783.99, 0.22)],  # C5-E5-G5
                "alert": [(659.25, 0.12), (523.25, 0.16)],           # E5 -> C5
            }
            _CHIMES[kind] = _make_chime_wav(presets.get(kind, presets["soft"]))
        winsound.PlaySound(_CHIMES[kind], winsound.SND_MEMORY | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except Exception:  # noqa: BLE001
        pass
