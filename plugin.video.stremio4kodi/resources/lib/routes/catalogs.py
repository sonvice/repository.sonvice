# -*- coding: utf-8 -*-
"""Catalog, TMDB, genre, season, episode, and streaming-platform routes."""
import json as jsonlib

from resources.lib import ui
from resources.lib.config import Config
from resources.lib.logger import log
from resources.lib.routes.common import render_item_list


def movies(router):
    if Config.tmdb_enabled():
        tmdb_movies(router)
    else:
        list_catalogs(router, "movie")


def series(router):
    if Config.tmdb_enabled():
        tmdb_series(router)
    else:
        list_catalogs(router, "series")


def tmdb_movies(router):
    items = [
        ("Tendencias (Hoy / Semana)", "trending", "DefaultRecentlyAddedMovies.png"),
        ("Lo mas popular", "popular", "DefaultMovies.png"),
        ("En cartelera (Estrenos Cine)", "now_playing", "DefaultMovies.png"),
        ("Mejor puntuadas", "top_rated", "DefaultMovies.png"),
        ("Top 100 Ultimos Anos", "top_100", "DefaultYear.png"),
        ("Categorias / Generos", "genres", "DefaultGenre.png"),
    ]
    for label, section, icon in items:
        action = "tmdb_genres" if section == "genres" else "tmdb_catalog"
        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action=action,
            base_url=router.base_url,
            icon=icon,
            media_type="movie",
            section=section,
        )

    ui.add_directory_item(
        handle=router.handle,
        label="Plataformas (Netflix, HBO, Disney+...)",
        action="platforms",
        base_url=router.base_url,
        icon="DefaultStudios.png",
        media_type="movie",
    )
    ui.add_directory_item(
        handle=router.handle,
        label="Colecciones y Sagas",
        action="catalog_list",
        base_url=router.base_url,
        icon="DefaultFolder.png",
        media_type="movie",
    )
    ui.end_directory(router.handle)


def tmdb_series(router):
    items = [
        ("Tendencias (Hoy / Semana)", "trending", "DefaultRecentlyAddedEpisodes.png"),
        ("Lo mas popular", "popular", "DefaultTVShows.png"),
        ("En emision / Al aire", "now_playing", "DefaultTVShows.png"),
        ("Mejor puntuadas", "top_rated", "DefaultTVShows.png"),
        ("Top 100 Ultimos Anos", "top_100", "DefaultYear.png"),
        ("Categorias / Generos", "genres", "DefaultGenre.png"),
    ]
    for label, section, icon in items:
        action = "tmdb_genres" if section == "genres" else "tmdb_catalog"
        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action=action,
            base_url=router.base_url,
            icon=icon,
            media_type="series",
            section=section,
        )

    ui.add_directory_item(
        handle=router.handle,
        label="Plataformas (Netflix, HBO, Disney+...)",
        action="platforms",
        base_url=router.base_url,
        icon="DefaultStudios.png",
        media_type="series",
    )
    ui.add_directory_item(
        handle=router.handle,
        label="Colecciones y Sagas",
        action="catalog_list",
        base_url=router.base_url,
        icon="DefaultFolder.png",
        media_type="series",
    )
    ui.end_directory(router.handle)


