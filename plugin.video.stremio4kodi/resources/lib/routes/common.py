# -*- coding: utf-8 -*-
"""
Shared UI/playback route helpers used across multiple route modules.
"""
import os
import re
import unicodedata

import xbmc
import xbmcgui

from resources.lib import compat, ui
from resources.lib.config import Config
from resources.lib.logger import log
from resources.lib.textutil import clean_text, escape_label, sanitize_user_error


def format_display_title(title, original_title):
    """
    Formatea el título visual manteniendo el título original y su traducción:
    Original Title [COLOR grey](Traducción)[/COLOR]
    """
    t_clean = escape_label(clean_text(title or "")).strip()
    orig_clean = escape_label(clean_text(original_title or "")).strip()

    if not t_clean:
        return orig_clean
    if not orig_clean or orig_clean.lower() == t_clean.lower():
        return t_clean

    for ch in orig_clean:
        cp = ord(ch)
        if 0x2E80 <= cp <= 0x9FFF or 0xAC00 <= cp <= 0xD7AF or 0xF900 <= cp <= 0xFAFF or 0x0590 <= cp <= 0x0E7F:
            return t_clean

    norm_t = "".join(c for c in unicodedata.normalize("NFD", t_clean.lower()) if unicodedata.category(c) != "Mn")
    norm_orig = "".join(c for c in unicodedata.normalize("NFD", orig_clean.lower()) if unicodedata.category(c) != "Mn")
    if norm_t == norm_orig:
        return t_clean

    t_lower = t_clean.lower()
    orig_lower = orig_clean.lower()

    paren_pattern = r"\s*[\(\[]\s*" + re.escape(orig_clean) + r"\s*[\)\]]"
    m_paren = re.search(paren_pattern, t_clean, re.IGNORECASE)
    if m_paren:
        remainder = (t_clean[:m_paren.start()] + t_clean[m_paren.end():]).strip(" :-(").rstrip(" )]")
        if remainder:
            return f"{orig_clean} [COLOR grey]({remainder})[/COLOR]"
        return orig_clean

    if t_lower.startswith(orig_lower):
        remainder = t_clean[len(orig_clean):].strip(" :-(").rstrip(" )]")
        if remainder:
            return f"{orig_clean} [COLOR grey]({remainder})[/COLOR]"
        return t_clean

    if orig_lower.startswith(t_lower):
        remainder = orig_clean[len(t_clean):].strip(" :-(").rstrip(" )]")
        if remainder:
            return f"{t_clean} [COLOR grey]({remainder})[/COLOR]"
        return orig_clean

    return f"{orig_clean} [COLOR grey]({t_clean})[/COLOR]"


def make_fav_context(router, imdb_id, media_type, title, year, poster, tmdb_id=""):
    tr_params = {
        "action": "play_trailer",
        "mode": "direct",
        "imdb_id": imdb_id,
        "media_type": media_type,
        "title": title,
    }
    if tmdb_id:
        tr_params["tmdb_id"] = tmdb_id
    if poster:
        tr_params["poster"] = poster
    tr_url = ui.build_url(router.base_url, **tr_params)

    fav_label = "Quitar de Favoritos" if router.cache.is_favorite(imdb_id) else "Agregar a Favoritos"
    fav_url = ui.build_url(
        router.base_url,
        action="toggle_favorite",
        imdb_id=imdb_id,
        media_type=media_type,
        title=title,
        year=year,
        poster=poster,
    )
    ctx = [
        ("Ver Trailer", f"RunPlugin({tr_url})"),
        (fav_label, f"RunPlugin({fav_url})"),
    ]

    if media_type == "movie":
        sub_url = ui.build_url(
            router.base_url,
            action="search_subtitles",
            imdb_id=imdb_id,
            tmdb_id=tmdb_id,
            media_type=media_type,
            title=title,
        )
        ctx.append(("Buscar Subtítulos (OpenSubtitles)", f"RunPlugin({sub_url})"))

    if Config.trakt_enabled():
        trakt_url = ui.build_url(
            router.base_url,
            action="trakt_add",
            imdb_id=imdb_id,
            media_type=media_type,
        )
        ctx.append(("Agregar a Trakt Watchlist", f"RunPlugin({trakt_url})"))

    return ctx


