# -*- coding: utf-8 -*-
import os
import sys
import unittest

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from tests.kodistubs import install_kodi_stubs
from tests.kodistubs.env import FakeListItem


class TestCompat(unittest.TestCase):
    def test_addon_proxy_reloads_when_settings_xml_changes(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat",),
            settings={"torrent_engine": "TorrServer"},
        ) as ctx:
            compat = ctx.compat
            self.assertEqual(compat.setting_str("torrent_engine"), "TorrServer")

            # Simulate another process writing settings.xml on disk + updating setting
            settings_xml = os.path.join(ctx.env.profile_dir, "settings.xml")
            with open(settings_xml, "w", encoding="utf-8") as f:
                f.write('<settings><setting id="torrent_engine">Elementum</setting></settings>')
            ctx.env.settings["torrent_engine"] = "Elementum"
            before = ctx.env.addon_instances

            self.assertEqual(compat.setting_str("torrent_engine"), "Elementum")
            self.assertGreater(ctx.env.addon_instances, before)

    def test_setting_bool_and_int_parsing(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat",),
            settings={"b_true": "true", "b_false": "false", "b_bad": "invalid", "i_ok": "42", "i_low": "-5"},
        ) as ctx:
            compat = ctx.compat
            self.assertTrue(compat.setting_bool("b_true", False))
            self.assertFalse(compat.setting_bool("b_false", True))
            self.assertTrue(compat.setting_bool("b_bad", True))
            self.assertEqual(compat.setting_int("i_ok", 10), 42)
            self.assertEqual(compat.setting_int("i_low", 10, minimum=1, maximum=100), 1)

    def test_set_video_info_kodi19_vs_kodi21(self):
        # Kodi 19 legacy setInfo path
        with install_kodi_stubs(reload=("resources.lib.compat",), kodi_version="19.5 Matrix") as ctx:
            ctx.compat.reset_cached_version()
            li = FakeListItem("Matrix Test")
            ctx.compat.set_video_info(li, {"title": "Dune", "year": "2021", "rating": "8.1", "mediatype": "movie"})
            self.assertIn("video", li.legacy_info)
            self.assertEqual(li.legacy_info["video"]["title"], "Dune")
            self.assertEqual(li.getVideoInfoTag().data, {})

        # Kodi 21 InfoTagVideo path
        with install_kodi_stubs(reload=("resources.lib.compat",), kodi_version="21.0 Omega") as ctx:
            ctx.compat.reset_cached_version()
            li = FakeListItem("Omega Test")
            ctx.compat.set_video_info(li, {"title": "Dune", "year": "2021", "rating": "8.1", "mediatype": "movie"})
            self.assertEqual(li.legacy_info, {})
            self.assertEqual(li.getVideoInfoTag().data["title"], "Dune")
            self.assertEqual(li.getVideoInfoTag().data["year"], 2021)
            self.assertEqual(li.getVideoInfoTag().data["rating"], 8.1)

    def test_is_addon_enabled_rejects_disabled_addon(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat",),
            cond_visibility={
                "System.HasAddon(plugin.video.elementum)": True,
                "System.AddonIsEnabled(plugin.video.elementum)": False,
                "System.AddonIsEnabled(script.module.horus)": True,
            },
        ) as ctx:
            self.assertFalse(ctx.compat.is_addon_enabled("plugin.video.elementum"))
            self.assertTrue(ctx.compat.is_addon_enabled("script.module.horus"))

    def test_wait_for_abort_never_passes_zero(self):
        with install_kodi_stubs(reload=("resources.lib.compat",)) as ctx:
            ctx.compat.wait_for_abort(0)
            ctx.compat.wait_for_abort(-1)
            for _kind, timeout in ctx.env.wait_calls:
                self.assertGreater(timeout, 0)


if __name__ == "__main__":
    unittest.main()