def tmdb_catalog(router):
    media_type = router.params.get("media_type", "movie")
    section = router.params.get("section", "popular")
    page = int(router.params.get("page", "1"))
    genre_id = router.params.get("genre_id", "")

    tmdb_media = "movie" if media_type == "movie" else "tv"
    items = []
    total_pages = 1

    try:
        if section == "trending":
            items, total_pages = router.tmdb.get_trending(tmdb_media, time_window="week", page=page)
        elif section == "popular":
            items, total_pages = router.tmdb.get_popular(tmdb_media, page=page)
        elif section == "now_playing":
            items, total_pages = router.tmdb.get_now_playing(tmdb_media, page=page)
        elif section == "top_rated":
            items, total_pages = router.tmdb.get_top_rated(tmdb_media, page=page)
        elif section == "top_100":
            items, total_pages = router.tmdb.get_top_100_recent(tmdb_media, page=page)
        elif section == "genre":
            items, total_pages = router.tmdb.discover_by_genre(tmdb_media, genre_id, page=page)
        else:
            items, total_pages = router.tmdb.get_popular(tmdb_media, page=page)
    except Exception as e:
        log(f"TMDB catalog error [{section}]: {e}", level="error")

    if not items:
        log("TMDB catalog empty or failed. Falling back to Stremio Cinemeta catalogs", level="info")
        cat_id = "imdbRating" if section in ("now_playing", "top_100", "top_rated") else "top"
        extra = f"skip={(page - 1) * 25}" if page > 1 else ""

        for addon_url in Config.stremio_addon_urls():
            try:
                c_items = router.stremio.get_catalog(addon_url, media_type, cat_id, extra)
                if c_items:
                    items.extend(c_items)
                    break
            except Exception as e:
                log(f"Fallback Stremio catalog error: {e}", level="debug")

    if not items:
        try:
            c_items = router.stremio.get_catalog("https://v3-cinemeta.strem.io", media_type, "top", "")
            if c_items:
                items.extend(c_items)
        except Exception as e:
            log(f"Direct Cinemeta fallback error: {e}", level="debug")

    if not items:
        ui.show_notification("No se encontraron elementos.")
        ui.end_directory(router.handle)
        return

    items = router.stremio.dedup_items(items) if hasattr(router.stremio, "dedup_items") else items
    render_item_list(router, items, media_type)

    if items and page < total_pages and page < 50:
        kwargs = {
            "handle": router.handle,
            "label": "[B]>> Siguiente pagina[/B]",
            "action": "tmdb_catalog",
            "base_url": router.base_url,
            "media_type": media_type,
            "section": section,
            "page": str(page + 1),
        }
        if genre_id:
            kwargs["genre_id"] = genre_id
        ui.add_directory_item(**kwargs)

    content = "movies" if media_type == "movie" else "tvshows"
    ui.end_directory(router.handle, content_type=content)


def tmdb_genres(router):
    media_type = router.params.get("media_type", "movie")
    tmdb_media = "movie" if media_type == "movie" else "tv"
    genres_list = []
    try:
        genres_list = router.tmdb.get_genres(tmdb_media)
    except Exception as e:
        log(f"TMDB genres error: {e}", level="error")

    if not genres_list:
        log("TMDB genres failed. Falling back to Stremio genres", level="info")
        for gname in router.stremio.get_genres(media_type):
            ui.add_directory_item(
                handle=router.handle,
                label=gname,
                action="genre_list",
                base_url=router.base_url,
                icon="DefaultGenre.png",
                media_type=media_type,
                genre=gname,
            )
        ui.end_directory(router.handle)
        return

    for g in genres_list:
        gid = str(g.get("id"))
        gname = g.get("name")
        ui.add_directory_item(
            handle=router.handle,
            label=gname,
            action="tmdb_catalog",
            base_url=router.base_url,
            icon="DefaultGenre.png",
            media_type=media_type,
            section="genre",
            genre_id=gid,
        )
    ui.end_directory(router.handle)