def render_item_list(router, items, default_media_type="movie"):
    if Config.rt_enabled() and items:
        try:
            router.rt.enrich_items(items)
        except Exception as e:
            log(f"RT enrich error: {e}", level="debug")

    for item in items:
        imdb_id = item.get("imdb_id") or item.get("id", "")
        tmdb_id = item.get("tmdb_id", "")
        title = item.get("name", "Unknown")
        original_title = item.get("original_title", title)
        year = str(item.get("releaseInfo", item.get("year", "")))
        poster = item.get("poster", "")
        plot = item.get("description", "")

        item_type = item.get("type") or default_media_type
        is_series = item_type in ("series", "tv", "show")
        media_type = "series" if is_series else "movie"

        rating = item.get("imdbRating", "")
        rating_tag = ""
        if rating:
            try:
                r = float(rating)
                if r >= 7.5:
                    rating_tag = f" [COLOR gold]({rating})[/COLOR]"
                elif r >= 5.0:
                    rating_tag = f" [COLOR yellow]({rating})[/COLOR]"
                else:
                    rating_tag = f" [COLOR grey]({rating})[/COLOR]"
            except (ValueError, TypeError):
                pass

        rt_score = item.get("rt_score", "")
        rt_tag = router.rt.format_rt_tag(rt_score) if rt_score else ""

        display_title = format_display_title(title, original_title)
        badge = item.get("_audio_badge") or item.get("badge") or ""
        badge_suffix = f" {badge}" if badge else ""

        label = (
            f"{display_title}{badge_suffix} ({year}){rating_tag}{rt_tag}"
            if year
            else f"{display_title}{badge_suffix}{rating_tag}{rt_tag}"
        )
        click = ("tmdb_seasons" if tmdb_id else "seasons") if is_series else "streams"

        fav_id = imdb_id if imdb_id else f"tmdb:{tmdb_id}"
        ctx = make_fav_context(router, fav_id, media_type, title, year, poster, tmdb_id=str(tmdb_id or ""))

        meta_header = []
        if rating:
            meta_header.append(f"Nota: {rating}/10")
        if rt_score:
            meta_header.append(f"Rotten Tomatoes: {rt_score}%")
        if item.get("metascore"):
            meta_header.append(f"Metacritic: {item.get('metascore')}")

        header_str = " | ".join(meta_header)
        extra_lines = []
        if header_str:
            extra_lines.append(header_str)
        if item.get("awards"):
            extra_lines.append(f"Premios: {item.get('awards')}")

        if extra_lines and plot:
            plot = "\n".join(extra_lines) + "\n\n" + plot
        elif extra_lines:
            plot = "\n".join(extra_lines)

        kwargs = {
            "handle": router.handle,
            "label": label,
            "action": click,
            "base_url": router.base_url,
            "poster": poster,
            "fanart": item.get("background", item.get("fanart", "")),
            "plot": plot,
            "year": year,
            "imdb_id": imdb_id,
            "media_type": media_type,
            "context_menu": ctx,
            "title": title,
            "original_title": original_title,
            "rating": rating,
        }
        if tmdb_id:
            kwargs["tmdb_id"] = tmdb_id

        ui.add_directory_item(**kwargs)


def format_dht_stream_labels(streams, resolver):
    """Build consistent Kodi select labels for DHT/trending torrent streams."""
    labels = []
    for stream in streams:
        quality = resolver.get_quality_label(stream)
        seeds = resolver.get_seeds_label(stream)
        size = resolver.get_size_label(stream)
        addon_name = escape_label(clean_text(stream.get("_addon", "")))
        rd_label = resolver.get_rd_label(stream)
        esp_label = resolver.get_spanish_tag(stream)

        stream_title = stream.get("title", "") or stream.get("name", "Unknown")
        line1 = escape_label(clean_text(stream_title.split("\n")[0][:80]))

        parts = []
        if esp_label:
            parts.append(esp_label)
        if rd_label:
            parts.append(rd_label)
        if quality:
            parts.append(quality)
        parts.append(line1)
        if seeds:
            parts.append(seeds)
        if size:
            parts.append(size)
        if addon_name:
            parts.append(f"[{addon_name}]")

        labels.append("  ".join(parts))
    return labels


