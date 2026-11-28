# -*- coding: utf-8 -*-
"""Streams, playback, DHT search, trending torrents, universal search, and subtitles routes."""
import os
import re

import xbmc
import xbmcgui
import xbmcplugin

from resources.lib import compat, ui
from resources.lib.config import Config
from resources.lib.logger import log
from resources.lib.routes.common import (
    format_dht_stream_labels,
    launch_dht_stream,
    launch_stream,
    make_fav_context,
)
from resources.lib.textutil import clean_text, sanitize_user_error
from resources.lib.ui_async import CANCELLED, ProgressReporter, run_cancellable


def filter_stream_list(stream_list, only_spanish=False, only_debrid=False):
    """Filter formatted stream dicts by Spanish audio/VOSE or cached Debrid status."""
    from resources.lib.rtn import RTN

    filtered = list(stream_list or [])
    if only_spanish:
        es_langs = {"CAST", "LAT", "DUAL", "MULTI", "VOSE"}
        filtered = [s for s in filtered if RTN.parse(dict(s)).get("language") in es_langs]
    if only_debrid:
        filtered = [s for s in filtered if bool(s.get("_debrid_cached") or s.get("_debrid_provider"))]
    return filtered


def format_stream_label(stream):
    """Build a normalized, emoji-free Kodi selection label for a single stream."""
    from resources.lib.rtn import RTN

    file_idx = stream.get("fileIdx")
    file_target = ""
    stream_title = stream.get("title", "") or stream.get("name", "Unknown")
    lines = [line.strip() for line in str(stream_title).split("\n") if line.strip()]
    line1 = lines[0][:50] if lines else ""

    if file_idx is not None and len(lines) > 1 and not lines[1].startswith(("\U0001f464", "\U0001f4be", "\U0001f4f9")):
        matched_file = lines[1]
        ep_match = re.search(r"(S\d{1,2}E\d{1,2}|E\d{1,2})", matched_file, re.I)
        ep_tag = f"[{ep_match.group(1).upper()}]" if ep_match else "[PACK]"
        clean_file = re.sub(r"\.(mkv|mp4|avi)$", "", matched_file, flags=re.I)
        clean_file = clean_file.split("/")[-1]
        file_target = f"{ep_tag} {line1[:30]} -> {clean_file[:35]}"

    return clean_text(RTN.format_label(stream, file_target=file_target))


def _releases_to_stream_dicts(releases):
    streams_list = []
    for rel in releases:
        s_dict = dict(rel.extra.get("raw") or {})
        s_dict["title"] = rel.title
        s_dict["name"] = rel.source_name
        s_dict["infoHash"] = rel.info_hash
        s_dict["fileIdx"] = rel.file_idx
        s_dict["url"] = rel.url
        s_dict["_display_title"] = rel.display_title
        s_dict["_quality"] = rel.quality
        s_dict["_variant"] = rel.variant
        s_dict["_debrid_cached"] = rel.is_debrid_cached
        s_dict["_debrid_provider"] = rel.debrid_provider
        s_dict["seeds"] = rel.seeds
        s_dict["_seeds"] = rel.seeds
        s_dict["size"] = rel.size_formatted
        s_dict["_size"] = rel.size_formatted
        streams_list.append(s_dict)
    return streams_list


