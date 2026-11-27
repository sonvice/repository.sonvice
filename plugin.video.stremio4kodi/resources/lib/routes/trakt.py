# -*- coding: utf-8 -*-
"""Trakt.tv menu, auth, watchlist, recommendations, and trending routes."""
import xbmc
import xbmcplugin

from resources.lib import compat, ui
from resources.lib.routes.common import make_fav_context


def trakt_menu(router):
    items = [
        ("Mi Watchlist - Peliculas", "trakt_watchlist", "movie"),
        ("Mi Watchlist - Series", "trakt_watchlist", "series"),
        ("Recomendaciones", "trakt_recommendations", ""),
        ("Trending - Peliculas", "trakt_trending", "movie"),
        ("Trending - Series", "trakt_trending", "series"),
        ("Autorizar Trakt...", "trakt_auth", ""),
    ]
    for label, action, mt in items:
        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action=action,
            base_url=router.base_url,
            media_type=mt,
        )
    ui.end_directory(router.handle)


def trakt_auth(router):
    xbmcplugin.endOfDirectory(router.handle, succeeded=False)
    compat.wait_for_abort(0.2)
    router.trakt.device_auth()


def trakt_watchlist(router):
    mt = router.params.get("media_type", "movie")
    api_type = "movies" if mt == "movie" else "shows"
    items = router.trakt.get_watchlist(api_type)
    if not items:
        ui.show_notification("Watchlist vacia.")
        ui.end_directory(router.handle)
        return
    render_trakt_items(router, items)
    ui.end_directory(router.handle, content_type="videos")


def trakt_recommendations(router):
    movies = router.trakt.get_recommendations("movies", limit=15)
    shows = router.trakt.get_recommendations("shows", limit=15)
    items = movies + shows
    if not items:
        ui.show_notification("No hay recomendaciones.")
        ui.end_directory(router.handle)
        return
    render_trakt_items(router, items)
    ui.end_directory(router.handle, content_type="videos")


def trakt_trending(router):
    mt = router.params.get("media_type", "movie")
    api_type = "movies" if mt == "movie" else "shows"
    items = router.trakt.get_trending(api_type, limit=25)
    if not items:
        ui.show_notification("No trending data.")
        ui.end_directory(router.handle)
        return
    render_trakt_items(router, items)
    ui.end_directory(router.handle, content_type="videos")


def trakt_add(router):
    imdb_id = router.params.get("imdb_id", "")
    mt = router.params.get("media_type", "movie")
    router.trakt.add_to_watchlist(imdb_id, mt)
    ui.show_notification("Agregado a Trakt Watchlist")


def trakt_remove(router):
    imdb_id = router.params.get("imdb_id", "")
    mt = router.params.get("media_type", "movie")
    router.trakt.remove_from_watchlist(imdb_id, mt)
    ui.show_notification("Eliminado de Trakt Watchlist")
    xbmc.executebuiltin("Container.Refresh")


def render_trakt_items(router, items):
    for item in items:
        imdb_id = item.get("imdb_id", "")
        mt = item.get("media_type", "movie")
        title = item.get("title", "Unknown")
        year = item.get("year", "")

        poster = ""
        meta = router.stremio.get_meta(mt, imdb_id) if imdb_id else None
        if meta:
            poster = meta.get("poster", "")
            title = meta.get("name", title)

        tag = "[PELICULA]" if mt == "movie" else "[SERIE]"
        label = f"{tag} {title} ({year})" if year else f"{tag} {title}"
        click = "streams" if mt == "movie" else "seasons"

        ctx = make_fav_context(router, imdb_id, mt, title, year, poster)
        trakt_ctx_url = ui.build_url(
            router.base_url,
            action="trakt_remove",
            imdb_id=imdb_id,
            media_type=mt,
        )
        ctx.append(("Quitar de Trakt Watchlist", f"RunPlugin({trakt_ctx_url})"))

        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action=click,
            base_url=router.base_url,
            poster=poster,
            year=year,
            imdb_id=imdb_id,
            media_type=mt,
            context_menu=ctx,
            title=title,
        )