def build_playback_listitem(title, playable_url, context, chosen_pos=None, saved_dur=0.0):
    """Build a Kodi ListItem with full video metadata and artwork for Player OSD ('i')."""
    ctx = dict(context or {})
    clean_title = clean_text(ctx.get("title") or title or "Video")
    media_type = ctx.get("media_type", "movie")
    li = xbmcgui.ListItem(label=clean_title, path=playable_url)

    info = {
        "title": clean_title,
        "mediatype": "movie" if media_type == "movie" else "episode",
    }
    if media_type == "series":
        if ctx.get("series_title"):
            info["tvshowtitle"] = clean_text(ctx["series_title"])
        if ctx.get("season"):
            try:
                info["season"] = int(ctx["season"])
            except (ValueError, TypeError):
                pass
        if ctx.get("episode"):
            try:
                info["episode"] = int(ctx["episode"])
            except (ValueError, TypeError):
                pass
    elif ctx.get("original_title"):
        info["originaltitle"] = clean_text(ctx["original_title"])

    content_id = ctx.get("content_id") or ctx.get("imdb_id") or ""
    if content_id:
        info["imdbnumber"] = str(content_id).split(":")[0]
    if ctx.get("plot"):
        info["plot"] = clean_text(str(ctx["plot"]))
        info["plotoutline"] = clean_text(str(ctx["plot"])[:240])
    if ctx.get("year"):
        try:
            info["year"] = int(str(ctx["year"])[:4])
        except (ValueError, TypeError):
            pass
    if ctx.get("rating"):
        try:
            info["rating"] = float(ctx["rating"])
        except (ValueError, TypeError):
            pass
    if ctx.get("genres"):
        info["genre"] = ctx["genres"]
    if ctx.get("duration"):
        try:
            dur = int(ctx["duration"])
            if dur > 0:
                info["duration"] = dur
        except (ValueError, TypeError):
            pass
    if ctx.get("director"):
        info["director"] = ctx["director"]
    if ctx.get("aired"):
        info["aired"] = str(ctx["aired"])

    compat.set_video_info(li, info)

    art = {}
    poster_url = ctx.get("poster", "")
    fanart_url = ctx.get("fanart", "")
    thumb_url = ctx.get("thumb", "") or poster_url
    if poster_url:
        art["poster"] = poster_url
        art["icon"] = poster_url
    if thumb_url:
        art["thumb"] = thumb_url
    if fanart_url:
        art["fanart"] = fanart_url
    if art:
        li.setArt(art)

    subs = ctx.get("subtitles") or []
    if subs:
        try:
            li.setSubtitles(subs)
        except Exception:
            pass

    if chosen_pos is not None:
        compat.set_resume_point(li, chosen_pos if chosen_pos > 15 else 0.0, saved_dur)

    return li


