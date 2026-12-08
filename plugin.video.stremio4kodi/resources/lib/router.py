# -*- coding: utf-8 -*-
"""
Router — Thin URL dispatcher with lazy client initialization & lazy route imports.

Every plugin:// invocation in Kodi launches a fresh Python process, so deferring
client instantiation and route-module imports avoids paying startup costs for
unrelated actions (e.g. settings, clear_cache, mobile_setup, play).
"""
import traceback
from urllib.parse import parse_qs

import xbmcgui

from resources.lib import ui
from resources.lib.logger import log
from resources.lib.routes.common import format_display_title
from resources.lib.textutil import sanitize_user_error

# Action -> (module_path, function_name)
_ROUTE_MAP = {
    "": ("resources.lib.routes.home", "main_menu"),
    "home": ("resources.lib.routes.home", "home_hub"),
    "home_hub": ("resources.lib.routes.home", "home_hub"),
    "library_menu": ("resources.lib.routes.home", "library_menu"),
    "tools_menu": ("resources.lib.routes.home", "tools_menu"),
    "manage_stremio_addons": ("resources.lib.routes.addons", "manage_stremio_addons"),
    "spanish_releases": ("resources.lib.routes.home", "spanish_releases"),
    "top_weekly": ("resources.lib.routes.home", "top_weekly"),
    "widget_continue": ("resources.lib.routes.home", "widget_continue"),
    "widget_trending_movies": ("resources.lib.routes.home", "widget_trending_movies"),
    "widget_trending_shows": ("resources.lib.routes.home", "widget_trending_shows"),
    "widget_spanish": ("resources.lib.routes.home", "widget_spanish"),
    "widget_platforms": ("resources.lib.routes.home", "widget_platforms"),
    "continue_watching": ("resources.lib.routes.home", "continue_watching"),
    "resume_play": ("resources.lib.routes.home", "resume_play"),
    "remove_continue_watching": ("resources.lib.routes.home", "remove_continue_watching"),
    "favorites": ("resources.lib.routes.home", "favorites"),
    "toggle_favorite": ("resources.lib.routes.home", "toggle_favorite"),
    "history": ("resources.lib.routes.home", "history"),
    "clear_cache": ("resources.lib.routes.home", "clear_cache"),
    "clear_history": ("resources.lib.routes.home", "clear_history"),
    "settings": ("resources.lib.routes.home", "settings"),
    "mobile_setup": ("resources.lib.routes.home", "mobile_setup_route"),
    # Catalogs & TMDB
    "movies": ("resources.lib.routes.catalogs", "movies"),
    "series": ("resources.lib.routes.catalogs", "series"),
    "catalog": ("resources.lib.routes.catalogs", "catalog"),
    "genres": ("resources.lib.routes.catalogs", "genres"),
    "genre_list": ("resources.lib.routes.catalogs", "genre_list"),
    "seasons": ("resources.lib.routes.catalogs", "seasons"),
    "episodes": ("resources.lib.routes.catalogs", "episodes"),
    "platforms": ("resources.lib.routes.catalogs", "platforms"),
    "platform_type": ("resources.lib.routes.catalogs", "platform_type"),
    "platform_catalog": ("resources.lib.routes.catalogs", "platform_catalog"),
    "tmdb_movies": ("resources.lib.routes.catalogs", "tmdb_movies"),
    "tmdb_series": ("resources.lib.routes.catalogs", "tmdb_series"),
    "tmdb_catalog": ("resources.lib.routes.catalogs", "tmdb_catalog"),
    "tmdb_genres": ("resources.lib.routes.catalogs", "tmdb_genres"),
    "tmdb_seasons": ("resources.lib.routes.catalogs", "tmdb_seasons"),
    "tmdb_episodes": ("resources.lib.routes.catalogs", "tmdb_episodes"),
    "catalog_list": ("resources.lib.routes.catalogs", "catalog_list_route"),
    # Streams, playback, search & subtitles
    "streams": ("resources.lib.routes.streams", "streams"),
    "play_trailer": ("resources.lib.routes.streams", "play_trailer"),
    "play": ("resources.lib.routes.streams", "play"),
    "play_external": ("resources.lib.routes.streams", "play_external"),
    "manual_torrent": ("resources.lib.routes.streams", "manual_torrent"),
    "dht_search": ("resources.lib.routes.streams", "dht_search"),
    "raw_dht_search": ("resources.lib.routes.streams", "raw_dht_search"),
    "trending": ("resources.lib.routes.streams", "trending"),
    "search": ("resources.lib.routes.streams", "search"),
    "search_qr": ("resources.lib.routes.streams", "search_qr"),
    "search_results": ("resources.lib.routes.streams", "search_results"),
    "search_subtitles": ("resources.lib.routes.streams", "search_subtitles"),
    "manualsearch": ("resources.lib.routes.streams", "subtitle_module_route"),
    "download": ("resources.lib.routes.streams", "subtitle_module_route"),
    # Trakt
    "trakt_menu": ("resources.lib.routes.trakt", "trakt_menu"),
    "trakt_auth": ("resources.lib.routes.trakt", "trakt_auth"),
    "trakt_watchlist": ("resources.lib.routes.trakt", "trakt_watchlist"),
    "trakt_recommendations": ("resources.lib.routes.trakt", "trakt_recommendations"),
    "trakt_trending": ("resources.lib.routes.trakt", "trakt_trending"),
    "trakt_add": ("resources.lib.routes.trakt", "trakt_add"),
    "trakt_remove": ("resources.lib.routes.trakt", "trakt_remove"),
    # AceStream & VPN
    "acestream": ("resources.lib.routes.acestream", "acestream"),
    "acestream_agenda": ("resources.lib.routes.acestream", "acestream_agenda"),
    "acestream_agenda_list": ("resources.lib.routes.acestream", "acestream_agenda_list"),
    "acestream_agenda_event": ("resources.lib.routes.acestream", "acestream_agenda_event"),
    "acestream_trends": ("resources.lib.routes.acestream", "acestream_trends"),
    "acestream_search": ("resources.lib.routes.acestream", "acestream_search"),
    "acestream_traditional": ("resources.lib.routes.acestream", "acestream_traditional"),
    "acestream_countries": ("resources.lib.routes.acestream", "acestream_countries"),
    "acestream_country": ("resources.lib.routes.acestream", "acestream_country"),
    "acestream_categories": ("resources.lib.routes.acestream", "acestream_categories"),
    "acestream_category": ("resources.lib.routes.acestream", "acestream_category"),
    "acestream_category_countries": ("resources.lib.routes.acestream", "acestream_category_countries"),
    "acestream_group": ("resources.lib.routes.acestream", "acestream_group"),
    "acestream_all": ("resources.lib.routes.acestream", "acestream_all"),
    "acestream_play": ("resources.lib.routes.acestream", "acestream_play"),
    "acestream_refresh": ("resources.lib.routes.acestream", "acestream_refresh"),
    "acestream_manual": ("resources.lib.routes.acestream", "acestream_manual"),
    "acestream_manual_qr": ("resources.lib.routes.acestream", "acestream_manual_qr"),
    "acestream_clear_history": ("resources.lib.routes.acestream", "acestream_clear_history"),
    "vpn_toggle": ("resources.lib.routes.acestream", "vpn_toggle"),
    # Engines
    "manage_engines": ("resources.lib.routes.engines", "manage_engines"),
    "install_embedded": ("resources.lib.routes.engines", "install_embedded_route"),
    "install_elementum": ("resources.lib.routes.engines", "install_elementum_route"),
    "install_horus": ("resources.lib.routes.engines", "install_horus_route"),
    "install_both_engines": ("resources.lib.routes.engines", "install_both_engines_route"),
}