def tmdb_seasons(router):
    tmdb_id = router.params.get("tmdb_id", "")
    title = router.params.get("title", "")
    original_title = router.params.get("original_title", title)
    imdb_id = router.params.get("imdb_id", "")

    if not tmdb_id and imdb_id:
        if imdb_id.startswith("tmdb:"):
            tmdb_id = imdb_id.split("tmdb:")[1]
        elif imdb_id.startswith("tt"):
            try:
                found_id, _ = router.tmdb.find_by_imdb_id(imdb_id)
                if found_id:
                    tmdb_id = found_id
            except Exception as e:
                log(f"TMDB resolve error: {e}", level="debug")

    seasons_list = []
    show_info = None
    if tmdb_id:
        try:
            seasons_list, show_info = router.tmdb.get_tv_seasons(tmdb_id)
        except Exception as e:
            log(f"TMDB seasons error: {e}", level="error")

    if not seasons_list and imdb_id:
        log("TMDB seasons failed. Falling back to Stremio seasons", level="info")
        seasons(router)
        return

    if not seasons_list:
        ui.show_notification("No se pudieron cargar las temporadas.")
        ui.end_directory(router.handle)
        return

    if (not imdb_id or imdb_id.startswith("tmdb:")) and show_info:
        imdb_id = show_info.get("imdb_id", "")
    if (not imdb_id or imdb_id.startswith("tmdb:")) and tmdb_id:
        try:
            ext_id = router.tmdb.get_external_ids("tv", tmdb_id)
            if ext_id and ext_id.startswith("tt"):
                imdb_id = ext_id
        except Exception:
            pass

    for s in seasons_list:
        sn = s.get("season_number", 1)
        ep_count = s.get("episode_count", 0)
        s_name = s.get("name", f"Temporada {sn}")
        label = f"{s_name} ({ep_count} episodios)"
        poster_path = s.get("poster_path")
        poster = f"https://image.tmdb.org/t/p/w500{poster_path}" if poster_path else (show_info.get("poster", "") if show_info else "")

        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action="tmdb_episodes",
            base_url=router.base_url,
            icon="DefaultTVShows.png",
            poster=poster,
            fanart=show_info.get("background", "") if show_info else "",
            imdb_id=imdb_id,
            tmdb_id=tmdb_id,
            media_type="series",
            season=str(sn),
            title=title,
            original_title=original_title,
        )
    ui.end_directory(router.handle, content_type="seasons")


def tmdb_episodes(router):
    tmdb_id = router.params.get("tmdb_id", "")
    season = int(router.params.get("season", "1"))
    title = router.params.get("title", "")
    original_title = router.params.get("original_title", title)
    imdb_id = router.params.get("imdb_id", "")

    ep_list = []
    show_info = None
    if tmdb_id:
        try:
            ep_list, show_info = router.tmdb.get_tv_episodes(tmdb_id, season)
        except Exception as e:
            log(f"TMDB episodes error: {e}", level="error")

    if not ep_list and imdb_id:
        log("TMDB episodes failed. Falling back to Stremio episodes", level="info")
        episodes(router)
        return

    if not ep_list:
        ui.show_notification("No se encontraron episodios.")
        ui.end_directory(router.handle)
        return

    if (not imdb_id or imdb_id.startswith("tmdb:")) and show_info:
        imdb_id = show_info.get("imdb_id", "")
    if (not imdb_id or imdb_id.startswith("tmdb:")) and tmdb_id:
        try:
            ext_id = router.tmdb.get_external_ids("tv", tmdb_id)
            if ext_id and ext_id.startswith("tt"):
                imdb_id = ext_id
        except Exception:
            pass

    for ep in ep_list:
        ep_num = ep.get("episode", 1)
        ep_title = ep.get("title", f"Episodio {ep_num}")

        label = f"{ep_num}. {ep_title}"
        vote = ep.get("vote_average", 0)
        if vote:
            label += f" [COLOR yellow]({vote:.1f})[/COLOR]"

        ep_imdb_id = (
            f"{imdb_id}:{season}:{ep_num}"
            if (imdb_id and imdb_id.startswith("tt"))
            else (f"tmdb:{tmdb_id}:{season}:{ep_num}" if tmdb_id else "")
        )

        sub_url = ui.build_url(
            router.base_url,
            action="search_subtitles",
            imdb_id=ep_imdb_id or imdb_id,
            tmdb_id=tmdb_id,
            media_type="series",
            season=str(season),
            episode=str(ep_num),
            title=f"{title} S{season:02d}E{ep_num:02d}",
        )
        ep_ctx = [("Buscar Subtítulos (OpenSubtitles)", f"RunPlugin({sub_url})")]

        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action="streams",
            base_url=router.base_url,
            icon="DefaultTVShows.png",
            poster=ep.get("thumbnail", show_info.get("poster", "") if show_info else ""),
            fanart=show_info.get("background", "") if show_info else "",
            plot=ep.get("overview", ""),
            imdb_id=ep_imdb_id,
            tmdb_id=tmdb_id,
            media_type="series",
            title=f"{title} S{season:02d}E{ep_num:02d}",
            original_title=f"{original_title} S{season:02d}E{ep_num:02d}",
            series_imdb=imdb_id,
            season=str(season),
            episode=str(ep_num),
            context_menu=ep_ctx,
        )

    ui.end_directory(router.handle, content_type="episodes")


