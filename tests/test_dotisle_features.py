# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wisland.services import focus as focus_mod
from wisland.services.reminders import extract_verification_code


class VerificationCodeTests(unittest.TestCase):
    def test_extracts_chinese_and_english_codes(self):
        self.assertEqual(extract_verification_code("【某平台】您的验证码为 482910，5分钟内有效。"), "482910")
        self.assertEqual(extract_verification_code("Your verification code is 123-456."), "123456")
        self.assertEqual(extract_verification_code("839201 是您的登录验证码"), "839201")

    def test_ignores_non_verification_numbers(self):
        self.assertEqual(extract_verification_code("2026年12月4日订单号 884210 已发货，金额 199 元"), "")
        self.assertEqual(extract_verification_code("您的订单 202601 金额 5200 元"), "")


class FocusAndTodoTests(unittest.TestCase):
    def test_focus_timer_modes_and_reset(self):
        svc = focus_mod.FocusTimerService()
        self.assertEqual(svc.state()["text"], "25:00")
        svc.set_mode("countdown")
        svc.set_minutes(10)
        self.assertEqual(svc.state()["text"], "10:00")
        svc.set_mode("stopwatch")
        self.assertEqual(svc.state()["text"], "00:00")

    def test_todo_crud_in_temp_file(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "todos.json"
            with mock.patch.object(focus_mod, "TODOS_PATH", p):
                svc = focus_mod.TodoService()
                it = svc.add("写周报", due_minutes=30)
                self.assertIsNotNone(it)
                self.assertEqual(len(svc.items()), 1)
                svc.toggle(it["id"])
                self.assertTrue(svc.items()[0]["done"])
                svc.delete(it["id"])
                self.assertEqual(len(svc.items()), 0)


class ExtraDotIsleFeatureTests(unittest.TestCase):
    def test_chime_wav_header(self):
        from wisland.services.sound import _make_chime_wav
        wav = _make_chime_wav([(523.25, 0.05)])
        self.assertTrue(wav.startswith(b"RIFF"))
        self.assertIn(b"WAVE", wav[:16])

    def test_drive_letters_from_mask(self):
        from wisland.services.osd import _drive_letters_from_mask
        self.assertEqual(_drive_letters_from_mask((1 << 4) | (1 << 5)), ["E:", "F:"])

    def test_screentime_format_duration(self):
        from wisland.services.screentime import format_duration
        self.assertEqual(format_duration(3660), "1h 1m")
        self.assertEqual(format_duration(900), "15m")


if __name__ == "__main__":
    unittest.main()
