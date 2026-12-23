# -*- coding: utf-8 -*-
import io
import json
import os
import sys
import unittest
from unittest.mock import patch

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from tests.kodistubs import install_kodi_stubs


class _FakeHTTPResp:
    def __init__(self, body_bytes):
        self._buf = io.BytesIO(body_bytes)

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestIntroDBAndMultiSubtitles(unittest.TestCase):
    def test_parse_segments_v4_and_legacy(self):
        with install_kodi_stubs(reload=("resources.lib.introdb",)) as ctx:
            introdb = ctx.introdb

            v4 = {
                "tvdb_id": 169,
                "intro": [{"start_ms": 12000, "end_ms": 75000}],
                "recap": [{"start_ms": 1000, "end_ms": 11000}],
                "credits": [{"start_ms": 2500000, "end_ms": 2600000}],
                "preview": [],
            }
            parsed_v4 = introdb.parse_segments_payload(v4)
            self.assertEqual(parsed_v4["intro"], (12.0, 75.0))
            self.assertEqual(parsed_v4["recap"], (1.0, 11.0))
            self.assertEqual(parsed_v4["credits"], (2500.0, 2600.0))

            legacy = {
                "intro": {"start_sec": 5.5, "end_sec": 45.25},
                "recap": {"start_sec": 0.0, "end_sec": 1.0},  # < 3s ignored
            }
            parsed_legacy = introdb.parse_segments_payload(legacy)
            self.assertEqual(parsed_legacy, {"intro": (5.5, 45.25)})

    def test_fetch_episode_segments_fallback_and_cache(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.introdb")
        ) as ctx:
            introdb = ctx.introdb
            cache = ctx.cache.CacheDB(os.path.join(ctx.env.profile_dir, "intro.db"))
            calls = []

            def fake_get(url, timeout=3.0):
                calls.append(url)
                if "api.theintrodb.org" in url:
                    raise OSError("timeout")
                return {"intro": {"start_sec": 10.0, "end_sec": 65.0}}

            try:
                segs = introdb.fetch_episode_segments(
                    imdb_id="tt0903747",
                    season=1,
                    episode=1,
                    cache=cache,
                    http_get_fn=fake_get,
                )
                self.assertEqual(segs, {"intro": (10.0, 65.0)})
                self.assertEqual(len(calls), 2)

                # Second call hits CacheDB without network
                segs_cached = introdb.fetch_episode_segments(
                    imdb_id="tt0903747",
                    season=1,
                    episode=1,
                    cache=cache,
                    http_get_fn=fake_get,
                )
                self.assertEqual(segs_cached, {"intro": (10.0, 65.0)})
                self.assertEqual(len(calls), 2)
            finally:
                cache.close()

    def test_find_active_segment_boundaries(self):
        with install_kodi_stubs(reload=("resources.lib.introdb",)) as ctx:
            introdb = ctx.introdb
            segs = {"recap": (0.0, 20.0), "intro": (25.0, 85.0)}

            self.assertEqual(introdb.find_active_segment(segs, 5.0), ("recap", 0.0, 20.0))
            self.assertIsNone(introdb.find_active_segment(segs, 5.0, allow_recap=False))
            self.assertEqual(introdb.find_active_segment(segs, 30.0), ("intro", 25.0, 85.0))
            self.assertIsNone(introdb.find_active_segment(segs, 83.5))  # within 2s of end
            self.assertIsNone(introdb.find_active_segment(segs, 30.0, skipped_types={"intro"}))

    def test_playback_monitor_auto_skip_and_no_double_skip(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.introdb", "service"),
            settings={"skip_intro_mode": "Auto", "skip_recap_enabled": "true"},
        ) as ctx:
            cache = ctx.cache.CacheDB(os.path.join(ctx.env.profile_dir, "svc.db"))
            try:
                mon = ctx.service.PlaybackMonitor(cache)
                mon._playing = True
                mon._intro_segments = {"intro": (10.0, 70.0)}
                seeks = []
                mon.isPlaying = lambda: True
                mon.getTime = lambda: 15.0
                mon.seekTime = lambda t: seeks.append(t)

                mon._check_skip_segments()
                self.assertEqual(seeks, [70.0])

                # Calling again in the same window must not seek a second time
                mon._check_skip_segments()
                self.assertEqual(seeks, [70.0])
            finally:
                cache.close()

    def test_playback_monitor_ask_mode_and_disabled(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.introdb", "service"),
            settings={"skip_intro_mode": "Preguntar"},
        ) as ctx:
            cache = ctx.cache.CacheDB(os.path.join(ctx.env.profile_dir, "svc_ask.db"))
            try:
                mon = ctx.service.PlaybackMonitor(cache)
                mon._playing = True
                mon._intro_segments = {"intro": (10.0, 70.0), "recap": (0.0, 9.0)}
                seeks = []
                mon.isPlaying = lambda: True
                mon.getTime = lambda: 20.0
                mon.seekTime = lambda t: seeks.append(t)

                with patch.object(ctx.service.xbmcgui.Dialog, "yesno", return_value=False):
                    mon._check_skip_segments()
                self.assertEqual(seeks, [])
                self.assertIn("intro", mon._skipped_segments)

                # Confirming recap skips to 9.0
                mon.getTime = lambda: 3.0
                with patch.object(ctx.service.xbmcgui.Dialog, "yesno", return_value=True):
                    mon._check_skip_segments()
                self.assertEqual(seeks, [9.0])
            finally:
                cache.close()

        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.introdb", "service"),
            settings={"skip_intro_mode": "Desactivado"},
        ) as ctx:
            cache = ctx.cache.CacheDB(os.path.join(ctx.env.profile_dir, "svc_off.db"))
            try:
                mon = ctx.service.PlaybackMonitor(cache)
                mon._playing = True
                mon._intro_segments = {"intro": (10.0, 70.0)}
                seeks = []
                mon.isPlaying = lambda: True
                mon.getTime = lambda: 20.0
                mon.seekTime = lambda t: seeks.append(t)
                mon._check_skip_segments()
                self.assertEqual(seeks, [])
                self.assertEqual(mon._skipped_segments, set())
            finally:
                cache.close()

    def test_subtitles_fallback_when_primary_lacks_target_language(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.subtitles"),
            settings={
                "subs_addon_url": "https://primary.subs.test/manifest.json",
                "subs_fallback_url": "https://fallback.subs.test/manifest.json",
                "priority_lang_1": "es",
            },
        ) as ctx:
            submod = ctx.subtitles
            seen_endpoints = []

            def fake_urlopen(req, timeout=6):
                url = req.full_url if hasattr(req, "full_url") else str(req)
                seen_endpoints.append(url)
                if "primary.subs.test" in url:
                    payload = {"subtitles": [{"id": "1", "lang": "eng", "url": "https://cdn/en.srt"}]}
                elif "fallback.subs.test" in url:
                    payload = {"subtitles": [{"id": "2", "lang": "spa", "url": "https://cdn/es.srt"}]}
                else:
                    payload = {"subtitles": []}
                return _FakeHTTPResp(json.dumps(payload).encode("utf-8"))

            with patch.object(submod.urllib.request, "urlopen", side_effect=fake_urlopen):
                subs = submod.fetch_subtitles_rich("tt1234567", media_type="movie", priority_langs=["es", "en"])

            self.assertTrue(any("primary.subs.test/subtitles/movie/tt1234567.json" in u for u in seen_endpoints))
            self.assertTrue(any("fallback.subs.test/subtitles/movie/tt1234567.json" in u for u in seen_endpoints))
            self.assertEqual(subs[0]["iso1"], "es")
            self.assertEqual(subs[0]["url"], "https://cdn/es.srt")

    def test_vtt_to_srt_and_download_auto_conversion(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.subtitles"),
        ) as ctx:
            submod = ctx.subtitles
            sample_vtt = (
                "WEBVTT\n\n"
                "NOTE comment\n\n"
                "00:01.500 --> 00:04.250 align:middle\n"
                "Hola mundo\n\n"
                "01:02:03.000 --> 01:02:05.500\n"
                "Segunda linea\n"
            )
            srt = submod.vtt_to_srt(sample_vtt)
            self.assertIn("1\n00:00:01,500 --> 00:00:04,250\nHola mundo", srt)
            self.assertIn("2\n01:02:03,000 --> 01:02:05,500\nSegunda linea", srt)

            with patch.object(
                submod.urllib.request,
                "urlopen",
                return_value=_FakeHTTPResp(sample_vtt.encode("utf-8")),
            ):
                path = submod.download_subtitle_file("https://cdn/test.vtt", "test_vtt.srt")
            self.assertIsNotNone(path)
            with open(path, "r", encoding="utf-8") as fh:
                saved = fh.read()
            self.assertNotIn("WEBVTT", saved)
            self.assertIn("00:00:01,500 --> 00:00:04,250", saved)

    def test_dual_srt_auto_aligns_constant_offset_and_fps_drift(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.subtitles"),
        ) as ctx:
            submod = ctx.subtitles

            # Build 20-minute English V.O. track (23.976fps)
            en_blocks = []
            es_offset_blocks = []
            es_pal_blocks = []
            pal_scale = 25.0 / 23.976  # PAL sub runs faster (timestamps are smaller by 23.976/25)
            for i in range(1, 25):
                t_start = i * 45000  # every 45s up to 18 min
                t_end = t_start + 2500
                en_blocks.append(
                    f"{i}\n{submod.format_srt_timestamp(t_start)} --> {submod.format_srt_timestamp(t_end)}\nEnglish line {i}"
                )
                # Case A: Spanish shifted +12.5 seconds late
                es_offset_blocks.append(
                    f"{i}\n{submod.format_srt_timestamp(t_start + 12500)} --> {submod.format_srt_timestamp(t_end + 12500)}\nLinea ES {i}"
                )
                # Case B: Spanish from PAL 25fps rip + 4s intro cut
                pal_s = int((t_start - 4000) * pal_scale)
                pal_e = int((t_end - 4000) * pal_scale)
                es_pal_blocks.append(
                    f"{i}\n{submod.format_srt_timestamp(pal_s)} --> {submod.format_srt_timestamp(pal_e)}\nLinea PAL {i}"
                )

            en_srt = "\n\n".join(en_blocks) + "\n"
            es_offset_srt = "\n\n".join(es_offset_blocks) + "\n"
            es_pal_srt = "\n\n".join(es_pal_blocks) + "\n"

            merged_off = submod.merge_dual_srt(es_offset_srt, en_srt)
            self.assertIn('<font color="#B0BEC5">Linea ES 1</font>\nEnglish line 1', merged_off)
            self.assertIn('<font color="#B0BEC5">Linea ES 20</font>\nEnglish line 20', merged_off)

            merged_pal = submod.merge_dual_srt(es_pal_srt, en_srt)
            self.assertIn('<font color="#B0BEC5">Linea PAL 1</font>\nEnglish line 1', merged_pal)
            self.assertIn('<font color="#B0BEC5">Linea PAL 24</font>\nEnglish line 24', merged_pal)

    def test_pick_best_aligned_candidate_chooses_synced_spanish_over_mismatched_first(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.subtitles"),
        ) as ctx:
            submod = ctx.subtitles
            tmp_dir = ctx.env.profile_dir

            en_lines = []
            es_bad_lines = []
            es_good_lines = []
            for i in range(1, 15):
                t = i * 30000
                en_lines.append(f"{i}\n{submod.format_srt_timestamp(t)} --> {submod.format_srt_timestamp(t + 2000)}\nEN {i}")
                # Bad candidate has completely unrelated irregular timestamps
                bad_t = i * 17300 + (i % 3) * 9000
                es_bad_lines.append(f"{i}\n{submod.format_srt_timestamp(bad_t)} --> {submod.format_srt_timestamp(bad_t + 1800)}\nBAD {i}")
                # Good candidate aligns with EN
                es_good_lines.append(f"{i}\n{submod.format_srt_timestamp(t + 50)} --> {submod.format_srt_timestamp(t + 2050)}\nGOOD {i}")

            en_path = os.path.join(tmp_dir, "en.srt")
            bad_path = os.path.join(tmp_dir, "es_bad.srt")
            good_path = os.path.join(tmp_dir, "es_good.srt")
            for p, lines in ((en_path, en_lines), (bad_path, es_bad_lines), (good_path, es_good_lines)):
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write("\n\n".join(lines) + "\n")

            winner = submod._pick_best_aligned_candidate([bad_path, good_path], en_path)
            self.assertEqual(winner, good_path)


if __name__ == "__main__":
    unittest.main()
