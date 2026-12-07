import unittest
from unittest.mock import patch

import httpx

from wisland.core.config import cfg
from wisland.services.lyrics import Lyrics, LyricsService


TRACK = {"app_name": "Spotify", "title": "富士山下", "artist": "Eason Chan",
         "album": "What's Going On...?", "duration": 259}


class LyricsTests(unittest.TestCase):
    def fetch(self, media, netease, records):
        def respond(request):
            if request.url.host == "music.163.com":
                if isinstance(netease, int):
                    return httpx.Response(netease)
                return httpx.Response(200, json=netease)
            self.assertEqual(request.url.host, "lrclib.net")
            self.assertEqual(request.url.params["track_name"], TRACK["title"])
            self.assertEqual(request.url.params["artist_name"], TRACK["artist"])
            self.assertIsNotNone(records, "LRCLIB unexpectedly queried")
            return httpx.Response(200, json=records)

        service = LyricsService()
        service._client.close()
        with httpx.Client(transport=httpx.MockTransport(respond)) as service._client:
            return service._fetch(media)

    def test_netease_id_retains_translation(self):
        lyrics = self.fetch(dict(TRACK, song_id="123"),
                            {"lrc": {"lyric": "[00:07]Song"}, "tlyric": {"lyric": "[00:07]翻译"}}, None)
        self.assertEqual(lyrics.at(8), (0, "Song", "翻译"))

    def test_fallback_selects_synced_recording(self):
        record = {"trackName": TRACK["title"], "artistName": TRACK["artist"], "albumName": TRACK["album"],
                  "duration": 259, "syncedLyrics": "[00:12]Matched"}
        records = [dict(record, syncedLyrics=None), dict(record, artistName="Cover", syncedLyrics="[00:00]Cover"),
                   dict(record, duration=299, syncedLyrics="[00:00]Live"), record]
        for media, response in [(TRACK, {"result": {"songs": []}}), (TRACK, 503),
                                (dict(TRACK, song_id="123"), {"uncollected": True})]:
            with self.subTest(response=response):
                lyrics = self.fetch(media, response, records)
                self.assertIsNotNone(lyrics)
                self.assertEqual(lyrics.at(13), (0, "Matched", ""))

    def test_unrelated_netease_hit_does_not_mask_lrclib(self):
        # A song of equal length alone is insufficient evidence to fetch its lyrics.
        response = {"result": {"songs": [{"id": 2, "name": "Different title", "duration": 259000}]},
                    "lrc": {"lyric": "[00:01]Wrong song"}}
        self.assertIsNone(self.fetch(TRACK, response, []))

    def test_new_timeline_retries_matching(self):
        self.assertNotEqual(LyricsService.key(dict(TRACK, duration=0)), LyricsService.key(TRACK))


class LyricsRetryTests(unittest.TestCase):
    """网络失败不能当成“这首歌没有歌词”，否则整首歌都不会再查。"""

    def setUp(self):
        override = patch.dict(cfg.data, media={"lyrics": True})
        override.start()
        self.addCleanup(override.stop)
        self.service = LyricsService()
        self.service._client.close()          # 不连真实网络
        self.key = LyricsService.key(TRACK)

    def test_network_failure_is_retried_after_a_cooldown(self):
        with patch("wisland.services.lyrics.time.monotonic", return_value=100.0):
            self.service._failed(self.key)
        self.assertNotIn(self.key, self.service._cache)
        with patch("wisland.services.lyrics.run_bg") as request:
            with patch("wisland.services.lyrics.time.monotonic", return_value=101.0):
                self.assertIsNone(self.service.get(TRACK))
                request.assert_not_called()          # 冷却中不重复请求
            with patch("wisland.services.lyrics.time.monotonic", return_value=200.0):
                self.assertIsNone(self.service.get(TRACK))
                request.assert_called_once()
        self.service._done(self.key, Lyrics([(0.0, "Song")], []))
        self.assertIn(self.key, self.service._cache)
        self.assertNotIn(self.key, self.service._tries)

    def test_repeated_failures_stop_requesting_and_cache_no_lyrics(self):
        for now in (0.0, 100.0, 200.0):
            with patch("wisland.services.lyrics.time.monotonic", return_value=now):
                self.service._failed(self.key)
        self.assertIsNone(self.service._cache[self.key])
        with patch("wisland.services.lyrics.run_bg") as request:
            self.assertIsNone(self.service.get(TRACK))
            request.assert_not_called()


