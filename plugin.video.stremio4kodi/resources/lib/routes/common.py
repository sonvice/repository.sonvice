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
from resources.lib.textutil import clean_text, escape_label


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
    ctx = [(fav_label, f"RunPlugin({fav_url})")]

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
        ctx = make_fav_context(router, fav_id, media_type, title, year, poster)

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


def launch_stream(router, stream, imdb_id, media_type, title):
    chosen_pos = None
    saved_dur = 0.0
    if Config.resume_enabled() and imdb_id:
        try:
            resume_data = router.cache.get_resume(imdb_id)
            if resume_data and float(resume_data.get("position", 0)) > 15:
                pos = float(resume_data["position"])
                saved_dur = float(resume_data.get("duration", 0))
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
                    return
        except Exception as e:
            log(f"Resume prompt check error: {e}", level="debug")

    if chosen_pos is not None:
        router.cache.set("_chosen_resume_pos", chosen_pos, ttl=300)
        router.cache.set("_chosen_resume_id", imdb_id, ttl=300)

    router.cache.set("_is_launching_playback", True, ttl=60)
    try:
        playable_url = router.resolver.resolve(stream)
        if not playable_url:
            log("Playback launch aborted (stream resolution returned None or cancelled)", level="info")
            router.cache.delete("_is_launching_playback")
            router.cache.delete("_chosen_resume_pos")
            router.cache.delete("_chosen_resume_id")
            return

        try:
            base_imdb = imdb_id.split(":")[0] if ":" in imdb_id else imdb_id
            router.cache.add_history(base_imdb, media_type, title, stream.get("_poster", ""))
        except Exception:
            pass

        season = router.params.get("season", "")
        episode = router.params.get("episode", "")
        series_imdb = router.params.get("series_imdb", "") or imdb_id

        show_title = ""
        if media_type == "series":
            show_title = router.params.get("series_title") or re.sub(r"\s+S\d+E\d+.*$", "", title, flags=re.I).strip()

        context = {
            "content_id": imdb_id,
            "media_type": media_type,
            "title": title,
            "series_title": show_title,
            "poster": stream.get("_poster", "") or router.params.get("poster", ""),
            "imdb_id": series_imdb,
            "season": season,
            "episode": episode,
        }
        router.cache.set("_playback_context", context, ttl=7200)
        router.cache.set("_last_played_url", playable_url, ttl=7200)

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

        sub_list = []
        local_custom_sub = router.cache.get(f"selected_sub_{imdb_id}")
        if local_custom_sub and os.path.exists(local_custom_sub):
            sub_list.append(local_custom_sub)

        li = xbmcgui.ListItem(label=clean_text(title), path=playable_url)
        info = {
            "title": clean_text(title),
            "mediatype": "movie" if media_type == "movie" else "episode",
        }
        if media_type == "series":
            if show_title:
                info["tvshowtitle"] = clean_text(show_title)
            if season:
                try:
                    info["season"] = int(season)
                except (ValueError, TypeError):
                    pass
            if episode:
                try:
                    info["episode"] = int(episode)
                except (ValueError, TypeError):
                    pass
        elif router.params.get("original_title"):
            info["originaltitle"] = clean_text(router.params.get("original_title"))

        if imdb_id:
            info["imdbnumber"] = imdb_id.split(":")[0]

        compat.set_video_info(li, info)

        art = {}
        poster_url = stream.get("_poster") or router.params.get("poster", "")
        if poster_url:
            art["poster"] = poster_url
            art["thumb"] = poster_url
            art["icon"] = poster_url
        if art:
            li.setArt(art)

        if sub_list:
            try:
                li.setSubtitles(sub_list)
            except Exception:
                pass

        if chosen_pos is not None:
            compat.set_resume_point(li, chosen_pos if chosen_pos > 15 else 0.0, saved_dur)

        try:
            window = xbmcgui.Window(10000)
            clean_imdb = imdb_id.split(":")[0] if imdb_id else ""
            window.setProperty("stremio4kodi.current_imdb", clean_imdb)
            window.setProperty("stremio4kodi.current_type", media_type or "movie")
            window.setProperty("stremio4kodi.current_season", str(season or ""))
            window.setProperty("stremio4kodi.current_episode", str(episode or ""))
            window.setProperty("stremio4kodi.current_title", title or "")
        except Exception:
            pass

        if playable_url.startswith("plugin://"):
            xbmc.executebuiltin(f'PlayMedia("{playable_url}")')
        else:
            xbmc.Player().play(playable_url, li)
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