def streams(router):
    imdb_id = router.params.get("imdb_id", "")
    tmdb_id = router.params.get("tmdb_id", "")
    media_type = router.params.get("media_type", "movie")
    title = router.params.get("title", "")
    original_title = router.params.get("original_title", "") or title

    season = router.params.get("season")
    episode = router.params.get("episode")

    if not tmdb_id and imdb_id and imdb_id.startswith("tmdb:"):
        parts = imdb_id.split(":")
        if len(parts) >= 2:
            tmdb_id = parts[1]
        if len(parts) >= 4 and not season and not episode:
            season = parts[2]
            episode = parts[3]

    if not imdb_id or imdb_id.startswith("tmdb:"):
        if tmdb_id:
            try:
                tmdb_media = "movie" if media_type == "movie" else "tv"
                resolved_tt = router.tmdb.get_external_ids(tmdb_media, tmdb_id)
                if resolved_tt and resolved_tt.startswith("tt"):
                    imdb_id = f"{resolved_tt}:{season}:{episode}" if (media_type == "series" and season and episode) else resolved_tt
            except Exception as e:
                log(f"Error resolving external ID in streams: {e}", level="error")
    elif media_type == "series" and season and episode and ":" not in imdb_id:
        imdb_id = f"{imdb_id}:{season}:{episode}"

    if tmdb_id:
        try:
            if not original_title or original_title == title:
                item_details, _ = router.tmdb.get_details("movie" if media_type == "movie" else "tv", tmdb_id)
                if item_details:
                    orig = item_details.get("original_title") or item_details.get("title")
                    if orig:
                        original_title = f"{orig} S{int(season):02d}E{int(episode):02d}" if (media_type == "series" and season and episode) else orig
        except Exception as e:
            log(f"Error resolving TMDB details in streams: {e}", level="error")

    refresh = router.params.get("refresh") == "true"
    cache_key = f"streams_v2_{imdb_id}_{media_type}"
    lock_key = f"searching_{cache_key}"

    stream_list = None
    if not refresh:
        stream_list = router.cache.get(cache_key)
        if not stream_list and router.cache.get(lock_key):
            for _ in range(12):
                if compat.wait_for_abort(0.5):
                    ui.end_directory(router.handle, succeeded=False)
                    return
                stream_list = router.cache.get(cache_key)
                if stream_list:
                    break

        if stream_list:
            log(f"Using cached streams for {imdb_id} ({len(stream_list)} items)", level="info")

    if not stream_list:
        router.cache.set(lock_key, True, ttl=25)
        try:
            from resources.lib.mediacore.models import MediaItem
            from resources.lib.mediacore.orchestrator import MediaCore

            clean_tt = imdb_id.split(":")[0] if imdb_id and imdb_id.startswith("tt") else ""
            clean_tmdb = tmdb_id if str(tmdb_id).isdigit() else None
            m_type = "series" if media_type == "series" else "movie"

            item = MediaItem(
                media_type=m_type,
                title=title or original_title or "Media",
                ids={"imdb": clean_tt, "tmdb": clean_tmdb},
                season=int(season) if season and str(season).isdigit() else None,
                episode=int(episode) if episode and str(episode).isdigit() else None,
            )

            core = MediaCore()
            search_msg = clean_text(title or original_title or "Consultando addons...")
            reporter = ProgressReporter(5, search_msg)
            releases = run_cancellable(
                lambda: core.get_streams(item, on_progress=reporter.set),
                heading="Buscando fuentes",
                message=search_msg,
                reporter=reporter,
            )
            if releases is CANCELLED:
                ui.show_notification("Busqueda cancelada.")
                ui.end_directory(router.handle, succeeded=False)
                return

            stream_list = _releases_to_stream_dicts(releases)

            if stream_list:
                stream_ttl = max(3600, Config.cache_ttl_seconds())
                router.cache.set(cache_key, stream_list, ttl=stream_ttl)

        except Exception as e:
            log(f"Stream error: {e}", level="error")
            ui.show_notification(sanitize_user_error(e, "No se pudieron obtener fuentes."), icon=xbmcgui.NOTIFICATION_ERROR)
            ui.end_directory(router.handle, succeeded=False)
            return
        finally:
            try:
                router.cache.delete(lock_key)
            except Exception:
                pass

    if not stream_list:
        ui.show_notification("No se encontraron streams.")
        ui.end_directory(router.handle, succeeded=False)
        return

    if Config.torrent_autoplay() and stream_list:
        ui.end_directory(router.handle, succeeded=False)
        launch_stream(router, stream_list[0], imdb_id, media_type, title)
        return

    try:
        ui.end_directory(router.handle, succeeded=False)
        only_spanish = False
        only_debrid = False

        while not compat.abort_requested():
            visible_streams = filter_stream_list(
                stream_list,
                only_spanish=only_spanish,
                only_debrid=only_debrid,
            )
            labels = [format_stream_label(s) for s in visible_streams]

            idx_es = len(labels)
            labels.append(
                "[COLOR cyan]Filtro: Solo Espanol [ACTIVO - Pulsa para quitar][/COLOR]"
                if only_spanish
                else "[COLOR cyan]Filtrar: Solo Espanol[/COLOR]"
            )
            idx_db = len(labels)
            labels.append(
                "[COLOR lime]Filtro: Solo Cache Debrid [ACTIVO - Pulsa para quitar][/COLOR]"
                if only_debrid
                else "[COLOR lime]Filtrar: Solo Cache Debrid[/COLOR]"
            )
            idx_refresh = len(labels)
            labels.append("[COLOR yellow]Buscar de nuevo (Actualizar fuentes)[/COLOR]")

            base_heading = f"Streams ({len(visible_streams)}): {title}" if title else f"Seleccionar stream ({len(visible_streams)})"
            choice = xbmcgui.Dialog().select(clean_text(base_heading), labels)

            if choice < 0:
                return
            if choice == idx_es:
                only_spanish = not only_spanish
                continue
            if choice == idx_db:
                only_debrid = not only_debrid
                continue
            if choice == idx_refresh:
                router.cache.delete(cache_key)
                router.params["refresh"] = "true"
                return streams(router)

            launch_stream(router, visible_streams[choice], imdb_id, media_type, title)
            return

    except Exception as e:
        log(f"Stream error: {e}", level="error")
        ui.show_notification(sanitize_user_error(e, "Error seleccionando stream."), icon=xbmcgui.NOTIFICATION_ERROR)