def list_catalogs(router, media_type):
    catalogs = router.stremio.get_catalogs_for_type(media_type)
    if not catalogs:
        ui.show_notification("No se encontraron catálogos. Revisa las URLs de addons.")
        ui.end_directory(router.handle)
        return
    for cat in catalogs:
        label = f"{cat['name']} ({cat['addon_name']})"
        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action="catalog",
            base_url=router.base_url,
            icon="DefaultMovies.png" if media_type == "movie" else "DefaultTVShows.png",
            media_type=media_type,
            addon_url=cat["addon_url"],
            catalog_id=cat["catalog_id"],
        )
    ui.end_directory(router.handle)


def catalog_list_route(router):
    media_type = router.params.get("media_type", "movie")
    list_catalogs(router, media_type)


def catalog(router):
    addon_url = router.params.get("addon_url", "")
    catalog_id = router.params.get("catalog_id", "")
    media_type = router.params.get("media_type", "movie")
    skip = int(router.params.get("skip", "0"))

    extra = f"skip={skip}" if skip > 0 else ""
    items = router.stremio.get_catalog(addon_url, media_type, catalog_id, extra)

    if not items:
        ui.show_notification("No se encontraron elementos.")
        ui.end_directory(router.handle)
        return

    items = router.stremio.dedup_items(items)
    render_item_list(router, items, media_type)

    per_page = Config.items_per_page()
    if len(items) >= per_page:
        ui.add_directory_item(
            handle=router.handle,
            label="[B]>> Siguiente pagina[/B]",
            action="catalog",
            base_url=router.base_url,
            media_type=media_type,
            addon_url=addon_url,
            catalog_id=catalog_id,
            skip=str(skip + per_page),
        )

    content = "movies" if media_type == "movie" else "tvshows"
    ui.end_directory(router.handle, content_type=content)


def genres(router):
    ui.add_directory_item(
        handle=router.handle,
        label="Generos de Peliculas",
        action="genre_list",
        base_url=router.base_url,
        media_type="movie",
        icon="DefaultMovies.png",
    )
    ui.add_directory_item(
        handle=router.handle,
        label="Generos de Series",
        action="genre_list",
        base_url=router.base_url,
        media_type="series",
        icon="DefaultTVShows.png",
    )
    ui.end_directory(router.handle)


def genre_list(router):
    media_type = router.params.get("media_type", "movie")
    genre = router.params.get("genre", "")

    if genre:
        items = router.stremio.get_catalog_by_genre(media_type, genre)
        if not items:
            ui.show_notification(f"Sin resultados para el género: {genre}")
            ui.end_directory(router.handle)
            return
        items = router.stremio.dedup_items(items)
        render_item_list(router, items, media_type)
        content = "movies" if media_type == "movie" else "tvshows"
        ui.end_directory(router.handle, content_type=content)
    else:
        for g in router.stremio.get_genres(media_type):
            ui.add_directory_item(
                handle=router.handle,
                label=g,
                action="genre_list",
                base_url=router.base_url,
                media_type=media_type,
                genre=g,
                icon="DefaultGenre.png",
            )
        ui.end_directory(router.handle)


