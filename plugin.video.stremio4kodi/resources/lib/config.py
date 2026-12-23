# -*- coding: utf-8 -*-
"""
Config — Centralized settings access.

Delegates to resources.lib.compat.ADDON (AddonProxy) so changes made from
WebSetup QR, Kodi Settings, or background services are immediately visible
without stale per-interpreter Addon() caches.
"""
import os
import re

from resources.lib import compat

# Kept for backwards compatibility; prefer compat.ADDON directly.
ADDON = compat.ADDON


class _LazyPathMeta(type):
    @property
    def ADDON_ID(cls):
        return compat.get_addon_id()

    @property
    def ADDON_PATH(cls):
        return compat.addon_path()

    @property
    def DATA_PATH(cls):
        return compat.addon_profile_dir()


class Config(metaclass=_LazyPathMeta):
    DEFAULT_ADDON_URLS = [
        "https://v3-cinemeta.strem.io",
        "https://94c8cb9f702d-tmdb-addon.baby-beamup.club",
        "https://torrentio.strem.fun",
        "https://peerflix.mov",
        "https://mediafusion.elfhosted.com",
    ]

    # Legacy dead public endpoints automatically pruned from saved settings
    DEAD_ADDON_HOSTS = ("cometa.stremx.net",)

    # ── Stremio ────────────────────────────────────────────
    @staticmethod
    def comet_custom_manifest():
        return compat.setting_str("comet_custom_manifest", "").strip()

    @staticmethod
    def disabled_stremio_addons():
        raw = compat.setting_str("disabled_stremio_addons", "")
        if not raw:
            return set()
        return {u.strip().rstrip("/") for u in raw.split(";;") if u.strip()}

    @staticmethod
    def stremio_addon_urls_all():
        """Return ordered configured Stremio addon URLs including temporarily disabled ones."""
        custom_comet = Config.comet_custom_manifest()

        raw = compat.setting_str("stremio_addons", "")
        if ";;" in raw:
            urls = [u.strip().rstrip("/") for u in raw.split(";;") if u.strip()]
        elif raw:
            parts = re.split(r"\|(?=https?://)", raw)
            urls = [u.strip().rstrip("/") for u in parts if u.strip()]
        else:
            urls = list(Config.DEFAULT_ADDON_URLS)

        urls = [
            u for u in urls
            if not any(dead in u.lower() for dead in Config.DEAD_ADDON_HOSTS)
        ]

        if custom_comet and not any(dead in custom_comet.lower() for dead in Config.DEAD_ADDON_HOSTS):
            norm_comet = custom_comet.rstrip("/")
            if norm_comet not in urls:
                urls.insert(0, norm_comet)

        return urls

    @staticmethod
    def stremio_addon_urls():
        """Return ordered active Stremio addon URLs (excluding disabled ones)."""
        disabled = Config.disabled_stremio_addons()
        urls = Config.stremio_addon_urls_all()
        if not disabled:
            return urls
        return [u for u in urls if u.rstrip("/") not in disabled]

    @staticmethod
    def elementum_auto_config():
        return compat.setting_bool("elementum_auto_config", True)

    @staticmethod
    def stremio_timeout():
        return compat.setting_int("stremio_timeout", 10, minimum=1, maximum=60)

    @staticmethod
    def stremio_parallel():
        return compat.setting_bool("stremio_parallel", True)

    # ── Torznab (Jackett & Prowlarr) ────────────────────────
    @staticmethod
    def torznab_enabled():
        return compat.setting_bool("torznab_enabled", False)

    @staticmethod
    def torznab_url():
        return compat.setting_str("torznab_url", "")

    @staticmethod
    def torznab_apikey():
        return compat.setting_str("torznab_apikey", "")

    # ── Torrents ───────────────────────────────────────────
    @staticmethod
    def torrent_engine():
        return compat.setting_str("torrent_engine", "Integrado")

    @staticmethod
    def embedded_engine_url():
        raw = compat.setting_str("embedded_engine_url", "http://127.0.0.1:11470").strip()
        return raw.rstrip("/") or "http://127.0.0.1:11470"

    @staticmethod
    def embedded_cache_mb():
        return compat.setting_int("embedded_cache_mb", 48, minimum=16, maximum=512)

    @staticmethod
    def embedded_engine_dirs():
        profile_dir = compat.addon_profile_dir()
        cache_root = os.path.join(compat.translate_path("special://temp"), "stremio4kodi_engine")
        return profile_dir, cache_root

    @staticmethod
    def torrserver_host():
        raw = compat.setting_str("torrserver_host", "127.0.0.1")
        cleaned = raw.strip().replace("http://", "").replace("https://", "").rstrip("/")
        if ":" in cleaned:
            return cleaned.split(":")[0].strip() or "127.0.0.1"
        return cleaned or "127.0.0.1"

    @staticmethod
    def torrserver_port():
        raw_host = compat.setting_str("torrserver_host", "")
        if ":" in raw_host:
            parts = raw_host.strip().replace("http://", "").replace("https://", "").rstrip("/").split(":")
            if len(parts) > 1 and parts[1].isdigit():
                return parts[1].strip()
        raw = compat.setting_str("torrserver_port", "8090")
        return raw.strip() or "8090"

    @staticmethod
    def torrserver_auth():
        return compat.setting_bool("torrserver_auth", False)

    @staticmethod
    def torrserver_user():
        return compat.setting_str("torrserver_user", "")

    @staticmethod
    def torrserver_pass():
        return compat.setting_str("torrserver_pass", "")

    @staticmethod
    def elementum_auto_heal():
        return compat.setting_bool("elementum_auto_heal", True)

    @staticmethod
    def torrent_preflight_check():
        return compat.setting_bool("torrent_preflight_check", True)

    @staticmethod
    def torrent_sort():
        return compat.setting_str("torrent_sort", "Seeds")

    @staticmethod
    def torrent_quality():
        return compat.setting_str("torrent_quality", "1080p")

    @staticmethod
    def torrent_autoplay():
        return compat.setting_bool("torrent_autoplay", False)

    @staticmethod
    def pack_select_mode():
        return "Reproducir episodio actual"

    # ── Debrid Providers (Multi-Debrid) ───────────────────
    @staticmethod
    def rd_enabled():
        return compat.setting_bool("rd_enabled", False)

    @staticmethod
    def rd_apikey():
        return compat.setting_str("rd_apikey", "")

    @staticmethod
    def alldebrid_enabled():
        return compat.setting_bool("alldebrid_enabled", False)

    @staticmethod
    def alldebrid_apikey():
        return compat.setting_str("alldebrid_apikey", "")

    @staticmethod
    def premiumize_enabled():
        return compat.setting_bool("premiumize_enabled", False)

    @staticmethod
    def premiumize_apikey():
        return compat.setting_str("premiumize_apikey", "")

    @staticmethod
    def torbox_enabled():
        return compat.setting_bool("torbox_enabled", False)

    @staticmethod
    def torbox_apikey():
        return compat.setting_str("torbox_apikey", "")

    @staticmethod
    def debridlink_enabled():
        return compat.setting_bool("debridlink_enabled", False)

    @staticmethod
    def debridlink_apikey():
        return compat.setting_str("debridlink_apikey", "")

    @staticmethod
    def rd_priority():
        return compat.setting_bool("rd_priority", True)

    @staticmethod
    def strict_debrid():
        return compat.setting_bool("strict_debrid", False)

    @staticmethod
    def debrid_configured():
        return (
            (Config.rd_enabled() and bool(Config.rd_apikey()))
            or (Config.alldebrid_enabled() and bool(Config.alldebrid_apikey()))
            or (Config.premiumize_enabled() and bool(Config.premiumize_apikey()))
            or (Config.torbox_enabled() and bool(Config.torbox_apikey()))
            or (Config.debridlink_enabled() and bool(Config.debridlink_apikey()))
        )

    # ── Trakt ──────────────────────────────────────────────
    @staticmethod
    def trakt_enabled():
        return compat.setting_bool("trakt_enabled", False)

    @staticmethod
    def trakt_clientid():
        return compat.setting_str("trakt_clientid", "")

    @staticmethod
    def trakt_token():
        return compat.setting_str("trakt_token", "")

    @staticmethod
    def trakt_sync_watched():
        return compat.setting_bool("trakt_sync_watched", True)

    # ── Stream Languages & Preferences ─────────────────────
    SUPPORTED_PRIORITY_LANGS = ("vo", "es", "en", "fr", "pt", "de", "it", "hi", "zh")

    @staticmethod
    def spanish_boost():
        return compat.setting_bool("spanish_boost", True)

    @staticmethod
    def spanish_filter_mode():
        return compat.setting_str("spanish_filter_mode", "boost")

    @staticmethod
    def spanish_variant():
        return compat.setting_str("spanish_variant", "all")

    @staticmethod
    def priority_lang_1():
        return compat.setting_str("priority_lang_1", "es").strip().lower()

    @staticmethod
    def priority_lang_2():
        return compat.setting_str("priority_lang_2", "none").strip().lower()

    @staticmethod
    def priority_lang_3():
        return compat.setting_str("priority_lang_3", "none").strip().lower()

    @staticmethod
    def priority_languages():
        """Ordered ISO language codes to prioritize in stream results without hiding others."""
        if Config.spanish_filter_mode() == "off":
            return []
        langs = []
        primary = Config.priority_lang_1()
        for slot, code in enumerate((primary, Config.priority_lang_2(), Config.priority_lang_3())):
            if not code or code == "none":
                continue
            if slot == 0 and code == "es" and not Config.spanish_boost():
                continue
            if code in Config.SUPPORTED_PRIORITY_LANGS and code not in langs:
                langs.append(code)
        return langs

    # ── Subtitles ──────────────────────────────────────────
    @staticmethod
    def subs_enabled():
        return compat.setting_bool("subs_enabled", True)

    @staticmethod
    def subs_auto_search():
        return compat.setting_bool("subs_auto_search_v2", False)

    @staticmethod
    def subs_auto_download():
        return compat.setting_bool("subs_auto_download", True)

    @staticmethod
    def subs_dual_enabled():
        return compat.setting_bool("subs_dual_enabled", False)

    @staticmethod
    def subs_learning_lang():
        val = compat.setting_str("subs_learning_lang", "en").strip().lower()
        return "" if val in ("", "none") else val

    @staticmethod
    def subs_language():
        return compat.setting_str("subs_language", "es").strip().lower() or "es"

    @staticmethod
    def subs_fallback_url():
        return compat.setting_str("subs_fallback_url", "https://subhero.onrender.com").strip()

    # ── Playback ───────────────────────────────────────────
    @staticmethod
    def skip_intro_mode():
        val = compat.setting_str("skip_intro_mode", "Auto").strip()
        return val if val in ("Auto", "Preguntar", "Desactivado") else "Auto"

    @staticmethod
    def skip_recap_enabled():
        return compat.setting_bool("skip_recap_enabled", True)

    @staticmethod
    def auto_next_episode():
        return compat.setting_bool("auto_next_episode", False)

    @staticmethod
    def auto_next_percent():
        return compat.setting_int("auto_next_percent", 90, minimum=50, maximum=99)

    @staticmethod
    def resume_enabled():
        return compat.setting_bool("resume_enabled", True)

    @staticmethod
    def reopen_streams_on_cancel():
        return compat.setting_bool("reopen_streams_on_cancel", True)

    @staticmethod
    def stall_recovery_dialog():
        return False

    # ── Descargas en Reproducción (Avanzado) ───────────────
    @staticmethod
    def download_playback_enabled():
        return compat.setting_bool("download_playback_enabled", False)

    @staticmethod
    def download_playback_path():
        return compat.setting_str("download_playback_path", "").strip()

    @staticmethod
    def download_playback_keep():
        return compat.setting_bool("download_playback_keep", True)

    @staticmethod
    def download_direct_streams():
        return compat.setting_bool("download_direct_streams", False)

    # ── Cache ──────────────────────────────────────────────
    @staticmethod
    def cache_enabled():
        return compat.setting_bool("cache_enabled", True)

    @staticmethod
    def cache_ttl_seconds():
        return compat.setting_int("cache_ttl", 6, minimum=1, maximum=168) * 3600

    # ── General ────────────────────────────────────────────
    @staticmethod
    def language():
        return compat.setting_str("language", "en")

    @staticmethod
    def items_per_page():
        return compat.setting_int("items_per_page", 25, minimum=5, maximum=200)

    @staticmethod
    def log_level():
        return compat.setting_str("log_level", "Info").lower()

    @staticmethod
    def db_path():
        return os.path.join(compat.addon_profile_dir(), "stremio4kodi.db")

    # ── Streaming Catalogs, Subs addon ─────────────────────
    @staticmethod
    def streaming_catalogs_enabled():
        return compat.setting_bool("streaming_catalogs_enabled", True)

    @staticmethod
    def streaming_catalogs_url():
        val = compat.setting_str(
            "streaming_catalogs_url",
            "https://7a82163c306e-stremio-netflix-catalog-addon.baby-beamup.club",
        )
        return val.rstrip("/")

    @staticmethod
    def subs_enabled():
        return compat.setting_bool("subs_enabled", True)

    @staticmethod
    def subs_addon_url():
        val = compat.setting_str("subs_addon_url", "https://opensubtitles-v3.strem.io")
        return val.rstrip("/")

    # ── AceStream ──────────────────────────────────────────
    @staticmethod
    def acestream_enabled():
        return compat.setting_bool("acestream_enabled", True)

    @staticmethod
    def acestream_urls():
        raw = compat.setting_str("acestream_urls", "")
        if not raw.strip():
            return [
                "https://ipfs.io/ipns/k51qzi5uqu5di462t7j4vu4akwfhvtjhy88qbupktvoacqfqe9uforjvhyi4wr/hashes.json"
            ]
        return [u.strip() for u in raw.split(";;") if u.strip()]

    @staticmethod
    def acestream_engine():
        return compat.setting_str("acestream_engine", "Auto")

    @staticmethod
    def acestream_engine_host():
        val = compat.setting_str("acestream_host", "127.0.0.1").strip()
        return val or "127.0.0.1"

    acestream_host = acestream_engine_host

    @staticmethod
    def acestream_engine_port():
        return compat.setting_int("acestream_port", 6878, minimum=1, maximum=65535)

    acestream_port = acestream_engine_port

    @staticmethod
    def acestream_cache_ttl():
        return compat.setting_int("acestream_cache_ttl", 30, minimum=1, maximum=1440) * 60

    @staticmethod
    def acestream_check_health():
        return compat.setting_bool("acestream_check_health", True)

    # ── Backward compatibility ──
    @staticmethod
    def livetv_enabled():
        return Config.acestream_enabled()

    @staticmethod
    def livetv_url():
        return ""

    # ── TMDB Integration ───────────────────────────────────
    @staticmethod
    def tmdb_enabled():
        return compat.setting_bool("tmdb_enabled", True)

    @staticmethod
    def tmdb_apikey():
        return compat.setting_str("tmdb_apikey", "")

    # ── Rotten Tomatoes & Ratings Integration ──────────────
    @staticmethod
    def rt_enabled():
        return compat.setting_bool("rt_enabled", True)

    @staticmethod
    def rt_show_consensus():
        return compat.setting_bool("rt_show_consensus", True)
