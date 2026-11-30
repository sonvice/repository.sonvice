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


def get_stream_filter_cycle():
    """Return ordered language filter cycle: All -> priority langs -> V.O."""
    cycle = [""]
    for code in (Config.priority_languages() or ["es"]):
        if code and code not in cycle:
            cycle.append(code)
    if "vo" not in cycle:
        cycle.append("vo")
    return cycle


def _format_filter_label(code):
    names = {
        "": "Todos",
        "es": "Solo Espanol",
        "en": "Solo Ingles",
        "fr": "Solo Frances",
        "pt": "Solo Portugues",
        "de": "Solo Aleman",
        "it": "Solo Italiano",
        "hi": "Solo Hindi",
        "zh": "Solo Chino",
        "vo": "Modo V.O. (Original)",
    }
    return names.get(code, f"Solo {code.upper()}")


def filter_stream_list(stream_list, only_spanish=False, only_debrid=False, lang_filter=""):
    """Filter formatted stream dicts by priority language, V.O. mode, or cached Debrid status."""
    from resources.lib.rtn import RTN

    active_lang = (lang_filter or "").strip().lower()
    if only_spanish and not active_lang:
        active_lang = "es"

    filtered = list(stream_list or [])
    if active_lang == "vo":
        filtered = [
            s for s in filtered
            if RTN.parse(dict(s)).get("language") not in ("CAST", "LAT")
        ]
    elif active_lang == "es":
        es_langs = {"CAST", "LAT", "DUAL", "MULTI", "VOSE"}
        filtered = [
            s for s in filtered
            if (
                RTN.parse(dict(s)).get("language") in es_langs
                or "es" in (RTN.parse(dict(s)).get("detected_langs") or [])
            )
        ]
    elif active_lang:
        filtered = [
            s for s in filtered
            if active_lang in (RTN.parse(dict(s)).get("detected_langs") or [])
        ]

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
        extra_trs = rel.extra_trackers() if hasattr(rel, "extra_trackers") else []
        if extra_trs and not s_dict.get("sources"):
            s_dict["sources"] = [f"tracker:{t}" for t in extra_trs]
        streams_list.append(s_dict)
    return streams_list


