# -*- coding: utf-8 -*-
import io
import os
import re
import sys
import unittest
import urllib.error
from email.message import Message
from unittest import mock

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from tests.kodistubs import install_kodi_stubs

_EMOJI_RE = re.compile("[\U00010000-\U0010ffff\u2600-\u27bf]")
_SAMPLE_HASH_1 = "a" * 40
_SAMPLE_HASH_2 = "b" * 40


class TestAceStreamSearchAndRoutes(unittest.TestCase):
    def test_search_falls_back_to_configured_ipfs_m3u_lists_when_search_ace_403(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.acestream",
                "resources.lib.acestream_search",
            )
        ):
            import resources.lib.acestream as ace_mod
            import resources.lib.acestream_search as search_mod

            search_mod._search_ace_cf_warned = False
            hdrs = Message()
            hdrs["Server"] = "cloudflare"
            hdrs["cf-mitigated"] = "challenge"
            cf_err = urllib.error.HTTPError(
                "https://search-ace.stream/search?query=dazn",
                403,
                "Forbidden",
                hdrs,
                io.BytesIO(b"<html>Just a moment...</html>"),
            )

            sample_channels = [
                {"title": "DAZN LaLiga HD", "hash": _SAMPLE_HASH_1, "group": "Fútbol España", "logo": "", "tvg_id": ""},
                {"title": "Canal Cocina", "hash": _SAMPLE_HASH_2, "group": "Documentales", "logo": "", "tvg_id": ""},
            ]

            client = search_mod.AceStreamSearchClient()
            try:
                with (
                    mock.patch.object(ace_mod.AceStreamClient, "fetch_channels", return_value=sample_channels),
                    mock.patch("urllib.request.urlopen", side_effect=cf_err),
                    mock.patch.object(client, "fetch_acestreamid", return_value=[]),
                ):
                    results = client.search("dazn futbol", force_refresh=True)

                self.assertEqual(len(results), 1)
                self.assertEqual(results[0]["hash"], _SAMPLE_HASH_1)
                self.assertEqual(results[0]["source"], "Lista IPFS/M3U")
                self.assertTrue(search_mod._search_ace_cf_warned)
            finally:
                client.cache.close()

    def test_live_acestream_source_maps_hash_and_title(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.acestream_search",
                "resources.lib.mediacore.sources.live",
            ),
            settings={"acestream_enabled": "true"},
        ):
            from resources.lib.mediacore.sources.live import LiveAceStreamSource

            src = LiveAceStreamSource()
            try:
                fake_results = [
                    {
                        "title": "Movistar LaLiga",
                        "hash": _SAMPLE_HASH_1,
                        "source": "Lista IPFS/M3U",
                    }
                ]
                with mock.patch.object(src._searcher, "search", return_value=fake_results):
                    releases = src.search_query("LaLiga")

                self.assertEqual(len(releases), 1)
                self.assertEqual(releases[0].info_hash, _SAMPLE_HASH_1)
                self.assertEqual(releases[0].url, f"acestream://{_SAMPLE_HASH_1}")
                self.assertEqual(releases[0].title, "Movistar LaLiga")
                self.assertEqual(releases[0].source_name, "AceStream (Lista IPFS/M3U)")
            finally:
                src._searcher.cache.close()

    def test_acestream_menu_includes_qr_and_has_no_emojis(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.ui",
                "resources.lib.router",
                "resources.lib.routes.acestream",
            )
        ) as ctx:
            r = ctx.router.Router()
            try:
                r.dispatch(["plugin://plugin.video.stremio4kodi/", "10", "?action=acestream"])
                urls = [url for _h, url, _li, _folder in ctx.env.directory_items]
                labels = [li.label for _h, _url, li, _folder in ctx.env.directory_items]
                self.assertTrue(any("action=acestream_manual_qr" in u for u in urls))
                for lbl in labels:
                    self.assertIsNone(_EMOJI_RE.search(lbl), f"Emoji found in AceStream label: {lbl!r}")
            finally:
                r.cache.close()

    def test_acestream_search_cancelled_closes_directory_cleanly(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.ui",
                "resources.lib.router",
                "resources.lib.routes.acestream",
            )
        ) as ctx:
            import resources.lib.ui as ui_mod

            r = ctx.router.Router()
            try:
                with mock.patch.object(ui_mod, "show_input", return_value=""):
                    r.dispatch(["plugin://plugin.video.stremio4kodi/", "11", "?action=acestream_search"])
                self.assertEqual(len(ctx.env.end_directory_calls), 1)
                _handle, succeeded, _upd, _c2d = ctx.env.end_directory_calls[-1]
                self.assertFalse(succeeded)
            finally:
                r.cache.close()

    def test_acestream_manual_qr_extracts_hash_and_plays(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.ui",
                "resources.lib.router",
                "resources.lib.routes.acestream",
            )
        ) as ctx:
            import resources.lib.routes.acestream as ace_route

            r = ctx.router.Router()
            try:
                with (
                    mock.patch(
                        "resources.lib.websetup.lan_input.prompt_text_via_qr",
                        return_value=f"acestream://{_SAMPLE_HASH_1.upper()}",
                    ),
                    mock.patch.object(ace_route, "play_acestream_hash") as play_mock,
                ):
                    r.dispatch(["plugin://plugin.video.stremio4kodi/", "12", "?action=acestream_manual_qr"])

                play_mock.assert_called_once_with(r, _SAMPLE_HASH_1, "AceStream QR", handle=None, hash_type="id")
                history = ace_route.get_manual_acestream_history()
                self.assertEqual(history[0]["hash"], _SAMPLE_HASH_1)
            finally:
                r.cache.close()

    def test_bundled_m3u8_playlist_parses_infohash_and_builds_play_urls(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.acestream",
            ),
            settings={"acestream_urls": ""},
        ):
            from resources.lib.acestream import AceStreamClient

            client = AceStreamClient()
            try:
                channels = client.fetch_channels(force_refresh=True)
                self.assertGreater(len(channels), 1500)
                self.assertEqual(channels[0]["hash_type"], "infohash")
                self.assertEqual(len(channels[0]["hash"]), 40)

                aceweb_ih = AceStreamClient.build_play_url(_SAMPLE_HASH_1, "Test", engine="AceWeb", hash_type="infohash")
                horus_ih = AceStreamClient.build_play_url(_SAMPLE_HASH_1, "Test", engine="Horus", hash_type="infohash")
                aceweb_id = AceStreamClient.build_play_url(_SAMPLE_HASH_1, "Test", engine="AceWeb", hash_type="id")
                self.assertIn(f"?infohash={_SAMPLE_HASH_1}", aceweb_ih)
                self.assertIn(f"&infohash={_SAMPLE_HASH_1}", horus_ih)
                self.assertIn(f"?id={_SAMPLE_HASH_1}", aceweb_id)
            finally:
                client.cache.close()

    def test_extract_hash_and_type_detects_infohash_url(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.ui",
                "resources.lib.routes.acestream",
            )
        ):
            from resources.lib.routes.acestream import _extract_acestream_hash_and_type

            h, ht = _extract_acestream_hash_and_type(
                f"http://127.0.0.1:6878/ace/getstream?infohash={_SAMPLE_HASH_2.upper()}&pid=12"
            )
            self.assertEqual(h, _SAMPLE_HASH_2)
            self.assertEqual(ht, "infohash")

    def test_catalog_segments_playlist_by_country_and_category_with_es_first(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.acestream_catalog",
                "resources.lib.acestream",
            ),
            settings={"acestream_urls": ""},
        ):
            from resources.lib.acestream import AceStreamClient
            from resources.lib.acestream_catalog import (
                filter_and_rank_channels,
                get_categories,
                get_countries,
            )

            client = AceStreamClient()
            try:
                channels = client.fetch_channels(force_refresh=True)
                countries = get_countries(channels)
                categories = get_categories(channels)

                self.assertEqual(countries[0]["name"], "Espana")
                self.assertGreater(countries[0]["count"], 50)
                self.assertEqual(countries[-1]["name"], "Internacional")

                self.assertEqual(categories[0]["name"], "Deportes")
                self.assertGreater(categories[0]["count"], 150)

                dazn = filter_and_rank_channels(channels, query="dazn")
                self.assertGreater(len(dazn), 5)
                self.assertEqual(dazn[0]["country"], "Espana")
                self.assertNotIn("shickat", dazn[0]["title"].lower())
                self.assertNotIn("http", dazn[0]["title"].lower())
            finally:
                client.cache.close()

    def test_traditional_countries_and_categories_routes_have_no_emojis(self):
        with install_kodi_stubs(
            reload=(
                "resources.lib.compat",
                "resources.lib.config",
                "resources.lib.cache",
                "resources.lib.ui",
                "resources.lib.acestream_catalog",
                "resources.lib.acestream",
                "resources.lib.router",
                "resources.lib.routes.acestream",
            ),
            settings={"acestream_urls": ""},
        ) as ctx:
            r = ctx.router.Router()
            try:
                for query in (
                    "?action=acestream_traditional",
                    "?action=acestream_countries",
                    "?action=acestream_country&country=Espana",
                    "?action=acestream_categories",
                    "?action=acestream_category&country=Espana&category=Deportes",
                ):
                    ctx.env.directory_items.clear()
                    r.dispatch(["plugin://plugin.video.stremio4kodi/", "20", query])
                    self.assertGreater(len(ctx.env.directory_items), 0, f"Empty directory for {query}")
                    for _h, _url, li, _folder in ctx.env.directory_items:
                        self.assertIsNone(_EMOJI_RE.search(li.label), f"Emoji in {query}: {li.label!r}")
            finally:
                r.cache.close()


if __name__ == "__main__":
    unittest.main()