def search_subtitles(router):
    imdb_id = router.params.get("imdb_id", "")
    tmdb_id = router.params.get("tmdb_id", "")
    media_type = router.params.get("media_type", "movie")
    season = router.params.get("season")
    episode = router.params.get("episode")
    title = router.params.get("title", "")

    if not imdb_id or imdb_id.startswith("tmdb:"):
        if not tmdb_id and imdb_id.startswith("tmdb:"):
            parts = imdb_id.split(":")
            if len(parts) >= 2:
                tmdb_id = parts[1]
            if len(parts) >= 4 and not season and not episode:
                season = parts[2]
                episode = parts[3]
        if tmdb_id:
            try:
                resolved_tt = router.tmdb.get_external_ids("movie" if media_type == "movie" else "tv", tmdb_id)
                if resolved_tt and resolved_tt.startswith("tt"):
                    imdb_id = resolved_tt
            except Exception as e:
                log(f"Subtitles TMDB resolve error: {e}", level="debug")

    if not imdb_id:
        ui.show_notification("No se pudo identificar el contenido.")
        return

    ui.show_notification("Buscando en OpenSubtitles...")

    from resources.lib.subtitles import apply_subtitle_to_player, download_subtitle_file, fetch_subtitles_rich

    subs = fetch_subtitles_rich(imdb_id, media_type, season, episode, timeout=8)
    if not subs:
        ui.show_notification("No se encontraron subtítulos en OpenSubtitles.")
        return

    es_subs = [s for s in subs if s.get("lang") in ("spa", "es", "spl", "lat")]
    en_subs = [s for s in subs if s.get("lang") in ("eng", "en")]
    other_subs = [s for s in subs if s not in es_subs and s not in en_subs]

    options = []
    if es_subs:
        options.append(f"[ES] Español ({len(es_subs)} disponibles)")
    if en_subs:
        options.append(f"[EN] Inglés ({len(en_subs)} disponibles)")
    if other_subs:
        options.append(f"[Otros] Otros idiomas ({len(other_subs)} disponibles)")
    options.append(f"Ver todos ({len(subs)} subtítulos)")

    selected_subs = subs
    if len(options) > 1:
        idx = xbmcgui.Dialog().select("Filtrar por idioma (OpenSubtitles)", options)
        if idx == -1:
            return
        opt_text = options[idx]
        if "Español" in opt_text:
            selected_subs = es_subs
        elif "Inglés" in opt_text:
            selected_subs = en_subs
        elif "Otros" in opt_text:
            selected_subs = other_subs

    items = []
    for s in selected_subs:
        flag = s.get("flag", "[SUB]")
        fn = clean_text(s.get("filename", ""))
        fmt = s.get("format", "SRT")
        fps = f"{s['fps']}fps" if s.get("fps") else ""
        tag = s.get("tag", "")
        meta_parts = [p for p in [tag, fmt, fps] if p]
        meta_str = f"[{' | '.join(meta_parts)}]" if meta_parts else ""
        items.append(f"{flag} {meta_str} {fn}".strip())

    sub_idx = xbmcgui.Dialog().select(clean_text(f"Subtítulos para: {title or imdb_id}"), items)
    if sub_idx == -1:
        return

    chosen_sub = selected_subs[sub_idx]
    sub_url = chosen_sub.get("url")
    sub_filename = chosen_sub.get("filename", "subtitle.srt")

    ui.show_notification(f"Descargando {chosen_sub.get('lang_name', 'subtítulo')}...")

    local_path = download_subtitle_file(sub_url, sub_filename)
    if not local_path or not os.path.exists(local_path):
        ui.show_notification("Error al descargar el subtítulo.", icon=xbmcgui.NOTIFICATION_ERROR)
        return

    router.cache.set(f"selected_sub_{imdb_id}", local_path, ttl=86400)

    if apply_subtitle_to_player(local_path):
        ui.show_notification(f"Subtítulo activado: {chosen_sub.get('lang_name')}")
    else:
        ui.show_notification("Subtítulo descargado para reproducción.")


