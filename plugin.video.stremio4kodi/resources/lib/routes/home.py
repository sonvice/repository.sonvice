# -*- coding: utf-8 -*-
"""Home, library, favorites, history, settings, QR setup, and widget routes."""
import xbmc
import xbmcplugin

from resources.lib import compat, ui
from resources.lib.config import Config
from resources.lib.logger import log
from resources.lib.routes.acestream import is_vpn_connected, is_vpn_supported
from resources.lib.routes.common import make_fav_context, render_item_list


def main_menu(router):
    try:
        from resources.lib.dependencies import check_engines_prompt
        check_engines_prompt()
    except Exception as e:
        log(f"Engines startup check notice: {e}", level="debug")

    items = [
        ("Seguir viendo", "continue_watching", "DefaultInProgressShows.png", True),
        ("Peliculas", "movies", "DefaultMovies.png", True),
        ("Series", "series", "DefaultTVShows.png", True),
        ("Buscar", "search", "DefaultAddonsSearch.png", True),
    ]

    try:
        if Config.acestream_enabled():
            items.append(("TV en Directo / Deportes", "acestream", "DefaultPVRTVChannels.png", True))
    except Exception:
        pass

    items.extend([
        ("Mi Biblioteca y Listas", "library_menu", "DefaultFavourites.png", True),
        ("Herramientas y Ajustes", "tools_menu", "DefaultAddonProgram.png", True),
    ])

    for label, action, icon, is_folder in items:
        is_playable = False if not is_folder else None
        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action=action,
            base_url=router.base_url,
            icon=icon,
            is_folder=is_folder,
            is_playable=is_playable,
        )
    ui.end_directory(router.handle, content_type="", cache_to_disc=False)


def library_menu(router):
    items = [
        ("Favoritos", "favorites", "DefaultFavourites.png", True),
        ("Historial", "history", "DefaultRecentlyAddedEpisodes.png", True),
        ("Generos", "genres", "DefaultGenre.png", True),
        ("Top 10 Semanal", "top_weekly", "DefaultYear.png", True),
        ("Estrenos Destacados en Espanol", "spanish_releases", "DefaultRecentlyAddedMovies.png", True),
        ("Trending Torrents", "trending", "DefaultNetwork.png", True),
        ("Home / Hub Clasico", "home_hub", "DefaultAddonProgram.png", True),
    ]

    try:
        if Config.streaming_catalogs_enabled():
            items.insert(2, ("Plataformas (Netflix, HBO, Disney+...)", "platforms", "DefaultStudios.png", True))
    except Exception:
        pass

    if Config.trakt_enabled():
        items.insert(2, ("Trakt", "trakt_menu", "DefaultAddonProgram.png", True))

    for label, action, icon, is_folder in items:
        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action=action,
            base_url=router.base_url,
            icon=icon,
            is_folder=is_folder,
        )
    ui.end_directory(router.handle, content_type="", cache_to_disc=False)


def tools_menu(router):
    items = [
        ("Gestor de Addons Stremio", "manage_stremio_addons", "DefaultAddonProgram.png", False),
        ("Configurar desde el Movil (QR)", "mobile_setup", "DefaultAddonProgram.png", False),
        ("Buscar desde el Movil (QR)", "search_qr", "DefaultAddonsSearch.png", False),
        ("Buscar en DHT (Torrents directos)", "dht_search", "DefaultNetwork.png", True),
        ("Pegar Magnet/Torrent", "manual_torrent", "DefaultNetwork.png", False),
        ("Gestor de Motores (Elementum / AceStream)", "manage_engines", "DefaultAddonProgram.png", True),
    ]

    if is_vpn_supported():
        vpn_on = is_vpn_connected()
        vpn_label = (
            "[COLOR lime]VPN Surfshark: CONECTADA (Paises Bajos)[/COLOR]"
            if vpn_on
            else "[COLOR red]VPN Surfshark: DESCONECTADA (Fibra Directa)[/COLOR]"
        )
        items.append((vpn_label, "vpn_toggle", "DefaultNetwork.png", True))

    items.extend([
        ("Limpiar cache", "clear_cache", "DefaultAddonProgram.png", False),
        ("Ajustes", "settings", "DefaultAddonProgram.png", False),
    ])

    for label, action, icon, is_folder in items:
        is_playable = False if not is_folder else None
        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action=action,
            base_url=router.base_url,
            icon=icon,
            is_folder=is_folder,
            is_playable=is_playable,
        )
    ui.end_directory(router.handle, content_type="", cache_to_disc=False)