def seasons(router):
    imdb_id = router.params.get("imdb_id", "")
    title = router.params.get("title", "")

    if Config.tmdb_enabled():
        try:
            tmdb_id = router.params.get("tmdb_id", "")
            if not tmdb_id and imdb_id:
                if imdb_id.startswith("tmdb:"):
                    tmdb_id = imdb_id.split("tmdb:")[1]
                elif imdb_id.startswith("tt"):
                    found_id, _ = router.tmdb.find_by_imdb_id(imdb_id)
                    if found_id:
                        tmdb_id = found_id
            if tmdb_id:
                router.params["tmdb_id"] = tmdb_id
                tmdb_seasons(router)
                return
        except Exception as e:
            log(f"Seasons fallback to TMDB error: {e}", level="debug")

    meta = router.stremio.get_meta("series", imdb_id)
    if not meta:
        ui.show_notification("No se pudo cargar la serie.")
        ui.end_directory(router.handle)
        return

    videos = meta.get("videos", [])
    dedup_videos = {}
    for v in videos:
        s_num = v.get("season", 0)
        ep_num = v.get("episode", 0)
        if s_num and (s_num, ep_num) not in dedup_videos:
            dedup_videos[(s_num, ep_num)] = v

    valid_videos = list(dedup_videos.values()) if dedup_videos else videos
    seasons_nums = sorted(set(v.get("season", 0) for v in valid_videos if v.get("season")))

    if not seasons_nums:
        router.params["season"] = "1"
        episodes(router)
        return

    for sn in seasons_nums:
        ec = sum(1 for v in valid_videos if v.get("season") == sn)
        label = f"Temporada {sn} ({ec} episodios)"
        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action="episodes",
            base_url=router.base_url,
            icon="DefaultTVShows.png",
            poster=meta.get("poster", ""),
            fanart=meta.get("background", ""),
            imdb_id=imdb_id,
            media_type="series",
            season=str(sn),
            title=title,
        )
    ui.end_directory(router.handle, content_type="seasons")


def episodes(router):
    imdb_id = router.params.get("imdb_id", "")
    season = int(router.params.get("season", "1"))
    title = router.params.get("title", "")

    meta = router.stremio.get_meta("series", imdb_id)
    if not meta:
        ui.show_notification("No se pudo cargar episodios.")
        ui.end_directory(router.handle)
        return

    ep_list = sorted(
        [v for v in meta.get("videos", []) if v.get("season") == season],
        key=lambda v: v.get("episode", 0),
    )

    if not ep_list:
        ui.show_notification("No hay episodios.")
        ui.end_directory(router.handle)
        return

    for ep in ep_list:
        ep_num = ep.get("episode", 0)
        ep_title = ep.get("title", ep.get("name", f"Episodio {ep_num}"))
        ep_id = ep.get("id", f"{imdb_id}:{season}:{ep_num}")

        resume_info = ""
        if Config.resume_enabled():
            r = router.cache.get_resume(ep_id)
            if r:
                resume_info = f" [COLOR yellow][{int(r['percent'])}%][/COLOR]"

        label = f"{ep_num}. {ep_title}{resume_info}"

        sub_url = ui.build_url(
            router.base_url,
            action="search_subtitles",
            imdb_id=ep_id or imdb_id,
            media_type="series",
            season=str(season),
            episode=str(ep_num),
            title=f"{title} S{season:02d}E{ep_num:02d}",
        )
        ep_ctx = [("Buscar Subtítulos (OpenSubtitles)", f"RunPlugin({sub_url})")]

        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action="streams",
            base_url=router.base_url,
            icon="DefaultTVShows.png",
            poster=ep.get("thumbnail", meta.get("poster", "")),
            fanart=meta.get("background", ""),
            plot=ep.get("overview", ""),
            imdb_id=ep_id,
            media_type="series",
            title=f"{title} S{season:02d}E{ep_num:02d}",
            series_imdb=imdb_id,
            season=str(season),
            episode=str(ep_num),
            context_menu=ep_ctx,
        )

    ui.end_directory(router.handle, content_type="episodes")


