# -*- coding: utf-8 -*-
import base64
import os
import sys
import tempfile
import unittest

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from tests.kodistubs import install_kodi_stubs


class TestMediaCore(unittest.TestCase):
    def test_mediacore_has_zero_xbmc_imports(self):
        mc_dir = os.path.join(ADDON_ROOT, "resources", "lib", "mediacore")
        for root_dir, _dirs, files in os.walk(mc_dir):
            for fname in files:
                if not fname.endswith(".py"):
                    continue
                path = os.path.join(root_dir, fname)
                with open(path, "r", encoding="utf-8") as f:
                    src = f.read()
                for line in src.splitlines():
                    stripped = line.strip()
                    if stripped.startswith("#"):
                        continue
                    self.assertNotRegex(
                        stripped,
                        r"^(import|from)\s+xbmc",
                        f"Forbidden xbmc* import found in {path}: {stripped}",
                    )

    def test_stream_release_hash_and_magnet_sanitization(self):
        from resources.lib.mediacore.models import StreamRelease

        raw_hex = "A" * 40
        b32 = base64.b32encode(bytes.fromhex(raw_hex)).decode("ascii")
        rel_b32 = StreamRelease(title="Test", info_hash=b32)
        self.assertEqual(rel_b32.info_hash, raw_hex.lower())

        dirty_mag = f"magnet:?xt=urn:btih:{raw_hex}&dn=My\r\nMovie\t2025\nextra=junk"
        rel_mag = StreamRelease(title="My Movie", url=dirty_mag)
        self.assertNotIn("\r", rel_mag.url)
        self.assertNotIn("\n", rel_mag.url)
        self.assertNotIn("\t", rel_mag.url)
        self.assertIn("tr=", rel_mag.url)

    def test_scoring_deduplicates_and_prioritizes_spanish_and_debrid(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.mediacore.scoring.ranker"),
            settings={
                "torrent_sort": "Quality",
                "torrent_quality": "1080p",
                "spanish_boost": "true",
                "spanish_filter_mode": "boost",
                "spanish_variant": "castellano",
            },
        ) as ctx:
            from resources.lib.mediacore.models import StreamRelease

            ranker = ctx.ranker.ScoringEngine()
            h_shared = "1" * 40
            r_eng = StreamRelease(
                source_name="Torrentio",
                title="Movie.2024.1080p.WEB-DL.x264-GRP",
                info_hash="2" * 40,
                seeds=200,
                quality="1080p",
            )
            r_es_1 = StreamRelease(
                source_name="Torrentio",
                title="Pelicula.2024.1080p.Castellano.x265",
                info_hash=h_shared,
                seeds=20,
                quality="1080p",
                variant="Castellano",
            )
            r_es_2 = StreamRelease(
                source_name="Torznab",
                title="Pelicula.2024.1080p.Castellano.x265",
                info_hash=h_shared,
                seeds=80,
                quality="1080p",
                variant="Castellano",
                is_debrid_cached=True,
                debrid_provider="RD",
            )

            ranked = ranker.process_and_rank([r_eng, r_es_1, r_es_2])
            self.assertEqual(len(ranked), 2)
            top = ranked[0]
            self.assertEqual(top.info_hash, h_shared)
            self.assertEqual(top.seeds, 80)
            self.assertTrue(top.is_debrid_cached)
            self.assertIn("Torrentio", top.source_name)
            self.assertIn("Torznab", top.source_name)

    def test_playback_manager_strict_debrid_and_torrserver_fallback(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.mediacore.playback.manager"),
            settings={"strict_debrid": "true", "torrent_engine": "TorrServer"},
        ) as ctx:
            from resources.lib.mediacore.models import PlaybackResult, StreamRelease

            db_path = os.path.join(ctx.env.profile_dir, "test_pm.db")
            cache = ctx.cache.CacheDB(db_path=db_path)
            pm = ctx.manager.PlaybackManager(cache=cache)
            rel = StreamRelease(title="Movie", info_hash="3" * 40)

            res = pm.resolve(rel)
            self.assertFalse(res.success)
            self.assertTrue(res.blocked_by_policy)
            cache.close()

        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.mediacore.playback.manager"),
            settings={"strict_debrid": "false", "torrent_engine": "TorrServer"},
        ) as ctx:
            from resources.lib.mediacore.models import PlaybackResult, StreamRelease

            db_path = os.path.join(ctx.env.profile_dir, "test_pm2.db")
            cache = ctx.cache.CacheDB(db_path=db_path)
            pm = ctx.manager.PlaybackManager(cache=cache)
            pm.torrserver.resolve = lambda _r: PlaybackResult(success=False, provider="TorrServer", error="offline")
            pm.elementum.resolve = lambda r: PlaybackResult(success=True, url="http://127.0.0.1:65220/files/test.mkv", provider="Elementum", title=r.title)

            notices = []
            rel = StreamRelease(title="Movie", info_hash="4" * 40)
            res = pm.resolve(rel, confirm_p2p=lambda: True, notify_fn=notices.append)
            self.assertTrue(res.success)
            self.assertEqual(res.provider, "Elementum")
            self.assertIn("Elementum", res.fallback_notice)
            self.assertEqual(len(notices), 1)
            cache.close()

    def test_torznab_xml_parsing_with_mocked_http(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.mediacore.sources.torznab"),
            settings={"torznab_enabled": "true", "torznab_url": "http://127.0.0.1:9696/1", "torznab_apikey": "abc"},
        ) as ctx:
            from resources.lib.mediacore.models import MediaItem

            src = ctx.torznab.TorznabSource()
            xml_payload = b"""<?xml version="1.0" encoding="UTF-8"?>
            <rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2015/feed">
              <channel>
                <item>
                  <title>Dune.Part.Two.2024.1080p.Castellano.x265</title>
                  <link>magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</link>
                  <torznab:attr name="seeders" value="150"/>
                  <torznab:attr name="peers" value="200"/>
                  <torznab:attr name="size" value="4294967296"/>
                  <torznab:attr name="infohash" value="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"/>
                  <torznab:attr name="indexer" value="Mejortorrent"/>
                </item>
              </channel>
            </rss>"""
            src.http.get = lambda _url, timeout=7.0: (xml_payload, 200)
            item = MediaItem(media_type="movie", title="Dune", year=2024, ids={"imdb": "tt15239678"})
            releases = src.search(item)
            self.assertEqual(len(releases), 1)
            self.assertEqual(releases[0].seeds, 150)
            self.assertEqual(releases[0].info_hash, "a" * 40)
            self.assertIn("Mejortorrent", releases[0].source_name)

    def test_http_client_rejects_oversized_response(self):
        from resources.lib.mediacore.core.http_client import _read_bounded

        class _FakeResp:
            def __init__(self, chunks):
                self._chunks = list(chunks)

            def read(self, _n):
                return self._chunks.pop(0) if self._chunks else b""

        with self.assertRaises(ValueError):
            _read_bounded(_FakeResp([b"x" * 100, b"y" * 100]), max_bytes=150)

    def test_stremio_filters_aiostreamserror_meta(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.config", "resources.lib.stremio")) as ctx:
            client = ctx.stremio.StremioClient()
            client._get = lambda _url, timeout=None: {
                "metas": [
                    {"id": "aiostreamserror.123", "name": "Error"},
                    {"id": "tt1234567", "name": "Valid Movie"},
                ]
            }
            items = client.get_catalog("https://addon.example", "movie", "top")
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["id"], "tt1234567")
            client.cache.close()


if __name__ == "__main__":
    unittest.main()