def subtitle_module_route(router):
    import subtitle_service
    subtitle_service.handle_action(router.handle, router.params)


def play(router):
    imdb_id = router.params.get("imdb_id", "")
    media_type = router.params.get("media_type", "movie")
    title = router.params.get("title", "")

    xbmcplugin.endOfDirectory(router.handle, succeeded=False)
    compat.wait_for_abort(0.3)

    from resources.lib.mediacore.models import MediaItem
    from resources.lib.mediacore.orchestrator import MediaCore

    item = MediaItem(
        media_type="series" if media_type == "series" else "movie",
        title=title,
        ids={"imdb": imdb_id.split(":")[0] if imdb_id and imdb_id.startswith("tt") else ""},
    )
    releases = MediaCore().get_streams(item)
    if not releases:
        ui.show_notification("No se encontraron streams.")
        return

    stream_list = _releases_to_stream_dicts(releases)
    launch_stream(router, stream_list[0], imdb_id, media_type, title)


def play_external(router):
    req_type = router.params.get("type", "torrent")
    uri = router.params.get("uri", "").strip()
    if not uri:
        ui.show_notification("Enlace vacio recibido.")
        return

    log(f"Play external requested ({req_type})", level="info")

    if req_type == "torrent":
        ui.show_notification("Resolviendo torrent recibido...", time=2500)
        playable_url, url_type = router.resolver.resolve_magnet(uri)
        if not playable_url:
            ui.show_notification("No se pudo resolver el torrent.")
            return
        log(f"External play ({url_type})", level="info")
        if playable_url.startswith("plugin://"):
            xbmc.executebuiltin(f'PlayMedia("{playable_url}")')
        else:
            li = xbmcgui.ListItem(label="Torrent Remoto", path=playable_url)
            compat.set_video_info(li, {"title": "Torrent Remoto", "mediatype": "video"})
            xbmc.Player().play(playable_url, li)
    elif req_type == "acestream":
        match = re.search(r"([a-fA-F0-9]{40})", uri)
        if not match:
            ui.show_notification("Hash AceStream no valido (debe tener 40 caracteres).")
            return
        ace_hash = match.group(1).lower()
        from resources.lib.routes.acestream import add_manual_acestream_history, play_acestream_hash
        add_manual_acestream_history(ace_hash, "AceStream Remoto (Movil)")
        play_acestream_hash(router, ace_hash, "AceStream Remoto", handle=None)


def manual_torrent(router):
    xbmcplugin.endOfDirectory(router.handle, succeeded=False)
    compat.wait_for_abort(0.2)

    text = ui.show_input("Pegar Magnet o URL de torrent")
    if not text:
        return

    text = text.strip()
    if not (text.startswith("magnet:") or text.startswith("http")):
        ui.show_notification("Formato no valido. Usa magnet: o http://")
        return

    ui.show_notification("Resolviendo...", time=2000)
    playable_url, url_type = router.resolver.resolve_magnet(text)

    if not playable_url:
        ui.show_notification("No se pudo resolver.")
        return

    log(f"Manual play ({url_type})", level="info")

    if playable_url.startswith("plugin://"):
        xbmc.executebuiltin(f'PlayMedia("{playable_url}")')
    else:
        li = xbmcgui.ListItem(label="Manual Torrent", path=playable_url)
        compat.set_video_info(li, {"title": "Manual Torrent", "mediatype": "video"})
        xbmc.Player().play(playable_url, li)