class Router:
    def __init__(self):
        self.base_url = ""
        self.handle = -1
        self.params = {}
        self._stremio = None
        self._resolver = None
        self._rd = None
        self._trakt = None
        self._cache = None
        self._bitsearch = None
        self._tmdb = None
        self._rt = None
        self._trailers = None

    @property
    def stremio(self):
        if self._stremio is None:
            from resources.lib.stremio import StremioClient
            self._stremio = StremioClient()
        return self._stremio

    @property
    def resolver(self):
        if self._resolver is None:
            from resources.lib.torrent import TorrentResolver
            self._resolver = TorrentResolver()
        return self._resolver

    @property
    def rd(self):
        if self._rd is None:
            from resources.lib.debrid import RealDebrid
            self._rd = RealDebrid()
        return self._rd

    @property
    def trakt(self):
        if self._trakt is None:
            from resources.lib.trakt import Trakt
            self._trakt = Trakt()
        return self._trakt

    @property
    def cache(self):
        if self._cache is None:
            from resources.lib.cache import CacheDB
            self._cache = CacheDB()
        return self._cache

    @property
    def bitsearch(self):
        if self._bitsearch is None:
            from resources.lib.dht_search import BitsearchClient
            self._bitsearch = BitsearchClient()
        return self._bitsearch

    @property
    def tmdb(self):
        if self._tmdb is None:
            from resources.lib.tmdb import TMDBClient
            self._tmdb = TMDBClient()
        return self._tmdb

    @property
    def rt(self):
        if self._rt is None:
            from resources.lib.rottentomatoes import RottenTomatoesClient
            self._rt = RottenTomatoesClient()
        return self._rt

    @property
    def trailers(self):
        if self._trailers is None:
            from resources.lib.trailers import TrailerClient
            self._trailers = TrailerClient(cache=self.cache)
        return self._trailers

    @staticmethod
    def _format_display_title(title, original_title):
        return format_display_title(title, original_title)

    def dispatch(self, argv):
        self.base_url = argv[0] if len(argv) > 0 else "plugin://plugin.video.stremio4kodi/"
        try:
            self.handle = int(argv[1]) if len(argv) > 1 else -1
        except (TypeError, ValueError):
            self.handle = -1
        self.params = {}

        if len(argv) > 2 and argv[2]:
            self.params = {k: v[0] for k, v in parse_qs(argv[2].lstrip("?")).items()}

        action = self.params.get("action", "")
        log(f"Dispatch: {action}", level="debug")

        mod_path, func_name = _ROUTE_MAP.get(action, _ROUTE_MAP[""])
        try:
            mod = __import__(mod_path, fromlist=[func_name])
            handler = getattr(mod, func_name)
            handler(self)
        except Exception as e:
            log(f"Error [{action}]: {e}", level="error")
            log(traceback.format_exc(), level="error")
            ui.show_notification(sanitize_user_error(e), icon=xbmcgui.NOTIFICATION_ERROR)
            if action not in ("play", "play_trailer"):
                ui.end_directory(self.handle, succeeded=False)