def _resolve_tmdb_meta_for_streams(router, imdb_id, tmdb_id, media_type, title, original_title, season, episode, reporter=None):
    """Resolve missing IMDb ID and original title from TMDB inside cancellable worker."""
    resolved_imdb = imdb_id
    resolved_orig = original_title

    if not resolved_imdb or resolved_imdb.startswith("tmdb:"):
        if tmdb_id:
            if reporter is not None:
                reporter.set(8, "Resolviendo identificador TMDB...")
            try:
                tmdb_media = "movie" if media_type == "movie" else "tv"
                resolved_tt = router.tmdb.get_external_ids(tmdb_media, tmdb_id)
                if resolved_tt and resolved_tt.startswith("tt"):
                    resolved_imdb = (
                        f"{resolved_tt}:{season}:{episode}"
                        if (media_type == "series" and season and episode)
                        else resolved_tt
                    )
            except Exception as e:
                log(f"Error resolving external ID in streams: {e}", level="error")
    elif media_type == "series" and season and episode and ":" not in resolved_imdb:
        resolved_imdb = f"{resolved_imdb}:{season}:{episode}"

    need_orig_lookup = bool(
        tmdb_id
        and (
            not resolved_orig
            or (not resolved_imdb or not resolved_imdb.startswith("tt"))
        )
    )
    if need_orig_lookup:
        try:
            item_details, _ = router.tmdb.get_details("movie" if media_type == "movie" else "tv", tmdb_id)
            if item_details:
                orig = item_details.get("original_title") or item_details.get("title")
                if orig:
                    resolved_orig = (
                        f"{orig} S{int(season):02d}E{int(episode):02d}"
                        if (media_type == "series" and season and episode)
                        else orig
                    )
        except Exception as e:
            log(f"Error resolving TMDB details in streams: {e}", level="error")

    return resolved_imdb, resolved_orig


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

    if imdb_id and not imdb_id.startswith("tmdb:") and media_type == "series" and season and episode and ":" not in imdb_id:
        imdb_id = f"{imdb_id}:{season}:{episode}"

    refresh = router.params.get("refresh") == "true"
    rank_sig = (
        f"4.6.2:{Config.torrent_sort()}:{','.join(Config.priority_languages())}:"
        f"{Config.spanish_filter_mode()}:{Config.spanish_variant()}"
    )
    stored_sig = router.cache.get("_s4k_rank_sig")
    if stored_sig and stored_sig != rank_sig:
        router.cache.delete_prefix("streams_v3_")
        router.cache.delete_prefix("mediacore:streams:v3:")
    if stored_sig != rank_sig:
        router.cache.set("_s4k_rank_sig", rank_sig, ttl=86400 * 30)

    has_concrete_imdb = bool(imdb_id and not imdb_id.startswith("tmdb:"))
    cache_key = f"streams_v3_{imdb_id}_{media_type}"
    lock_key = f"searching_{cache_key}"

    stream_list = None
    if not refresh and has_concrete_imdb:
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

            search_msg = clean_text(title or original_title or "Consultando addons...")
            reporter = ProgressReporter(5, search_msg)
            state = {"imdb_id": imdb_id, "stream_list": None, "cache_key": cache_key}

            def _fetch_all():
                res_imdb, res_orig = _resolve_tmdb_meta_for_streams(
                    router,
                    imdb_id,
                    tmdb_id,
                    media_type,
                    title,
                    original_title,
                    season,
                    episode,
                    reporter=reporter,
                )
                state["imdb_id"] = res_imdb
                res_cache_key = f"streams_v3_{res_imdb}_{media_type}"
                state["cache_key"] = res_cache_key

                if not refresh and res_imdb and res_cache_key != cache_key:
                    cached_after = router.cache.get(res_cache_key)
                    if cached_after:
                        return cached_after

                clean_tt = res_imdb.split(":")[0] if res_imdb and res_imdb.startswith("tt") else ""
                clean_tmdb = tmdb_id if str(tmdb_id).isdigit() else None
                m_type = "series" if media_type == "series" else "movie"

                raw_year = router.params.get("year")
                item = MediaItem(
                    media_type=m_type,
                    title=title or res_orig or "Media",
                    year=int(str(raw_year)[:4]) if raw_year and str(raw_year)[:4].isdigit() else None,
                    ids={"imdb": clean_tt, "tmdb": clean_tmdb},
                    season=int(season) if season and str(season).isdigit() else None,
                    episode=int(episode) if episode and str(episode).isdigit() else None,
                    raw_data={"original_title": res_orig or original_title or title},
                )
                releases = MediaCore().get_streams(item, on_progress=reporter.set)
                return _releases_to_stream_dicts(releases)

            stream_list = run_cancellable(
                _fetch_all,
                heading="Buscando fuentes",
                message=search_msg,
                reporter=reporter,
            )
            if stream_list is CANCELLED:
                ui.show_notification("Busqueda cancelada.")
                ui.end_directory(router.handle, succeeded=False)
                return

            imdb_id = state["imdb_id"] or imdb_id
            cache_key = state["cache_key"] or cache_key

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

    skip_resume_prompt = router.params.get("skip_resume_prompt") == "true"
    raw_forced_pos = router.params.get("forced_pos")
    forced_pos = float(raw_forced_pos) if raw_forced_pos not in (None, "") else None

    if Config.torrent_autoplay() and stream_list:
        ui.end_directory(router.handle, succeeded=False)
        launch_stream(
            router,
            stream_list[0],
            imdb_id,
            media_type,
            title,
            skip_resume_prompt=skip_resume_prompt,
            forced_pos=forced_pos,
        )
        return

    try:
        ui.end_directory(router.handle, succeeded=False)
        filter_cycle = get_stream_filter_cycle()
        filter_idx = 0
        only_debrid = False
        failed_hashes = set()
        preferred_stream_idx = 0

        dropped_hash = str(router.cache.get("_dropped_stream_hash") or "").lower()
        if dropped_hash:
            router.cache.delete("_dropped_stream_hash")
            failed_hashes.add(dropped_hash)
            for idx_s, s_item in enumerate(stream_list):
                sh_item = str(s_item.get("infoHash") or s_item.get("info_hash") or "").lower()
                if sh_item == dropped_hash:
                    if idx_s + 1 < len(stream_list):
                        preferred_stream_idx = idx_s + 1
                    break

        while not compat.abort_requested():
            lang_filter = filter_cycle[filter_idx % len(filter_cycle)]
            next_lang = filter_cycle[(filter_idx + 1) % len(filter_cycle)]

            visible_streams = filter_stream_list(
                stream_list,
                lang_filter=lang_filter,
                only_debrid=only_debrid,
            )
            labels = [
                f"[COLOR cyan]Filtro Idioma: {_format_filter_label(lang_filter)} (Pulsa -> {_format_filter_label(next_lang)})[/COLOR]"
            ]
            idx_lang = 0
            idx_empty_reset = -1
            stream_offset = 1

            if visible_streams:
                for s in visible_streams:
                    lbl = format_stream_label(s)
                    sh = str(s.get("infoHash") or s.get("info_hash") or "").lower()
                    if sh and sh in failed_hashes:
                        lbl = f"[COLOR red][SIN RESPUESTA][/COLOR] {lbl}"
                    labels.append(lbl)
                clamped_idx = min(max(0, preferred_stream_idx), len(visible_streams) - 1)
                focus_idx = stream_offset + clamped_idx
            else:
                idx_empty_reset = len(labels)
                labels.append("[COLOR orange]Sin fuentes con este filtro — Pulsa para mostrar todos[/COLOR]")
                focus_idx = idx_empty_reset

            idx_trailer = len(labels)
            labels.append("[COLOR gold]Ver Trailer Oficial (Video Directo)[/COLOR]")
            idx_db = len(labels)
            labels.append(
                "[COLOR lime]Filtro: Solo Cache Debrid [ACTIVO - Pulsa para quitar][/COLOR]"
                if only_debrid
                else "[COLOR lime]Filtrar: Solo Cache Debrid[/COLOR]"
            )
            idx_refresh = len(labels)
            labels.append("[COLOR yellow]Buscar de nuevo (Actualizar fuentes)[/COLOR]")

            base_heading = f"Streams ({len(visible_streams)}): {title}" if title else f"Seleccionar stream ({len(visible_streams)})"
            choice = xbmcgui.Dialog().select(clean_text(base_heading), labels, preselect=focus_idx)

            if choice < 0:
                return
            if choice == idx_empty_reset:
                filter_idx = 0
                only_debrid = False
                preferred_stream_idx = 0
                continue
            if choice == idx_lang:
                filter_idx = (filter_idx + 1) % len(filter_cycle)
                preferred_stream_idx = 0
                continue
            if choice == idx_trailer:
                _launch_trailer_direct(
                    router,
                    imdb_id=imdb_id,
                    tmdb_id=tmdb_id,
                    media_type=media_type,
                    title=title,
                    poster=router.params.get("poster", ""),
                )
                return
            if choice == idx_db:
                only_debrid = not only_debrid
                preferred_stream_idx = 0
                continue
            if choice == idx_refresh:
                router.cache.delete(cache_key)
                router.params["refresh"] = "true"
                return streams(router)

            chosen_pos_in_list = choice - stream_offset
            if chosen_pos_in_list < 0 or chosen_pos_in_list >= len(visible_streams):
                continue
            chosen_stream = visible_streams[chosen_pos_in_list]
            launched = launch_stream(
                router,
                chosen_stream,
                imdb_id,
                media_type,
                title,
                skip_resume_prompt=skip_resume_prompt,
                forced_pos=forced_pos,
            )
            if not launched and Config.reopen_streams_on_cancel():
                chosen_hash = str(chosen_stream.get("infoHash") or chosen_stream.get("info_hash") or "").lower()
                last_res = getattr(router.resolver, "last_result", None)
                if chosen_hash and getattr(last_res, "stalled", False):
                    failed_hashes.add(chosen_hash)
                # Advance cursor to the next healthy stream so TV remote user presses OK once
                next_idx = chosen_pos_in_list + 1
                while next_idx < len(visible_streams):
                    nh = str(visible_streams[next_idx].get("infoHash") or visible_streams[next_idx].get("info_hash") or "").lower()
                    if not nh or nh not in failed_hashes:
                        break
                    next_idx += 1
                preferred_stream_idx = next_idx if next_idx < len(visible_streams) else chosen_pos_in_list
                continue
            return

    except Exception as e:
        log(f"Stream error: {e}", level="error")
        ui.show_notification(sanitize_user_error(e, "Error seleccionando stream."), icon=xbmcgui.NOTIFICATION_ERROR)