def _obtain_search_query(router, input_prompt):
    """Prompt for a query, offering recent history or phone QR when history exists.

    Falls back directly to the on-screen keyboard on first use (no extra click).
    """
    history = router.cache.get_search_history(limit=15)
    if not history:
        return ui.show_input(input_prompt)

    while not compat.abort_requested():
        options = [
            "[COLOR cyan]+ Nueva busqueda (Teclado)[/COLOR]",
            "[COLOR cyan]+ Enviar busqueda desde el movil (QR)[/COLOR]",
        ]
        idx_hist_start = len(options)
        for q in history:
            options.append(f"[Historial] {q}")
        idx_clear = len(options)
        options.append("[COLOR grey]Borrar historial de busquedas[/COLOR]")

        sel = xbmcgui.Dialog().select("Buscador — Historial y Opciones", options)
        if sel < 0:
            return ""
        if sel == 0:
            return ui.show_input(input_prompt)
        if sel == 1:
            from resources.lib.websetup.lan_input import prompt_text_via_qr
            return prompt_text_via_qr(
                title="Buscar desde el Movil (QR)",
                prompt_label="Escribe la pelicula, serie o torrent a buscar:",
                placeholder="ej: Dune Part Two",
            ) or ""
        if sel == idx_clear:
            router.cache.clear_search_history()
            history = []
            ui.show_notification("Historial de busquedas borrado.")
            return ui.show_input(input_prompt)
        if idx_hist_start <= sel < idx_clear:
            return history[sel - idx_hist_start]
    return ""


def _record_and_launch_video_search(router, query):
    router.cache.add_search_history(query)
    choice = ui.show_select("Buscar en:", ["Peliculas", "Series", "Ambos"])
    if choice < 0:
        return
    type_map = {0: "movie", 1: "series", 2: "both"}
    url = ui.build_url(
        router.base_url,
        action="search_results",
        query=query,
        search_type=type_map[choice],
    )
    xbmc.executebuiltin(f"Container.Update({url})")


def dht_search(router):
    query = router.params.get("query", "")
    if not query:
        query = _obtain_search_query(router, "Buscar pelicula, serie o torrent...")
        if not query:
            ui.end_directory(router.handle, succeeded=False)
            return

    router.cache.add_search_history(query)

    items = []
    try:
        res = run_cancellable(
            lambda: router.tmdb.search_multi(query),
            heading="Buscando",
            message=f'Consultando "{clean_text(query)}"...',
        )
        if res is CANCELLED:
            ui.show_notification("Busqueda cancelada.")
            ui.end_directory(router.handle, succeeded=False)
            return
        items, _ = res
    except Exception as e:
        log(f"TMDB search_multi error: {e}", level="error")

    if items:
        ui.add_directory_item(
            handle=router.handle,
            label=f"[COLOR cyan][B]Buscar torrents directos en DHT para: '{query}'[/B][/COLOR]",
            action="raw_dht_search",
            base_url=router.base_url,
            icon="DefaultAddonsSearch.png",
            query=query,
        )
        items = router.stremio.dedup_items(items) if hasattr(router.stremio, "dedup_items") else items
        from resources.lib.routes.common import render_item_list
        render_item_list(router, items, "movie")
        ui.end_directory(router.handle)
        return

    raw_dht_search_with_query(router, query)


def raw_dht_search(router):
    query = router.params.get("query", "")
    if not query:
        query = _obtain_search_query(router, "Buscar Torrent en DHT (ej: Iron Man 1080p)")
        if not query:
            ui.end_directory(router.handle, succeeded=False)
            return
    raw_dht_search_with_query(router, query)


def _fetch_dht_or_trending(router, fetch_fn):
    found = fetch_fn()
    if found and router.rd.is_configured():
        found = router.rd.tag_cached_streams(found)
    if not found:
        return []
    found = router.resolver.filter_by_quality(found)
    found = router.resolver.filter_spanish(found)
    return router.resolver.sort_streams(found)


def raw_dht_search_with_query(router, query):
    router.cache.add_search_history(query)
    categories = ["Peliculas (Video)", "Series (TV)", "Musica"]
    cat_choice = xbmcgui.Dialog().select("Seleccionar Categoria", categories)
    if cat_choice < 0:
        return

    category = {0: "movies", 1: "series", 2: "music"}[cat_choice]

    try:
        found = run_cancellable(
            lambda: _fetch_dht_or_trending(router, lambda: router.bitsearch.search(query, category)),
            heading="DHT Search",
            message=f'Buscando "{clean_text(query)}" en Kademlia DHT...',
        )
        if found is CANCELLED:
            ui.show_notification("Busqueda cancelada.")
            return
        if not found:
            ui.show_notification("No se encontraron torrents en DHT.")
            return

        labels = format_dht_stream_labels(found, router.resolver)
        choice = xbmcgui.Dialog().select(clean_text(f"Resultados DHT: {query}"), labels)
        if choice < 0:
            return

        launch_dht_stream(router, found[choice], query)

    except Exception as e:
        log(f"DHT Search error: {e}", level="error")
        ui.show_notification(sanitize_user_error(e, "Error en la busqueda DHT."), icon=xbmcgui.NOTIFICATION_ERROR)