def platforms(router):
    try:
        plat_list = router.stremio.get_streaming_platforms()
        if not plat_list:
            ui.show_notification("No se pudieron cargar las plataformas.")
            ui.end_directory(router.handle)
            return

        for plat in plat_list:
            name = plat["name"]
            catalogs = plat["catalogs"]

            if len(catalogs) == 1:
                cat = catalogs[0]
                ui.add_directory_item(
                    handle=router.handle,
                    label=name,
                    action="platform_catalog",
                    base_url=router.base_url,
                    media_type=cat["type"],
                    catalog_id=cat["catalog_id"],
                    addon_url=cat["addon_url"],
                    icon="DefaultStudios.png",
                )
            else:
                catalogs_json = jsonlib.dumps(catalogs, separators=(",", ":"))
                ui.add_directory_item(
                    handle=router.handle,
                    label=name,
                    action="platform_type",
                    base_url=router.base_url,
                    platform_name=name,
                    catalogs_data=catalogs_json,
                    icon="DefaultStudios.png",
                )
        ui.end_directory(router.handle)
    except Exception as e:
        log(f"Platforms error: {e}", level="error")
        ui.show_notification("Error cargando plataformas.")
        ui.end_directory(router.handle)


def platform_type(router):
    try:
        platform_name = router.params.get("platform_name", "")
        catalogs_json = router.params.get("catalogs_data", "[]")
        catalogs = jsonlib.loads(catalogs_json)

        if not catalogs:
            ui.show_notification("No hay catalogos.")
            ui.end_directory(router.handle)
            return

        type_labels = {"movie": "Peliculas", "series": "Series"}
        for cat in catalogs:
            cat_type = cat.get("type", "movie")
            label = f"{platform_name} — {type_labels.get(cat_type, cat_type.title())}"
            ui.add_directory_item(
                handle=router.handle,
                label=label,
                action="platform_catalog",
                base_url=router.base_url,
                media_type=cat_type,
                catalog_id=cat["catalog_id"],
                addon_url=cat["addon_url"],
                icon="DefaultStudios.png",
            )
        ui.end_directory(router.handle)
    except Exception as e:
        log(f"Platform type error: {e}", level="error")
        ui.show_notification("Error cargando plataforma.")
        ui.end_directory(router.handle)


def platform_catalog(router):
    try:
        addon_url = router.params.get("addon_url", "")
        catalog_id = router.params.get("catalog_id", "")
        media_type = router.params.get("media_type", "movie")
        skip = int(router.params.get("skip", "0"))

        extra = f"skip={skip}" if skip > 0 else ""
        items = router.stremio.get_catalog(addon_url, media_type, catalog_id, extra)

        if not items:
            ui.show_notification("No se encontraron elementos.")
            ui.end_directory(router.handle)
            return

        items = router.stremio.dedup_items(items)
        render_item_list(router, items, media_type)

        per_page = Config.items_per_page()
        if len(items) >= 10:
            ui.add_directory_item(
                handle=router.handle,
                label="[B]>> Siguiente pagina[/B]",
                action="platform_catalog",
                base_url=router.base_url,
                media_type=media_type,
                addon_url=addon_url,
                catalog_id=catalog_id,
                skip=str(skip + per_page),
            )

        content = "movies" if media_type == "movie" else "tvshows"
        ui.end_directory(router.handle, content_type=content)
    except Exception as e:
        log(f"Platform catalog error: {e}", level="error")
        ui.show_notification("Error cargando catalogo.")
        ui.end_directory(router.handle)