def _enrich_playback_metadata(router, imdb_id, media_type, title, stream):
    """Gather cached/API metadata (plot, year, rating, genres, poster, fanart) for Player OSD."""
    season = router.params.get("season", "")
    episode = router.params.get("episode", "")
    series_imdb = router.params.get("series_imdb", "") or imdb_id
    tmdb_id = router.params.get("tmdb_id", "")

    show_title = ""
    if media_type == "series":
        show_title = router.params.get("series_title") or re.sub(r"\s+S\d+E\d+.*$", "", title or "", flags=re.I).strip()

    poster_url = stream.get("_poster", "") or router.params.get("poster", "")
    fanart_url = stream.get("_fanart", "") or router.params.get("fanart", "")
    plot = router.params.get("plot", "")
    year = router.params.get("year", "")
    rating = router.params.get("rating", "")
    genres = router.params.get("genres", "")
    duration = router.params.get("duration", 0)
    original_title = router.params.get("original_title", "")
    director = ""
    aired = ""
    thumb_url = ""

    clean_tt = imdb_id.split(":")[0] if imdb_id and str(imdb_id).startswith("tt") else ""
    try:
        tmdb_media = "movie" if media_type == "movie" else "tv"
        if not tmdb_id and clean_tt and Config.tmdb_enabled():
            found_id, _ = router.tmdb.find_by_imdb_id(clean_tt)
            if found_id:
                tmdb_id = found_id

        if tmdb_id and Config.tmdb_enabled():
            details = router.tmdb.get_details(tmdb_media, tmdb_id)
            if details:
                det_item, raw_det = details
                poster_url = poster_url or det_item.get("poster", "")
                fanart_url = fanart_url or det_item.get("fanart", "")
                plot = plot or det_item.get("description", "")
                year = year or det_item.get("year", "")
                rating = rating or det_item.get("imdbRating", "")
                genres = genres or det_item.get("genres", [])
                duration = duration or det_item.get("duration", 0)
                original_title = original_title or det_item.get("original_title", "")
                if media_type == "series" and not show_title:
                    show_title = det_item.get("title", "")
                if media_type == "series" and season and episode:
                    try:
                        ep_list, _ = router.tmdb.get_tv_episodes(tmdb_id, int(season))
                        ep_match = next((e for e in ep_list if str(e.get("episode")) == str(episode)), None)
                        if ep_match:
                            if ep_match.get("overview"):
                                plot = ep_match["overview"]
                            if ep_match.get("thumbnail"):
                                thumb_url = ep_match["thumbnail"]
                            if ep_match.get("air_date"):
                                aired = ep_match["air_date"]
                    except Exception:
                        pass
                _ = raw_det
    except Exception as e:
        log(f"TMDB playback metadata enrich notice: {e}", level="debug")

    if (not plot or not poster_url or not fanart_url) and clean_tt:
        try:
            stremio_type = "movie" if media_type == "movie" else "series"
            meta = router.stremio.get_meta(stremio_type, clean_tt)
            if isinstance(meta, dict):
                poster_url = poster_url or meta.get("poster", "")
                fanart_url = fanart_url or meta.get("background", "")
                plot = plot or meta.get("description", "")
                year = year or str(meta.get("releaseInfo", "") or "")[:4]
                rating = rating or meta.get("imdbRating", "")
                genres = genres or meta.get("genres") or meta.get("genre") or []
                director = meta.get("director") or ""
                if not original_title:
                    original_title = meta.get("name", "")
        except Exception as e:
            log(f"Stremio meta playback enrich notice: {e}", level="debug")

    return {
        "content_id": imdb_id,
        "media_type": media_type,
        "title": title,
        "original_title": original_title,
        "series_title": show_title,
        "poster": poster_url,
        "thumb": thumb_url or poster_url,
        "fanart": fanart_url,
        "plot": plot,
        "year": year,
        "rating": rating,
        "genres": genres,
        "duration": duration,
        "director": director,
        "aired": aired,
        "imdb_id": series_imdb,
        "tmdb_id": tmdb_id,
        "season": season,
        "episode": episode,
    }