def trending(router):
    xbmcplugin.endOfDirectory(router.handle, succeeded=False)
    compat.wait_for_abort(0.2)

    choice = xbmcgui.Dialog().select(
        "Seleccionar Categoria Trending",
        ["Top Torrents (Ultimas 48h)", "Torrents Mas Recientes (Nuevos)"],
    )
    if choice < 0:
        return

    trend_type = "48h" if choice == 0 else "recent"
    title_label = "Top 48h" if choice == 0 else "Recientes"

    try:
        found = run_cancellable(
            lambda: _fetch_dht_or_trending(router, lambda: router.bitsearch.trending(trend_type)),
            heading="Trending Torrents",
            message=f"Obteniendo {title_label}...",
        )
        if found is CANCELLED:
            ui.show_notification("Operacion cancelada.")
            return
        if not found:
            ui.show_notification("No se encontraron torrents en tendencias.")
            return

        labels = format_dht_stream_labels(found, router.resolver)
        selected = xbmcgui.Dialog().select(f"Trending Torrents ({title_label})", labels)
        if selected < 0:
            return

        launch_dht_stream(router, found[selected], title_label)

    except Exception as e:
        log(f"Trending Torrents error: {e}", level="error")
        ui.show_notification(sanitize_user_error(e, "Error cargando tendencias."), icon=xbmcgui.NOTIFICATION_ERROR)


def search(router):
    # Dispatch Kodi subtitle search module calls if invoked with subtitle parameters
    if "languages" in router.params or "searchstring" in router.params:
        return subtitle_module_route(router)

    xbmcplugin.endOfDirectory(router.handle, succeeded=False)
    compat.wait_for_abort(0.2)

    query = router.params.get("query", "") or _obtain_search_query(router, "Buscar peliculas y series")
    if not query:
        return

    _record_and_launch_video_search(router, query)


def search_qr(router):
    """Capture a search query via mobile QR code and open search_results."""
    if router.handle >= 0:
        xbmcplugin.endOfDirectory(router.handle, succeeded=False)
        compat.wait_for_abort(0.1)

    from resources.lib.websetup.lan_input import prompt_text_via_qr

    query = prompt_text_via_qr(
        title="Buscar desde el Movil (QR)",
        prompt_label="Introduce el titulo de la pelicula o serie:",
        placeholder="ej: Interstellar",
    )
    if not query:
        return

    _record_and_launch_video_search(router, query)


def search_results(router):
    query = router.params.get("query", "")
    search_type = router.params.get("search_type", "movie")
    if not query:
        ui.end_directory(router.handle)
        return

    router.cache.add_search_history(query)

    def _run_search():
        results = []
        if search_type in ("movie", "both"):
            results.extend([(r, "movie") for r in router.stremio.search(query, "movie")])
        if search_type in ("series", "both"):
            results.extend([(r, "series") for r in router.stremio.search(query, "series")])
        return results

    all_results = run_cancellable(
        _run_search,
        heading="Buscando",
        message=f'"{clean_text(query)}"...',
    )
    if all_results is CANCELLED:
        ui.show_notification("Busqueda cancelada.")
        ui.end_directory(router.handle, succeeded=False)
        return

    if not all_results:
        ui.show_notification(f'Sin resultados para "{query}"')
        ui.end_directory(router.handle)
        return

    seen = set()
    for item, mt in all_results:
        imdb_id = item.get("imdb_id") or item.get("id", "")
        if imdb_id in seen:
            continue
        seen.add(imdb_id)

        name = item.get("name", "Unknown")
        year = str(item.get("releaseInfo", item.get("year", "")))
        poster = item.get("poster", "")
        plot = item.get("description", "")

        tag = "[PELICULA]" if mt == "movie" else "[SERIE]"
        label = f"{tag} {name} ({year})" if year else f"{tag} {name}"
        click = "streams" if mt == "movie" else "seasons"

        ctx = make_fav_context(router, imdb_id, mt, name, year, poster)

        ui.add_directory_item(
            handle=router.handle,
            label=label,
            action=click,
            base_url=router.base_url,
            poster=poster,
            plot=plot,
            year=year,
            imdb_id=imdb_id,
            media_type=mt,
            context_menu=ctx,
            title=name,
        )

    ui.end_directory(router.handle, content_type="videos")