def _build_trailer_listitem(trailer: dict, media_title: str = "", poster: str = ""):
    base_title = clean_text(media_title or trailer.get("title") or "Trailer")
    sub_name = clean_text(trailer.get("title") or "Trailer")
    qual = clean_text(trailer.get("quality") or "HD")
    full_label = (
        f"{base_title} — {sub_name} [{qual}]"
        if base_title and sub_name.lower() not in base_title.lower()
        else f"{base_title} [{qual}]"
    )
    play_url = trailer["url"]
    li = xbmcgui.ListItem(label=full_label, path=play_url)
    thumb = trailer.get("thumb") or poster or ""
    art = {}
    if thumb:
        art["thumb"] = thumb
        art["fanart"] = thumb
    if poster:
        art["poster"] = poster
    if art:
        li.setArt(art)
    info = {
        "title": full_label,
        "mediatype": "video",
        "plot": f"Trailer oficial ({trailer.get('source', 'Directo')})",
    }
    if trailer.get("duration"):
        info["duration"] = int(trailer["duration"])
    compat.set_video_info(li, info)
    return play_url, li


def _launch_trailer_direct(router, imdb_id="", tmdb_id="", media_type="movie", title="", poster=""):
    heading = f"Trailer: {clean_text(title)}" if title else "Cargando trailer"
    best = run_cancellable(
        lambda: router.trailers.get_best_trailer(
            imdb_id=imdb_id,
            tmdb_id=tmdb_id,
            media_type=media_type,
            tmdb_client=router.tmdb if Config.tmdb_enabled() else None,
        ),
        heading=heading,
        message="Obteniendo video directo en alta definicion...",
    )
    if best is CANCELLED:
        return False
    if not best or not best.get("url"):
        ui.show_notification("No hay trailer disponible para este titulo.", icon=xbmcgui.NOTIFICATION_WARNING)
        return False

    play_url, li = _build_trailer_listitem(best, media_title=title, poster=poster)
    router.cache.set("_is_playing_trailer", True, ttl=600)
    if play_url.startswith("plugin://"):
        xbmc.executebuiltin(f'PlayMedia("{play_url}")')
    else:
        xbmc.Player().play(play_url, li)
    return True