def launch_stream(router, stream, imdb_id, media_type, title, skip_resume_prompt=False, forced_pos=None):
    chosen_pos = None
    saved_dur = 0.0
    if forced_pos is not None:
        try:
            chosen_pos = max(0.0, float(forced_pos))
            resume_data = router.cache.get_resume(imdb_id) if imdb_id else None
            if resume_data:
                saved_dur = float(resume_data.get("duration", 0))
        except Exception:
            chosen_pos = 0.0
    elif Config.resume_enabled() and imdb_id:
        try:
            resume_data = router.cache.get_resume(imdb_id)
            if resume_data and float(resume_data.get("position", 0)) > 15:
                pos = float(resume_data["position"])
                saved_dur = float(resume_data.get("duration", 0))
                if skip_resume_prompt:
                    chosen_pos = pos
                else:
                    pos_int = int(pos)
                    m, s = divmod(pos_int, 60)
                    h, m = divmod(m, 60)
                    time_str = f"{h:d}:{m:02d}:{s:02d}" if h > 0 else f"{m:d}:{s:02d}"

                    opts = [
                        f"Reanudar desde el minuto {time_str}",
                        "Empezar desde el principio",
                    ]
                    choice = xbmcgui.Dialog().select("Reanudar reproducción", opts)
                    if choice == 0:
                        chosen_pos = pos
                    elif choice == 1:
                        chosen_pos = 0.0
                    else:
                        return False
        except Exception as e:
            log(f"Resume prompt check error: {e}", level="debug")

    if chosen_pos is not None:
        router.cache.set("_chosen_resume_pos", chosen_pos, ttl=300)
        router.cache.set("_chosen_resume_id", imdb_id, ttl=300)

    try:
        router.cache.delete("_playback_finished_naturally")
        router.cache.delete("_is_playing_trailer")
    except Exception:
        pass
    router.cache.set("_is_launching_playback", True, ttl=300)
    try:
        if isinstance(stream, dict):
            if router.params.get("season") and not stream.get("_season"):
                stream["_season"] = router.params.get("season")
            if router.params.get("episode") and not stream.get("_episode"):
                stream["_episode"] = router.params.get("episode")
            if chosen_pos is not None and chosen_pos > 30 and saved_dur and saved_dur > chosen_pos:
                stream["_resume_ratio"] = round(float(chosen_pos) / float(saved_dur), 4)

        def _resolve_with_callbacks(on_progress=None, cancel_event=None):
            try:
                return router.resolver.resolve(
                    stream,
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                )
            except TypeError:
                return router.resolver.resolve(stream)

        def _prepare_metadata_and_subs(playable_url, on_progress=None):
            if on_progress is not None:
                try:
                    on_progress(88, "Cargando metadatos y subtitulos...")
                except Exception:
                    pass
            context = _enrich_playback_metadata(router, imdb_id, media_type, title, stream)
            season = context.get("season", "")
            episode = context.get("episode", "")

            try:
                base_imdb = imdb_id.split(":")[0] if ":" in imdb_id else imdb_id
                router.cache.add_history(base_imdb, media_type, title, context.get("poster", ""))
            except Exception:
                pass

            sub_list = []
            local_custom_sub = router.cache.get(f"selected_sub_{imdb_id}")
            if local_custom_sub and os.path.exists(local_custom_sub):
                sub_list.append(local_custom_sub)

            if Config.subs_enabled() and Config.subs_auto_download() and imdb_id:
                try:
                    from resources.lib.subtitles import prepare_subtitles_for_playback
                    auto_subs = prepare_subtitles_for_playback(
                        imdb_id=imdb_id,
                        media_type=media_type,
                        season=season,
                        episode=episode,
                        max_per_lang=1,
                        preferred_release=stream.get("title", ""),
                    )
                    for sp in auto_subs:
                        if sp and sp not in sub_list:
                            sub_list.append(sp)
                except Exception as se:
                    log(f"Auto subtitle prepare notice: {se}", level="debug")

            context["subtitles"] = sub_list
            return playable_url, context, sub_list

        use_progress = (Config.torrent_engine() != "Elementum") or bool(
            isinstance(stream, dict) and stream.get("_debrid_cached")
        )
        if use_progress:
            import threading
            from resources.lib.ui_async import CANCELLED, ProgressReporter, run_cancellable

            cancel_evt = threading.Event()
            reporter = ProgressReporter(8, "Conectando con el motor de reproduccion...")

            def _prepare_worker():
                p_url = _resolve_with_callbacks(
                    on_progress=reporter.set,
                    cancel_event=cancel_evt,
                )
                if not p_url or cancel_evt.is_set():
                    return p_url, None, []
                return _prepare_metadata_and_subs(p_url, on_progress=reporter.set)

            prep_result = run_cancellable(
                _prepare_worker,
                heading=clean_text(title or "Preparando reproduccion"),
                message="Conectando con el motor...",
                reporter=reporter,
                cancel_event=cancel_evt,
            )
            if prep_result is CANCELLED:
                log("Playback preparation cancelled by user", level="info")
                router.cache.delete("_is_launching_playback")
                router.cache.delete("_chosen_resume_pos")
                router.cache.delete("_chosen_resume_id")
                return False
            playable_url, context, sub_list = prep_result
        else:
            playable_url = _resolve_with_callbacks()
            if playable_url:
                playable_url, context, sub_list = _prepare_metadata_and_subs(playable_url)
            else:
                context, sub_list = None, []

        if not playable_url or context is None:
            last_res = getattr(router.resolver, "last_result", None)
            err_detail = getattr(last_res, "error", "") if last_res is not None else ""
            prov_name = getattr(last_res, "provider", "") if last_res is not None else ""
            log(
                f"Playback launch aborted (provider={prov_name or 'N/A'}, reason={err_detail or 'cancelled/None'})",
                level="info",
            )
            router.cache.delete("_is_launching_playback")
            router.cache.delete("_chosen_resume_pos")
            router.cache.delete("_chosen_resume_id")
            if (
                last_res is not None
                and not getattr(last_res, "cancelled_by_user", False)
                and err_detail
            ):
                ui.show_notification(sanitize_user_error(None, err_detail), time=3000)
            return False

        season = context.get("season", "")
        episode = context.get("episode", "")
        show_title = context.get("series_title", "")
        if isinstance(stream, dict):
            sh = str(stream.get("infoHash") or stream.get("info_hash") or "").lower()
            if sh:
                context["info_hash"] = sh
        router.cache.delete("_dropped_stream_hash")

        router.cache.set("_playback_context", context, ttl=7200)
        router.cache.set("_last_played_url", playable_url, ttl=7200)
        if imdb_id and isinstance(stream, dict):
            compact_stream = {
                k: stream[k]
                for k in (
                    "title",
                    "name",
                    "infoHash",
                    "fileIdx",
                    "url",
                    "sources",
                    "_season",
                    "_episode",
                    "_debrid_cached",
                    "_debrid_provider",
                    "seeds",
                    "size",
                )
                if k in stream and stream[k] is not None
            }
            if compact_stream:
                router.cache.set(f"resume_stream:{imdb_id}", compact_stream, ttl=86400 * 60)

        if Config.download_playback_enabled() and Config.download_playback_path():
            try:
                from resources.lib.downloader import start_playback_download
                start_playback_download(
                    playable_url=playable_url,
                    title=title,
                    media_type=media_type,
                    season=season,
                    episode=episode,
                    show_title=show_title,
                    stream_info=stream,
                )
            except Exception as dle:
                log(f"Stream download launch notice: {dle}", level="warning")

        if Config.trakt_enabled() and media_type == "movie":
            try:
                router.trakt.mark_watched(imdb_id.split(":")[0], media_type)
            except Exception:
                pass

        li = build_playback_listitem(
            title=title,
            playable_url=playable_url,
            context=context,
            chosen_pos=chosen_pos,
            saved_dur=saved_dur,
        )

        try:
            window = xbmcgui.Window(10000)
            clean_imdb = imdb_id.split(":")[0] if imdb_id else ""
            window.setProperty("stremio4kodi.current_imdb", clean_imdb)
            window.setProperty("stremio4kodi.current_type", media_type or "movie")
            window.setProperty("stremio4kodi.current_season", str(season or ""))
            window.setProperty("stremio4kodi.current_episode", str(episode or ""))
            window.setProperty("stremio4kodi.current_title", title or "")
            window.setProperty("stremio4kodi.current_poster", context.get("poster", ""))
        except Exception:
            pass

        if playable_url.startswith("plugin://"):
            xbmc.executebuiltin(f'PlayMedia("{playable_url}")')
        else:
            xbmc.Player().play(playable_url, li)
        return True
    except Exception:
        router.cache.delete("_is_launching_playback")
        router.cache.delete("_chosen_resume_pos")
        router.cache.delete("_chosen_resume_id")
        raise


def launch_dht_stream(router, stream, title):
    playable_url = router.resolver.resolve(stream)
    if not playable_url:
        ui.show_notification("No se pudo resolver el torrent.")
        return

    stream_title = clean_text((stream.get("title", "") or stream.get("name", "") or title).split("\n")[0])

    if Config.download_playback_enabled() and Config.download_playback_path():
        try:
            from resources.lib.downloader import start_playback_download
            start_playback_download(
                playable_url=playable_url,
                title=stream_title,
                stream_info=stream,
            )
        except Exception as dle:
            log(f"DHT stream download launch notice: {dle}", level="warning")

    if playable_url.startswith("plugin://"):
        xbmc.executebuiltin(f'PlayMedia("{playable_url}")')
    else:
        li = xbmcgui.ListItem(label=stream_title, path=playable_url)
        compat.set_video_info(li, {"title": stream_title, "mediatype": "video"})
        xbmc.Player().play(playable_url, li)
