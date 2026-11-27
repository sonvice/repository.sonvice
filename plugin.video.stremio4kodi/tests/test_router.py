# -*- coding: utf-8 -*-
import importlib
import os
import re
import sys
import unittest

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from tests.kodistubs import install_kodi_stubs

_EMOJI_RE = re.compile("[\U00010000-\U0010ffff\u2600-\u27bf]")


class TestRouter(unittest.TestCase):
    def test_all_route_map_targets_exist(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.config", "resources.lib.router")) as ctx:
            for action, (mod_path, func_name) in ctx.router._ROUTE_MAP.items():
                mod = importlib.import_module(mod_path)
                fn = getattr(mod, func_name, None)
                self.assertTrue(callable(fn), f"Route {action!r} -> {mod_path}.{func_name} not callable")

    def test_lazy_clients_not_created_on_settings_or_clear_cache(self):
        with install_kodi_stubs(reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.ui", "resources.lib.router")) as ctx:
            r = ctx.router.Router()
            r.dispatch(["plugin://plugin.video.stremio4kodi/", "1", "?action=settings"])
            self.assertEqual(ctx.env.open_settings_calls, 1)
            self.assertIsNone(r._stremio)
            self.assertIsNone(r._tmdb)
            self.assertIsNone(r._trakt)
            self.assertIsNone(r._resolver)
            self.assertIsNone(r._bitsearch)
            self.assertIsNone(r._rt)

    def test_main_menu_renders_clean_labels_without_emojis(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.ui", "resources.lib.router"),
            settings={"acestream_enabled": "true", "streaming_catalogs_enabled": "true"},
        ) as ctx:
            r = ctx.router.Router()
            # Avoid startup engine prompt touching network/dialogs
            r.cache.set("_dep_engines_prompted", True, ttl=3600)
            r.dispatch(["plugin://plugin.video.stremio4kodi/", "2", ""])
            self.assertGreaterEqual(len(ctx.env.directory_items), 6)
            self.assertLessEqual(len(ctx.env.directory_items), 8)
            labels = [li.label for _h, _url, li, _folder in ctx.env.directory_items]
            self.assertIn("Mi Biblioteca y Listas", labels)
            self.assertIn("Herramientas y Ajustes", labels)
            for lbl in labels:
                self.assertIsNone(_EMOJI_RE.search(lbl), f"Emoji found in menu label: {lbl!r}")
            r.cache.close()

    def test_library_and_tools_submenus_render_cleanly(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.cache", "resources.lib.ui", "resources.lib.router"),
            settings={"streaming_catalogs_enabled": "true", "trakt_enabled": "true"},
        ) as ctx:
            r = ctx.router.Router()
            r.dispatch(["plugin://plugin.video.stremio4kodi/", "10", "?action=library_menu"])
            lib_labels = [li.label for _h, _url, li, _folder in ctx.env.directory_items]
            self.assertIn("Favoritos", lib_labels)
            self.assertIn("Trakt", lib_labels)

            ctx.env.directory_items.clear()
            r.dispatch(["plugin://plugin.video.stremio4kodi/", "11", "?action=tools_menu"])
            tool_labels = [li.label for _h, _url, li, _folder in ctx.env.directory_items]
            self.assertIn("Gestor de Addons Stremio", tool_labels)
            self.assertIn("Buscar desde el Movil (QR)", tool_labels)
            for lbl in lib_labels + tool_labels:
                self.assertIsNone(_EMOJI_RE.search(lbl), f"Emoji found in submenu label: {lbl!r}")
            r.cache.close()

    def test_search_route_distinguishes_video_search_vs_subtitles(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.ui", "resources.lib.router"),
            input_text="Inception",
            select_choice=0,
        ) as ctx:
            r = ctx.router.Router()
            r.dispatch(["plugin://plugin.video.stremio4kodi/", "3", "?action=search"])
            self.assertTrue(any("action=search_results" in cmd and "Inception" in cmd for cmd in ctx.env.builtins))

    def test_error_in_route_shows_sanitized_notification(self):
        with install_kodi_stubs(
            reload=("resources.lib.compat", "resources.lib.config", "resources.lib.ui", "resources.lib.router"),
        ) as ctx:
            r = ctx.router.Router()
            # Force handler lookup to raise with a secret URL
            orig_map = dict(ctx.router._ROUTE_MAP)
            try:
                ctx.router._ROUTE_MAP["clear_cache"] = ("nonexistent.module.boom", "fn")
                r.dispatch(["plugin://plugin.video.stremio4kodi/", "4", "?action=clear_cache"])
                self.assertTrue(ctx.env.notifications)
                _head, msg, _icon, _t = ctx.env.notifications[-1]
                self.assertNotIn("Traceback", msg)
                self.assertNotIn("nonexistent", msg)
            finally:
                ctx.router._ROUTE_MAP.clear()
                ctx.router._ROUTE_MAP.update(orig_map)

    def test_format_display_title_handles_cjk_accents_and_duplicates(self):
        with install_kodi_stubs(reload=("resources.lib.routes.common",)) as ctx:
            fmt = ctx.common.format_display_title
            self.assertEqual(fmt("El viaje de Chihiro", "千と千尋の神隠し"), "El viaje de Chihiro")
            self.assertEqual(fmt("Narcos: México", "Narcos: Mexico"), "Narcos: México")
            self.assertEqual(
                fmt("The Chosen (Los elegidos)", "The Chosen"),
                "The Chosen [COLOR grey](Los elegidos)[/COLOR]",
            )


if __name__ == "__main__":
    unittest.main()