def continue_watching(router):
    items = router.cache.get_continue_watching(limit=20)
    if not items:
        ui.show_notification("Nada en 'Seguir viendo'.")
        ui.end_directory(router.handle)
        return

    for item in items:
        pct = int(item["percent"])
        title = item["title"]
        label = f"{title} [COLOR yellow][{pct}%][/COLOR]"

        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action="streams",
            base_url=router.base_url,
            poster=item.get("poster", ""),
            imdb_id=item["content_id"],
            media_type=item["media_type"],
            title=title,
        )

    ui.end_directory(router.handle, content_type="videos")


def favorites(router):
    favs = router.cache.get_favorites()
    if not favs:
        ui.show_notification("No hay favoritos.")
        ui.end_directory(router.handle)
        return

    for fav in favs:
        imdb_id = fav["imdb_id"]
        mt = fav["media_type"]
        title = fav["title"]
        year = fav.get("year", "")
        poster = fav.get("poster", "")
        label = f"{title} ({year})" if year else title

        tmdb_id = ""
        if imdb_id.startswith("tmdb:"):
            tmdb_id = imdb_id.split("tmdb:")[1]
            try:
                ext_id = router.tmdb.get_external_ids("tv" if mt == "series" else "movie", tmdb_id)
                if ext_id and ext_id.startswith("tt"):
                    imdb_id = ext_id
            except Exception as e:
                log(f"TMDB favorite resolve error: {e}", level="debug")
        elif imdb_id.startswith("tt") and Config.tmdb_enabled():
            try:
                found_id, _ = router.tmdb.find_by_imdb_id(imdb_id)
                if found_id:
                    tmdb_id = found_id
            except Exception as e:
                log(f"TMDB favorite resolve error: {e}", level="debug")

        if mt == "series":
            click = "tmdb_seasons" if (tmdb_id or Config.tmdb_enabled()) else "seasons"
        else:
            click = "streams"

        ctx_url = ui.build_url(
            router.base_url,
            action="toggle_favorite",
            imdb_id=imdb_id,
            media_type=mt,
            title=title,
            year=year,
            poster=poster,
        )
        ctx = [("Quitar de Favoritos", f"RunPlugin({ctx_url})")]

        if mt == "movie":
            sub_url = ui.build_url(
                router.base_url,
                action="search_subtitles",
                imdb_id=imdb_id,
                tmdb_id=tmdb_id,
                media_type=mt,
                title=title,
            )
            ctx.append(("Buscar Subtítulos (OpenSubtitles)", f"RunPlugin({sub_url})"))

        kwargs = {
            "handle": router.handle,
            "label": label,
            "action": click,
            "base_url": router.base_url,
            "poster": poster,
            "year": year,
            "imdb_id": imdb_id,
            "media_type": mt,
            "context_menu": ctx,
            "title": title,
        }
        if tmdb_id:
            kwargs["tmdb_id"] = tmdb_id

        ui.add_directory_item(**kwargs)

    ui.end_directory(router.handle, content_type="videos")


def toggle_favorite(router):
    imdb_id = router.params.get("imdb_id", "")
    mt = router.params.get("media_type", "movie")
    title = router.params.get("title", "")
    year = router.params.get("year", "")
    poster = router.params.get("poster", "")

    if router.cache.is_favorite(imdb_id):
        router.cache.remove_favorite(imdb_id)
        ui.show_notification(f"Eliminado: {title}")
    else:
        router.cache.add_favorite(imdb_id, mt, title, year, poster)
        ui.show_notification(f"Agregado: {title}")
    xbmc.executebuiltin("Container.Refresh")


def history(router):
    items = router.cache.get_history(limit=50)
    if not items:
        ui.show_notification("No hay historial.")
        ui.end_directory(router.handle)
        return

    for item in items:
        label = item["title"]
        click = "streams" if item["media_type"] == "movie" else "seasons"
        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action=click,
            base_url=router.base_url,
            poster=item.get("poster", ""),
            imdb_id=item["imdb_id"],
            media_type=item["media_type"],
            title=item["title"],
        )

    ui.add_directory_item(
        handle=router.handle,
        label="[COLOR red]Borrar historial[/COLOR]",
        action="clear_history",
        base_url=router.base_url,
    )
    ui.end_directory(router.handle, content_type="videos")


def clear_cache(router):
    router.cache.clear_all()
    ui.show_notification("Cache limpiada!")
    try:
        xbmcplugin.endOfDirectory(router.handle, succeeded=True)
    except Exception:
        pass