class NeteaseSyncTests(unittest.TestCase):
    """网易云单曲循环、暂停/打断后恢复播放时，进度与歌词同步不能卡死。"""

    def _feed(self, ne, line, at_mono):
        with patch("wisland.services.netease._event_mono", return_value=at_mono):
            ne._line(line)

    def test_single_song_loop_resets_position_to_zero(self):
        from wisland.services.netease import NeteaseLog

        ne = NeteaseLog(path="__nonexistent__")
        self._feed(ne, '[1:2:1207/220000:1000:INFO:app.cpp(1)] 【playing】,"playOneTrackInPlayingList",{"track":{"id":3462300238,"name":"Song","duration":172400,"artists":[{"name":"A"}],"album":{"name":"B"}}}', 100.0)
        self._feed(ne, '[1:2:1207/220000:1100:INFO:app.cpp(1)] 【playing】,"native播放资源load完成，开始播放",{"songId":"3462300238"}', 100.1)
        self._feed(ne, '[1:2:1207/220000:1150:INFO:app.cpp(1)] 【playing】,"native播放state",1,"3462300238_AAA"', 100.15)
        # 播放结束并单曲循环重播同一首
        self._feed(ne, '[1:2:1207/220252:173500:INFO:app.cpp(1)] 【playing】,"3462300238_AAAnative播放结束---",{"reason":"end","code":0,"playedTime":172400}', 272.5)
        self._feed(ne, '[1:2:1207/220252:173600:INFO:app.cpp(1)] 【playing】,"native播放资源load完成，开始播放",{"songId":"3462300238"}', 272.6)
        self._feed(ne, '[1:2:1207/220252:173650:INFO:app.cpp(1)] 【playing】,"native播放state",1,"3462300238_BBB"', 272.65)
        with patch("wisland.services.netease.time.monotonic", return_value=282.65), \
             patch("wisland.services.netease.psutil.pid_exists", return_value=True):
            snap = ne.snapshot()
        self.assertTrue(snap["playing"])
        self.assertAlmostEqual(snap["position"], 10.05, delta=0.2)

    def test_smtc_pause_and_resume_syncs_clock_even_when_elog_lags(self):
        from wisland.services.netease import NeteaseLog

        ne = NeteaseLog(path="__nonexistent__")
        self._feed(ne, '[1:2:1207/220000:1000:INFO:app.cpp(1)] 【playing】,"playOneTrackInPlayingList",{"track":{"id":100,"name":"Song","duration":200000,"artists":[{"name":"A"}],"album":{"name":"B"}}}', 100.0)
        self._feed(ne, '[1:2:1207/220000:1100:INFO:app.cpp(1)] 【playing】,"native播放state",1,"100_AAA"', 100.0)
        # 播放 30s 后被暂停/打断（SMTC 立刻变为暂停，但 elog 尚未落盘）
        ne.sync_playing(False, at=130.0)
        # 暂停持续 60s 后恢复播放（SMTC 立刻变为播放，elog 仍未落盘）
        ne.sync_playing(True, at=190.0)
        # 此时迟到的旧暂停日志（at=130.0）才刷盘，不能把当前播放状态覆盖回暂停
        self._feed(ne, '[1:2:1207/220030:31000:INFO:app.cpp(1)] 【playing】,"native播放state",2,"100_AAA"', 130.0)
        with patch("wisland.services.netease.time.monotonic", return_value=205.0), \
             patch("wisland.services.netease.psutil.pid_exists", return_value=True):
            snap = ne.snapshot()
        self.assertTrue(snap["playing"])
        self.assertAlmostEqual(snap["position"], 45.0, delta=0.2)

    def test_media_publish_detects_cumulative_drift(self):
        from wisland.services.media import MediaService

        svc = MediaService()
        emitted = []
        svc.changed.connect(emitted.append)
        base = {"has_session": True, "app_id": "cloudmusic.exe", "app_name": "网易云音乐",
                "title": "Song", "artist": "A", "album": "B", "playing": True,
                "position": 40.0, "duration": 200.0, "stamp": 100.0,
                "can_prev": True, "can_next": True, "song_id": "100", "source": "netease"}
        svc._publish(dict(base))
        self.assertEqual(len(emitted), 1)
        # 每次小幅偏离 0.7s，两次累计 1.4s > 1.2s 应触发重发同步界面
        svc._publish(dict(base, position=40.0, stamp=100.7))
        svc._publish(dict(base, position=40.0, stamp=101.4))
        self.assertEqual(len(emitted), 2)
