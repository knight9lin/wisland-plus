# -*- coding: utf-8 -*-
"""不打开 Thunderbird 也能收到新邮件提醒：直接用 IMAP 查收件箱的未读邮件。

- 账户列表首次自动从 Thunderbird 的 prefs.js 读取（只有服务器和用户名，Thunderbird 不保存可读的密码），
  写入 config.json → mail.imap，每个账户需要你自己填入授权码 / 应用专用密码（password）后才会检查；
- Thunderbird 正在运行时不检查（由 Thunderbird 自己的通知负责，避免重复提醒）；
- 只统计数量，不读取邮件内容。
"""
from __future__ import annotations

import imaplib
import re
import time
import traceback

import psutil
from PySide6 import QtCore

from ..core.bg import run_bg, ui
from ..core.config import cfg
from .notify import thunderbird_profile


def thunderbird_accounts() -> list[dict]:
    prof = thunderbird_profile()
    if not prof:
        return []
    try:
        text = (prof / "prefs.js").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    servers: dict[str, dict] = {}
    for m in re.finditer(r'user_pref\("mail\.server\.(server\d+)\.(hostname|port|type|userName)",\s*"?([^")]*)"?\);', text):
        servers.setdefault(m.group(1), {})[m.group(2)] = m.group(3)
    out = []
    for s in servers.values():
        if s.get("type") == "imap" and s.get("hostname") and s.get("userName"):
            out.append({"host": s["hostname"], "port": int(s.get("port") or 993), "user": s["userName"],
                        "password": "", "enabled": True})
    return out


def thunderbird_running() -> bool:
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() == "thunderbird.exe":
            return True
    return False


class MailCheckService(QtCore.QObject):
    new_mail = QtCore.Signal(str, int)        # 账户, 新邮件数
    code_detected = QtCore.Signal(str, str)   # (code, source)

    def __init__(self, parent=None):
        super().__init__(parent)
        ui(lambda: None)
        self._known: dict[str, set] = {}
        self._recent_codes: dict[str, float] = {}
        self._busy = False
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self.check)

    def start(self):
        if not cfg.get("mail.imap"):
            accts = thunderbird_accounts()
            if accts:
                cfg.set("mail.imap", accts)
        sec = max(30, int(cfg.get("mail.interval_s") or 120))
        self._timer.start(sec * 1000)
        QtCore.QTimer.singleShot(8000, self.check)

    def stop(self):
        self._timer.stop()

    def _accounts(self) -> list[dict]:
        return [a for a in (cfg.get("mail.imap") or [])
                if isinstance(a, dict) and a.get("enabled", True) and a.get("password")]

    def check(self):
        accts = self._accounts()
        if self._busy or not accts:
            return
        self._busy = True
        run_bg(self._check_all, accts, on_done=self._done, on_error=lambda e: setattr(self, "_busy", False))

    @staticmethod
    def _unseen(a: dict, known: set | None = None) -> tuple[set, list[tuple[str, str]]]:
        from email import message_from_bytes
        from email.header import decode_header
        from .reminders import extract_verification_code

        m = imaplib.IMAP4_SSL(a["host"], int(a.get("port") or 993), timeout=20)
        codes: list[tuple[str, str]] = []
        try:
            m.login(a["user"], a["password"])
            try:
                imaplib.Commands.setdefault("ID", ("AUTH", "SELECTED", "NONAUTH"))
                m._simple_command("ID", '("name" "wisland" "version" "1.0")')
            except Exception:  # noqa: BLE001
                pass
            m.select("INBOX", readonly=True)
            typ, data = m.uid("search", None, "UNSEEN")
            uids = set((data[0] or b"").split()) if typ == "OK" else set()
            if known is not None and cfg.get("reminders.code_enabled", True):
                new_uids = sorted(uids - known)[-2:]
                for uid in new_uids:
                    try:
                        t2, d2 = m.uid("fetch", uid, "(BODY.PEEK[]<0.4096>)")
                        if t2 != "OK" or not d2 or not isinstance(d2[0], tuple):
                            continue
                        raw = d2[0][1]
                        msg = message_from_bytes(raw)
                        subj_parts = []
                        for part, enc in decode_header(msg.get("Subject", "")):
                            if isinstance(part, bytes):
                                subj_parts.append(part.decode(enc or "utf-8", "ignore"))
                            else:
                                subj_parts.append(str(part))
                        subj = "".join(subj_parts)
                        body_txt = raw.decode("utf-8", "ignore")
                        code = extract_verification_code(subj + "\n" + body_txt)
                        if code:
                            codes.append((code, subj[:24] or a["user"]))
                    except Exception:  # noqa: BLE001
                        continue
            return uids, codes
        finally:
            try:
                m.logout()
            except Exception:  # noqa: BLE001
                pass

    def _check_all(self, accts: list[dict]) -> list[tuple[str, set | None, list[tuple[str, str]]]]:
        out = []
        for a in accts:
            try:
                uids, codes = self._unseen(a, self._known.get(a["user"]))
                out.append((a["user"], uids, codes))
            except Exception as e:  # noqa: BLE001
                print(f"IMAP 检查失败 {a.get('host')}: {str(e)[:80]}")
                out.append((a["user"], None, []))
        return out

    def _done(self, res):
        self._busy = False
        tb = thunderbird_running()
        now = time.time()
        for user, uids, codes in res:
            if uids is None:
                continue
            first = user not in self._known
            new = uids - self._known.get(user, set())
            self._known[user] = uids
            for code, src in codes:
                if now - self._recent_codes.get(code, 0.0) > 30.0:
                    self._recent_codes[code] = now
                    self.code_detected.emit(code, src)
            if not first and new and not tb:
                self.new_mail.emit(user, len(new))


_ = (time, traceback)