def clear_history(router):
    router.cache.clear_history()
    ui.show_notification("Historial borrado!")
    xbmc.executebuiltin("Container.Refresh")


def settings(router):
    xbmcplugin.endOfDirectory(router.handle, succeeded=False)
    compat.wait_for_abort(0.1)
    compat.ADDON.openSettings()


def mobile_setup_route(router):
    if xbmcplugin and router.handle is not None and router.handle >= 0:
        try:
            xbmcplugin.endOfDirectory(router.handle, succeeded=False)
        except Exception:
            pass
    from resources.lib.websetup.dialog import show_mobile_setup
    show_mobile_setup()


def home_hub(router):
    items = [
        ("Seguir Viendo (En progreso)", "continue_watching", "DefaultInProgressShows.png", {}),
        ("Tendencias de Hoy (Peliculas)", "tmdb_catalog", "DefaultRecentlyAddedMovies.png", {"section": "trending", "media_type": "movie"}),
        ("Series Mas Populares", "tmdb_catalog", "DefaultRecentlyAddedEpisodes.png", {"section": "popular", "media_type": "series"}),
        ("Estrenos Destacados en Espanol", "spanish_releases", "DefaultMovies.png", {}),
        ("Plataformas de Streaming (Netflix, Disney+, HBO...)", "platforms", "DefaultStudios.png", {}),
        ("Top 10 Semanal", "top_weekly", "DefaultYear.png", {}),
        ("Buscador Universal", "dht_search", "DefaultAddonsSearch.png", {}),
        ("Configurar desde el Movil (QR)", "mobile_setup", "DefaultAddonProgram.png", {"is_folder": False, "is_playable": False}),
        ("Ajustes y Motores de Reproduccion", "settings", "DefaultAddonProgram.png", {"is_folder": False, "is_playable": False}),
    ]

    for label, action, icon, extra in items:
        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action=action,
            base_url=router.base_url,
            icon=icon,
            **extra,
        )
    ui.end_directory(router.handle, content_type="", cache_to_disc=False)


def spanish_releases(router):
    try:
        items, _ = router.tmdb.get_trending("movie", time_window="week", page=1)
        if not items:
            ui.show_notification("No se encontraron estrenos.")
            ui.end_directory(router.handle)
            return

        spanish_items = []
        for item in items[:25]:
            item_copy = dict(item)
            item_copy["_audio_badge"] = "[COLOR lime][Audio ES][/COLOR]"
            spanish_items.append(item_copy)

        render_item_list(router, spanish_items, "movie")
        ui.end_directory(router.handle, content_type="movies")
    except Exception as e:
        log(f"Spanish releases error: {e}", level="error")
        ui.show_notification("Error cargando estrenos.")
        ui.end_directory(router.handle)


def top_weekly(router):
    try:
        items, _ = router.tmdb.get_popular("movie", page=1)
        if not items:
            ui.show_notification("No se encontro informacion del Top.")
            ui.end_directory(router.handle)
            return

        top10 = []
        for idx, item in enumerate(items[:10], 1):
            item_copy = dict(item)
            item_copy["_audio_badge"] = f"[COLOR cyan]#{idx:02d}[/COLOR]"
            top10.append(item_copy)

        render_item_list(router, top10, "movie")
        ui.end_directory(router.handle, content_type="movies")
    except Exception as e:
        log(f"Top weekly error: {e}", level="error")
        ui.show_notification("Error cargando Top Semanal.")
        ui.end_directory(router.handle)


def widget_continue(router):
    continue_watching(router)


def widget_trending_movies(router):
    try:
        items, _ = router.tmdb.get_trending("movie", time_window="day", page=1)
        render_item_list(router, items[:20], "movie")
        ui.end_directory(router.handle, content_type="movies")
    except Exception as e:
        log(f"Widget trending movies error: {e}", level="error")
        ui.end_directory(router.handle, content_type="movies")


def widget_trending_shows(router):
    try:
        items, _ = router.tmdb.get_trending("tv", time_window="day", page=1)
        render_item_list(router, items[:20], "series")
        ui.end_directory(router.handle, content_type="tvshows")
    except Exception as e:
        log(f"Widget trending shows error: {e}", level="error")
        ui.end_directory(router.handle, content_type="tvshows")


def widget_spanish(router):
    spanish_releases(router)


def widget_platforms(router):
    from resources.lib.routes.catalogs import platforms
    platforms(router)