def play_trailer(router):
    """Play official direct MP4/HLS trailer via Info Dialog (`setResolvedUrl`) or context menu (`Player.play`)."""
    imdb_id = router.params.get("imdb_id", "")
    tmdb_id = router.params.get("tmdb_id", "")
    media_type = router.params.get("media_type", "movie")
    title = router.params.get("title", "")
    poster = router.params.get("poster", "")
    direct_mode = router.params.get("mode") == "direct" or router.handle is None or int(router.handle) < 0

    if direct_mode:
        if router.handle is not None and int(router.handle) >= 0:
            ui.end_directory(router.handle, succeeded=False)
        _launch_trailer_direct(
            router,
            imdb_id=imdb_id,
            tmdb_id=tmdb_id,
            media_type=media_type,
            title=title,
            poster=poster,
        )
        return

    heading = f"Trailer: {clean_text(title)}" if title else "Cargando trailer"
    best = run_cancellable(
        lambda: router.trailers.get_best_trailer(
            imdb_id=imdb_id,
            tmdb_id=tmdb_id,
            media_type=media_type,
            tmdb_client=router.tmdb if Config.tmdb_enabled() else None,
        ),
        heading=heading,
        message="Obteniendo video directo en alta definicion...",
    )
    if best is CANCELLED or not best or not best.get("url"):
        if best is not CANCELLED:
            ui.show_notification("No hay trailer disponible para este titulo.", icon=xbmcgui.NOTIFICATION_WARNING)
        xbmcplugin.setResolvedUrl(router.handle, False, xbmcgui.ListItem())
        return

    _play_url, li = _build_trailer_listitem(best, media_title=title, poster=poster)
    router.cache.set("_is_playing_trailer", True, ttl=600)
    xbmcplugin.setResolvedUrl(router.handle, True, li)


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

    from resources.lib.subtitles import (
        apply_subtitle_to_player,
        build_dual_subtitle_file,
        download_subtitle_file,
        fetch_subtitles_rich,
        normalize_sub_iso,
    )

    subs = run_cancellable(
        lambda: fetch_subtitles_rich(imdb_id, media_type, season, episode, timeout=6),
        heading="OpenSubtitles",
        message="Buscando subtitulos...",
    )
    if subs is CANCELLED:
        return
    if not subs:
        ui.show_notification("No se encontraron subtítulos en OpenSubtitles.")
        return

    grouped = {}
    for s in subs:
        iso = s.get("iso1") or normalize_sub_iso(s.get("lang"))
        grouped.setdefault(iso, []).append(s)

    lang_order = list(Config.priority_languages() or ["es"])
    if "en" not in lang_order:
        lang_order.append("en")
    for iso in grouped:
        if iso not in lang_order:
            lang_order.append(iso)

    options = []
    option_buckets = []
    for iso in lang_order:
        bucket = grouped.get(iso)
        if not bucket:
            continue
        name = bucket[0].get("lang_name") or iso.upper()
        options.append(f"[{iso.upper()}] {name} ({len(bucket)} disponibles)")
        option_buckets.append(bucket)

    dual_idx = None
    if len(option_buckets) >= 2:
        dual_idx = len(options)
        options.append("[COLOR cyan]Generar Subtitulo Dual (Bilingue: Nativo + Objetivo)[/COLOR]")
    options.append(f"Ver todos ({len(subs)} subtitulos)")
    option_buckets.append(subs)

    selected_subs = subs
    if len(options) > 1:
        idx = xbmcgui.Dialog().select("Filtrar por idioma (OpenSubtitles)", options)
        if idx == -1:
            return
        if dual_idx is not None and idx == dual_idx:
            lang_labels = [o for i, o in enumerate(options) if i < dual_idx]
            p_i = xbmcgui.Dialog().select("Paso 1/2: Tu idioma NATIVO (linea superior gris)", lang_labels)
            if p_i < 0:
                return
            l_i = xbmcgui.Dialog().select("Paso 2/2: Idioma que APRENDES (linea inferior)", lang_labels)
            if l_i < 0:
                return
            p_sub = option_buckets[p_i][0]
            l_sub = option_buckets[l_i][0]
            p_path = download_subtitle_file(p_sub.get("url"), f"p_{p_sub.get('filename', '1.srt')}")
            l_path = download_subtitle_file(l_sub.get("url"), f"l_{l_sub.get('filename', '2.srt')}")
            dual_path = build_dual_subtitle_file(p_path, l_path, output_name=f"Dual - {title or imdb_id}.srt")
            if not dual_path:
                ui.show_notification("No se pudo generar el subtitulo dual.", icon=xbmcgui.NOTIFICATION_ERROR)
                return
            router.cache.set(f"selected_sub_{imdb_id}", dual_path, ttl=86400)
            if apply_subtitle_to_player(dual_path):
                ui.show_notification("Subtitulo Dual activado en el reproductor.")
            else:
                ui.show_notification("Subtitulo Dual guardado para reproduccion.")
            return
        bucket_idx = idx if (dual_idx is None or idx < dual_idx) else (idx - 1)
        selected_subs = option_buckets[bucket_idx]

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
    url = ui.build_url(
        router.base_url,
        action="search_results",
        query=query,
        search_type="both",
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
    search_type = router.params.get("search_type", "both")
    if not query:
        ui.end_directory(router.handle)
        return

    router.cache.add_search_history(query)

    def _run_search():
        unified = []
        if Config.tmdb_enabled():
            try:
                tmdb_items, _ = router.tmdb.search_multi(query)
                for it in tmdb_items or []:
                    it_type = it.get("type") or "movie"
                    norm_mt = "series" if it_type in ("series", "tv", "show") else "movie"
                    if search_type in ("both", norm_mt):
                        copy_it = dict(it)
                        copy_it["type"] = norm_mt
                        copy_it["_audio_badge"] = (
                            "[COLOR skyblue][PELICULA][/COLOR]"
                            if norm_mt == "movie"
                            else "[COLOR plum][SERIE][/COLOR]"
                        )
                        unified.append(copy_it)
            except Exception as e:
                log(f"TMDB search_results notice: {e}", level="debug")

        if not unified:
            if search_type in ("movie", "both"):
                for r in router.stremio.search(query, "movie"):
                    c = dict(r)
                    c["type"] = "movie"
                    c["_audio_badge"] = "[COLOR skyblue][PELICULA][/COLOR]"
                    unified.append(c)
            if search_type in ("series", "both"):
                for r in router.stremio.search(query, "series"):
                    c = dict(r)
                    c["type"] = "series"
                    c["_audio_badge"] = "[COLOR plum][SERIE][/COLOR]"
                    unified.append(c)
        return unified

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

    from resources.lib.routes.common import render_item_list

    deduped = []
    seen = set()
    for item in all_results:
        key = item.get("imdb_id") or (f"tmdb:{item.get('tmdb_id')}" if item.get("tmdb_id") else item.get("id", ""))
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        deduped.append(item)

    ui.add_directory_item(
        handle=router.handle,
        label=f"[COLOR cyan][B]Buscar torrents directos en DHT para: '{query}'[/B][/COLOR]",
        action="raw_dht_search",
        base_url=router.base_url,
        icon="DefaultAddonsSearch.png",
        query=query,
    )
    render_item_list(router, deduped, "movie")
    ui.end_directory(router.handle, content_type="videos")
