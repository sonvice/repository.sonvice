# -*- coding: utf-8 -*-
"""
UI — Helper functions for building Kodi ListItems and dialogs.

Centralizes ListItem construction using compat (Kodi 19-22) and textutil
sanitization so external metadata/labels never render broken glyphs or markup.
"""
from urllib.parse import urlencode

import xbmcgui
import xbmcplugin

from resources.lib import compat
from resources.lib.logger import log
from resources.lib.textutil import clean_text, escape_label


def build_url(base_url, **params):
    """Build a plugin:// URL with query parameters."""
    return f"{base_url}?{urlencode(params)}"


def add_directory_item(
    handle,
    label,
    action,
    base_url,
    is_folder=True,
    icon="DefaultFolder.png",
    fanart="",
    poster="",
    plot="",
    year="",
    imdb_id="",
    media_type="",
    context_menu=None,
    is_playable=None,
    **extra_params,
):
    """
    Add a navigable directory item (folder or playable).
    """
    rating = extra_params.pop("rating", "")
    genres = extra_params.pop("genres", "")
    trailer = extra_params.pop("trailer", "")

    params = {"action": action}
    if imdb_id:
        params["imdb_id"] = imdb_id
    if media_type:
        params["media_type"] = media_type
    params.update(extra_params)

    url = build_url(base_url, **params)

    # Strip emojis/unsupported glyphs while preserving intentional [COLOR]/[B] UI tags
    safe_label = clean_text(label) if label else ""
    li = xbmcgui.ListItem(label=safe_label)

    art = {"icon": icon}
    if poster:
        art["thumb"] = poster
        art["poster"] = poster
    if fanart:
        art["fanart"] = fanart
    li.setArt(art)

    info = {}
    if plot:
        info["plot"] = clean_text(str(plot))
    if year:
        try:
            info["year"] = int(str(year)[:4])
        except (ValueError, TypeError):
            pass
    if media_type in ("movie", "series", "tvshow"):
        info["mediatype"] = "movie" if media_type == "movie" else "tvshow"
    if imdb_id:
        info["imdbnumber"] = str(imdb_id)
    if rating:
        try:
            info["rating"] = float(rating)
        except (ValueError, TypeError):
            pass
    if genres:
        genre_list = [g.strip() for g in str(genres).split(",") if g.strip()]
        if genre_list:
            info["genre"] = genre_list

    if not trailer and action in ("streams", "seasons", "tmdb_seasons", "resume_play"):
        t_tmdb = str(extra_params.get("tmdb_id") or "")
        if imdb_id or t_tmdb:
            tr_params = {
                "action": "play_trailer",
                "media_type": "series" if media_type in ("series", "tvshow") else "movie",
                "title": extra_params.get("title") or safe_label,
            }
            if imdb_id:
                tr_params["imdb_id"] = imdb_id
            if t_tmdb:
                tr_params["tmdb_id"] = t_tmdb
            if poster:
                tr_params["poster"] = poster
            trailer = build_url(base_url, **tr_params)
    if trailer:
        info["trailer"] = trailer

    if info:
        try:
            compat.set_video_info(li, info)
        except Exception as e:
            log(f"InfoTag error (non-fatal): {e}", level="debug")

    if context_menu:
        li.addContextMenuItems(context_menu)

    if is_playable is None:
        is_playable = not is_folder
    li.setProperty("IsPlayable", "true" if is_playable else "false")

    xbmcplugin.addDirectoryItem(
        handle=handle,
        url=url,
        listitem=li,
        isFolder=is_folder,
    )


def add_stream_item(
    handle,
    stream,
    base_url,
    resolver,
    imdb_id,
    media_type,
    meta_title="",
):
    """Add a playable stream item with quality/seeds labels."""
    quality = resolver.get_quality_label(stream)
    seeds = resolver.get_seeds_label(stream)
    size = resolver.get_size_label(stream)

    title = stream.get("title", "") or stream.get("name", "Unknown source")
    title_short = escape_label(clean_text(title.split("\n")[0][:80]))

    addon_name = escape_label(clean_text(stream.get("_addon", "")))
    label_parts = [quality, title_short]
    if seeds:
        label_parts.append(seeds)
    if size:
        label_parts.append(f"[COLOR silver]{size}[/COLOR]")
    if addon_name:
        label_parts.append(f"[COLOR grey][{addon_name}][/COLOR]")

    label = "  ".join(p for p in label_parts if p)

    url = build_url(
        base_url,
        action="play",
        imdb_id=imdb_id,
        media_type=media_type,
        stream_idx="__IDX__",
        title=meta_title,
    )

    li = xbmcgui.ListItem(label=label)
    li.setProperty("IsPlayable", "true")
    compat.set_video_info(li, {"plot": clean_text(title)})

    xbmcplugin.addDirectoryItem(
        handle=handle,
        url=url,
        listitem=li,
        isFolder=False,
    )


def end_directory(
    handle,
    content_type="videos",
    sort_methods=None,
    update_listing=False,
    cache_to_disc=True,
    succeeded=True,
):
    """Finalize the directory listing."""
    if handle is None or int(handle) < 0:
        return
    if content_type:
        try:
            xbmcplugin.setContent(handle, content_type)
        except Exception:
            pass

    if sort_methods:
        for method in sort_methods:
            try:
                xbmcplugin.addSortMethod(handle, method)
            except Exception:
                pass
    else:
        try:
            xbmcplugin.addSortMethod(handle, xbmcplugin.SORT_METHOD_UNSORTED)
        except Exception:
            pass

    try:
        xbmcplugin.endOfDirectory(
            handle,
            succeeded=succeeded,
            updateListing=update_listing,
            cacheToDisc=cache_to_disc,
        )
    except Exception as e:
        log(f"endOfDirectory error: {e}", level="debug")


def show_notification(
    message,
    heading="Stremio4Kodi",
    icon=xbmcgui.NOTIFICATION_INFO,
    time=3000,
):
    """Display a Kodi notification popup without emojis."""
    xbmcgui.Dialog().notification(
        clean_text(heading),
        clean_text(str(message)),
        icon,
        time,
    )


def show_ok_dialog(heading, message):
    xbmcgui.Dialog().ok(clean_text(heading), clean_text(str(message)))


def show_yesno(heading, message):
    """Show a yes/no confirmation dialog. Returns True if Yes."""
    return xbmcgui.Dialog().yesno(clean_text(heading), clean_text(str(message)))


def show_input(heading="Buscar", input_type=xbmcgui.INPUT_ALPHANUM):
    """Show a keyboard input dialog and return the text."""
    return xbmcgui.Dialog().input(clean_text(heading), type=input_type)


def show_select(heading, options, preselect=-1):
    """Show a selection dialog. Returns selected index or -1."""
    clean_opts = [clean_text(str(o)) for o in options]
    if preselect is not None and int(preselect) >= 0:
        return xbmcgui.Dialog().select(clean_text(heading), clean_opts, preselect=int(preselect))
    return xbmcgui.Dialog().select(clean_text(heading), clean_opts)


def show_progress(heading, message=""):
    """Create and return a progress dialog."""
    dialog = xbmcgui.DialogProgress()
    dialog.create(clean_text(heading), clean_text(str(message)))
    return dialog
