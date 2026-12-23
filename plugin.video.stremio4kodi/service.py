# -*- coding: utf-8 -*-
"""
Service — Background monitor for:
  1. Cache cleanup
  2. Resume position tracking (Continue Watching)
  3. Auto-next episode
  4. Auto subtitle search
"""
import json
import os
import shutil
import xbmc
import xbmcgui
import xbmcaddon
import xbmcvfs

from resources.lib.cache import CacheDB
from resources.lib.config import Config
from resources.lib.logger import log

CLEANUP_INTERVAL = 3600  # 1 hour
MONITOR_INTERVAL = 5     # Check playback every 5 seconds


class PlaybackMonitor(xbmc.Player):
    """Monitors active playback for resume tracking and auto-next."""

    def __init__(self, cache):
        super().__init__()
        self.cache = cache
        self._playing = False
        self._subs_searched = False
        self._last_scrobble_time = 0
        self._last_pos = 0.0
        self._last_dur = 0.0
        self._auto_next_lock = False
        self._auto_next_notified = False
        self._auto_next_in_progress = False
        self._last_reopen_time = 0.0
        self._trailer_active = False
        self._intro_segments = {}
        self._skipped_segments = set()

    def onPlayBackStarted(self):
        """Called when playback starts."""
        if self.cache.get("_is_playing_trailer"):
            self._playing = False
            self._trailer_active = True
            try:
                self.cache.delete("_is_playing_trailer")
            except Exception:
                pass
            log("Trailer playback started (isolated from main PlaybackMonitor)", level="info")
            return
        self._trailer_active = False
        self._playing = True
        try:
            self.cache.delete("_is_launching_playback")
            self.cache.delete("_playback_finished_naturally")
        except Exception:
            pass
        self._subs_searched = False
        self._auto_next_lock = False
        self._auto_next_notified = False
        self._auto_next_in_progress = False
        self._last_reopen_time = 0.0
        self._last_pos = 0.0
        self._last_dur = 0.0
        self._intro_segments = {}
        self._skipped_segments = set()
        log("Playback started", level="info")
        self._scrobble("start", 0.0)
        self._apply_player_metadata()
        self._load_intro_segments_async()

        # Enforce user resume choice (handles Kodi internal bookmark conflicts)
        chosen_pos = self.cache.get("_chosen_resume_pos")
        if chosen_pos is not None:
            self.cache.delete("_chosen_resume_pos")
            self.cache.delete("_chosen_resume_id")
            import threading
            def _enforce_position(target_pos):
                try:
                    from resources.lib import compat
                    for _ in range(25):
                        if not self.isPlaying():
                            return
                        if compat.wait_for_abort(0.2):
                            return
                        if not self.isPlaying():
                            return
                        cur = self.getTime()
                        if target_pos == 0.0:
                            if cur > 10:
                                log(f"Kodi jumped to bookmark ({cur:.1f}s), enforcing seek to 0.0s", level="info")
                                self.seekTime(0.0)
                                break
                            elif 0 <= cur <= 5:
                                break
                        elif target_pos > 15:
                            if cur < 5:
                                log(f"Enforcing seek to chosen resume position: {target_pos:.1f}s", level="info")
                                self.seekTime(target_pos)
                                break
                            elif abs(cur - target_pos) < 15:
                                break
                except Exception as e:
                    log(f"Position enforcement notice: {e}", level="debug")

            threading.Thread(target=_enforce_position, args=(float(chosen_pos),), daemon=True).start()

    def _apply_player_metadata(self):
        """Re-apply rich InfoTagVideo + art on active playback (needed when Elementum/PlayMedia strips it)."""
        try:
            context = self.cache.get("_playback_context")
            if not context:
                return
            updater = getattr(self, "updateInfoTag", None)
            if not callable(updater):
                return
            from resources.lib.routes.common import build_playback_listitem
            playing_file = ""
            try:
                playing_file = self.getPlayingFile()
            except Exception:
                pass
            li = build_playback_listitem(
                title=context.get("title", ""),
                playable_url=playing_file or self.cache.get("_last_played_url") or "",
                context=context,
            )
            if self.isPlayingVideo():
                updater(li)
                subs = context.get("subtitles") or []
                last_url = str(self.cache.get("_last_played_url") or "")
                # ListItem.setSubtitles() already attaches subs for direct HTTP/local streams;
                # only push via Player.setSubtitles when PlayMedia (plugin://) stripped ListItem subs.
                if subs and last_url.startswith("plugin://") and hasattr(self, "setSubtitles"):
                    self.setSubtitles(subs[0])
                    if hasattr(self, "showSubtitles"):
                        self.showSubtitles(True)
        except Exception as e:
            log(f"Player metadata refresh notice: {e}", level="debug")

    def _stop_engine_torrents(self):
        """Stop background torrent downloads when user stops playback."""
        if self.cache.get("_is_launching_playback"):
            return

        # If download during playback is enabled, preserve active torrents so they complete the file in the download directory
        if Config.download_playback_enabled() and Config.download_playback_path():
            log("Download during playback is enabled: preserving active torrent downloads on stop", level="info")
            return

        import threading
        def _stop():
            if self.cache.get("_is_launching_playback"):
                return
            import urllib.request, json
            # Clean active AceWeb live session (frees Docker/local AceStream Engine peers immediately)
            try:
                ace_cmd = self.cache.get("acestream:last_command_url")
                if ace_cmd:
                    self.cache.delete("acestream:last_command_url")
                    urllib.request.urlopen(f"{ace_cmd}?method=stop", timeout=1.5)
                    log("Stopped active AceStream AceWeb session on playback stop", level="info")
            except Exception:
                pass

            # Clean active embedded engine torrent session (frees RAM/cache immediately on TV Boxes)
            try:
                import re
                last_url = str(self.cache.get("_last_played_url") or "")
                emb_base = Config.embedded_engine_url()
                if emb_base and last_url.startswith(emb_base):
                    m_ih = re.search(r"/([a-fA-F0-9]{40})/", last_url)
                    if m_ih:
                        from resources.lib.engine import get_supervisor
                        if get_supervisor().remove_torrent(m_ih.group(1), server_url=emb_base):
                            log(f"Cleaned Embedded engine torrent session on stop: {m_ih.group(1)}", level="info")
            except Exception:
                pass

            # Stop Torrest active torrents
            try:
                req = urllib.request.Request("http://127.0.0.1:61235/torrents", headers={"User-Agent": "Kodi"})
                with urllib.request.urlopen(req, timeout=1.5) as r:
                    torrents = json.loads(r.read().decode())
                    for t in torrents:
                        ih = t.get("info_hash")
                        if ih:
                            del_req = urllib.request.Request(f"http://127.0.0.1:61235/torrents/{ih}?delete=true", method="DELETE")
                            urllib.request.urlopen(del_req, timeout=1.5)
                            log(f"Stopped Torrest session: {ih}", level="info")
            except Exception:
                pass

            # Handle Elementum active torrents on stop
            try:
                from resources.lib.config import Config
                elem_req = urllib.request.Request("http://127.0.0.1:65220/torrents/list", headers={"User-Agent": "Kodi"})
                with urllib.request.urlopen(elem_req, timeout=1.5) as r:
                    elem_torrents = json.loads(r.read().decode())
                    for t in elem_torrents:
                        tid = str(t.get("id") or "").lower()
                        if tid:
                            if not Config.download_playback_enabled():
                                del_req = urllib.request.Request(f"http://127.0.0.1:65220/torrents/delete/{tid}?files=false")
                                urllib.request.urlopen(del_req, timeout=1.5)
                                log(f"Cleaned Elementum torrent session on stop: {tid} ({t.get('name', '')})", level="info")
                            elif t.get("status") != "Paused":
                                pause_req = urllib.request.Request(f"http://127.0.0.1:65220/torrents/pause/{tid}")
                                urllib.request.urlopen(pause_req, timeout=1.5)
                                log(f"Paused Elementum torrent on stop: {tid} ({t.get('name', '')})", level="info")

                if not Config.download_playback_enabled():
                    temp_dir = xbmcvfs.translatePath("special://temp/elementum_downloads")
                    if temp_dir and os.path.isdir(temp_dir):
                        for entry in os.listdir(temp_dir):
                            full_p = os.path.join(temp_dir, entry)
                            try:
                                if os.path.isdir(full_p):
                                    shutil.rmtree(full_p, ignore_errors=True)
                                else:
                                    os.remove(full_p)
                            except Exception:
                                pass
            except Exception as e:
                log(f"Notice: Elementum stop cleanup check: {e}", level="debug")

        threading.Thread(target=_stop, daemon=True).start()

    def onPlayBackStopped(self):
        """Called when user stops playback."""
        # If currently launching playback of a stream, ignore stop event for previous media
        if self.cache.get("_is_launching_playback"):
            log("Ignoring onPlayBackStopped during active stream launch", level="debug")
            return

        # If Stremio was not playing, ignore stop event from other sources
        if not self._playing:
            return

        self._save_position()
        self._playing = False
        log("Playback stopped", level="info")
        self._scrobble("stop")
        self._stop_engine_torrents()

    def onPlayBackEnded(self):
        """Called when playback reaches the end."""
        if getattr(self, "_trailer_active", False):
            self._trailer_active = False
            self._playing = False
            return
        self._playing = False
        log("Playback ended", level="info")

        ratio = 0.0
        if self._last_dur > 0:
            ratio = self._last_pos / self._last_dur

        if ratio >= 0.92:
            try:
                ctx = self.cache.get("_playback_context") or {}
                finished_id = ctx.get("content_id") or ctx.get("imdb_id") or "__completed__"
                self.cache.set("_playback_finished_naturally", finished_id, ttl=120)
            except Exception:
                pass
            self._mark_completed()
            self._scrobble("stop", 100.0)
            self._stop_engine_torrents()
            if Config.auto_next_episode() and not self._auto_next_lock:
                self._auto_next_lock = True
                self._try_next_episode()
        else:
            log(f"Playback ended at {ratio*100:.1f}%, preserving resume position", level="info")
            self._save_position()
            self._scrobble("stop", ratio * 100.0)
            # Detect premature HTTP stream drop (EOF well before end on full-length VOD >= 3 min)
            if 0.0 < ratio < 0.85 and self._last_dur >= 180.0:
                self._stop_engine_torrents()
                try:
                    ctx = self.cache.get("_playback_context") or {}
                    dropped_hash = str(ctx.get("info_hash") or "").lower()
                    if dropped_hash:
                        self.cache.set("_dropped_stream_hash", dropped_hash, ttl=900)
                except Exception:
                    pass
                pct_int = max(1, int(ratio * 100))
                try:
                    xbmcgui.Dialog().notification(
                        "Corte de conexion en la fuente",
                        f"Se interrumpio al {pct_int}%. Elige otro enlace para continuar.",
                        xbmcgui.NOTIFICATION_WARNING,
                        4500,
                    )
                except Exception:
                    pass
                if Config.reopen_streams_on_cancel():
                    self._reopen_streams(auto_resume=True)

    def onPlayBackPaused(self):
        self._save_position()
        self._scrobble("pause")

    def onPlayBackResumed(self):
        self._scrobble("start")

    def onPlayBackError(self):
        """Called when Kodi encounters an error attempting to start playback."""
        if self.cache.get("_is_launching_playback"):
            log("Ignoring onPlayBackError during active stream launch", level="debug")
            return
        log("Playback error event detected (metadata timeout or unreachable stream)", level="warning")
        self._playing = False
        self._stop_engine_torrents()
        try:
            xbmcgui.Dialog().notification(
                "Fallo de Reproducción",
                "No se pudieron descargar los metadatos a tiempo.",
                xbmcgui.NOTIFICATION_WARNING,
                4500
            )
        except Exception:
            pass
        if Config.reopen_streams_on_cancel() and not self.cache.get("_is_launching_playback"):
            self._reopen_streams()

    def tick(self):
        """Called periodically from the main service loop."""
        if not self._playing:
            return
        if not self.isPlaying():
            self._playing = False
            return

        try:
            # Auto-search subtitles once
            if not self._subs_searched and Config.subs_auto_search():
                if self.isPlaying() and self.getTime() > 5:
                    self._subs_searched = True
                    # Trigger Kodi's built-in subtitle search
                    xbmc.executebuiltin("ActivateWindow(SubtitleSearch)")
                    log("Auto subtitle search triggered", level="info")

            # Save position periodically
            self._save_position()

            # Periodic Trakt scrobble (every 60 seconds)
            import time
            if time.time() - self._last_scrobble_time > 60:
                self._scrobble("start")

            # Check for IntroDB skip intro / recap
            self._check_skip_segments()

            # Check for auto-next trigger
            if Config.auto_next_episode():
                self._check_auto_next()

        except Exception as e:
            log(f"Monitor tick error: {e}", level="debug")

    def _scrobble(self, action, progress=None):
        """Send scrobble progress to Trakt."""
        try:
            from resources.lib.trakt import Trakt
            trakt = Trakt()
            if not trakt.is_configured():
                return
            context = self.cache.get("_playback_context")
            if not context:
                return
            
            imdb_id = context.get("content_id") or context.get("imdb_id")
            if not imdb_id:
                return
            media_type = context.get("media_type", "movie")
            
            if progress is None:
                try:
                    if self.isPlaying():
                        pos = self.getTime()
                        dur = self.getTotalTime()
                    else:
                        pos = self._last_pos
                        dur = self._last_dur
                    if dur > 0:
                        progress = (pos / dur) * 100
                    else:
                        progress = 0.0
                except Exception:
                    progress = 0.0
            
            progress = max(0.0, min(100.0, float(progress)))
            
            trakt.scrobble_action(action, imdb_id, media_type, progress)
            
            import time
            self._last_scrobble_time = time.time()
        except Exception as e:
            log(f"Trakt scrobble helper error: {e}", level="debug")

    def _save_position(self):
        """Save current playback position for resume."""
        if not Config.resume_enabled():
            return

        try:
            if self.isPlaying():
                pos = self.getTime()
                dur = self.getTotalTime()
            else:
                pos = self._last_pos
                dur = self._last_dur

            if not pos or not dur or dur <= 0 or pos < 15:
                return

            self._last_pos = pos
            self._last_dur = dur

            context = self.cache.get("_playback_context")
            if not context:
                return

            self.cache.save_resume(
                content_id=context.get("content_id", ""),
                media_type=context.get("media_type", "movie"),
                title=context.get("title", ""),
                poster=context.get("poster", ""),
                imdb_id=context.get("imdb_id", ""),
                season=int(context.get("season") or 0),
                episode=int(context.get("episode") or 0),
                position=pos,
                duration=dur,
            )
        except Exception as e:
            log(f"Save position error: {e}", level="debug")

    def _mark_completed(self):
        """Remove from continue watching when fully watched."""
        try:
            context = self.cache.get("_playback_context")
            if context:
                self.cache.remove_resume(context.get("content_id", ""))
        except Exception:
            pass

    def _load_intro_segments_async(self):
        """Fetch TheIntroDB intro/recap timestamps in background for TV episodes."""
        try:
            if Config.skip_intro_mode() == "Desactivado":
                return
            context = self.cache.get("_playback_context")
            if not context or context.get("media_type") != "series":
                return
            imdb_id = context.get("imdb_id") or context.get("content_id") or ""
            tmdb_id = context.get("tmdb_id") or ""
            season = int(context.get("season") or 0)
            episode = int(context.get("episode") or 0)
            if season <= 0 or episode <= 0 or (not imdb_id and not tmdb_id):
                return

            import threading

            def _fetch():
                try:
                    from resources.lib.introdb import fetch_episode_segments
                    segs = fetch_episode_segments(
                        imdb_id=imdb_id,
                        tmdb_id=tmdb_id,
                        season=season,
                        episode=episode,
                        cache=self.cache,
                    )
                    if segs and self._playing:
                        self._intro_segments = segs
                except Exception as exc:
                    log(f"IntroDB background fetch notice: {exc}", level="debug")

            threading.Thread(target=_fetch, name="s4k-introdb", daemon=True).start()
        except Exception as exc:
            log(f"IntroDB init notice: {exc}", level="debug")

    def _check_skip_segments(self):
        """Skip or prompt to skip intro/recap segments when playback enters their window."""
        if not self._intro_segments:
            return
        mode = Config.skip_intro_mode()
        if mode == "Desactivado":
            return
        try:
            if not self.isPlaying():
                return
            pos = self.getTime()
            from resources.lib.introdb import find_active_segment
            hit = find_active_segment(
                self._intro_segments,
                pos,
                skipped_types=self._skipped_segments,
                allow_recap=Config.skip_recap_enabled(),
            )
            if not hit:
                return
            seg_type, _start_sec, end_sec = hit
            self._skipped_segments.add(seg_type)
            label = "Resumen" if seg_type == "recap" else "Intro"

            if mode == "Auto":
                self.seekTime(end_sec)
                log(f"Auto-skipped {seg_type} to {end_sec:.1f}s", level="info")
                try:
                    xbmcgui.Dialog().notification(
                        "TheIntroDB",
                        f"{label} omitida",
                        xbmcgui.NOTIFICATION_INFO,
                        2500,
                    )
                except Exception:
                    pass
            elif mode == "Preguntar":
                mins = int(end_sec // 60)
                secs = int(end_sec % 60)
                confirmed = xbmcgui.Dialog().yesno(
                    f"Saltar {label.lower()}",
                    f"Omitir {label.lower()} y avanzar a {mins}:{secs:02d}?",
                )
                if confirmed and self.isPlaying():
                    self.seekTime(end_sec)
                    log(f"User-skipped {seg_type} to {end_sec:.1f}s", level="info")
        except Exception as exc:
            log(f"IntroDB skip check notice: {exc}", level="debug")

    def _check_auto_next(self):
        """Check if we should trigger auto-next episode."""
        if self._auto_next_notified:
            return
        try:
            if not self.isPlaying():
                return
            pos = self.getTime()
            dur = self.getTotalTime()
            if dur <= 0:
                return

            percent = (pos / dur) * 100
            threshold = Config.auto_next_percent()

            if percent >= threshold:
                self._auto_next_notified = True
                context = self.cache.get("_playback_context")
                if context and context.get("media_type") == "series":
                    ep = int(context.get("episode") or 0)
                    if ep > 0:
                        # Show notification about next episode
                        next_ep = ep + 1
                        title = context.get("title", "")
                        ui_note = f"Siguiente: Episodio {next_ep}"
                        xbmcgui.Dialog().notification(
                            "Auto-Next", ui_note,
                            xbmcgui.NOTIFICATION_INFO, 5000
                        )
        except Exception:
            pass

    def _try_next_episode(self):
        """Try to play the next episode after current one ends."""
        if self._auto_next_in_progress:
            return
        self._auto_next_in_progress = True
        try:
            context = self.cache.get("_playback_context")
            if not context or context.get("media_type") != "series":
                return

            imdb_id = context.get("imdb_id", "")
            season = int(context.get("season") or 0)
            episode = int(context.get("episode") or 0)

            if not imdb_id or not season or not episode:
                return

            next_ep = episode + 1
            next_id = f"{imdb_id}:{season}:{next_ep}"

            # Check if next episode exists by looking for streams
            from resources.lib.stremio import StremioClient
            client = StremioClient()
            streams = client.get_streams("series", next_id)

            if streams:
                log(f"Auto-next: playing S{season:02d}E{next_ep:02d}", level="info")

                # Build plugin URL for next episode
                base = f"plugin://{Config.ADDON_ID}"
                title = context.get("title", "").rsplit(" S", 1)[0]
                next_title = f"{title} S{season:02d}E{next_ep:02d}"

                # Ask user with a responsive 10-second countdown (cancels in <=0.25s)
                from resources.lib.ui_async import confirm_next_episode_countdown
                if not confirm_next_episode_countdown(next_title, seconds=10):
                    return

                # Navigate to streams for next episode
                url = (
                    f"{base}?action=streams"
                    f"&imdb_id={next_id}&media_type=series"
                    f"&title={next_title}"
                    f"&series_imdb={imdb_id}"
                    f"&season={season}&episode={next_ep}"
                )
                xbmc.executebuiltin(f"Container.Update({url})")

            else:
                log(f"Auto-next: no streams for S{season:02d}E{next_ep:02d}", level="info")

        except Exception as e:
            log(f"Auto-next error: {e}", level="error")
        finally:
            self._auto_next_in_progress = False

    def _reopen_streams(self, auto_resume: bool = False):
        """Reopen streams selection dialog after premature stop or cancellation."""
        if self.cache.get("_is_launching_playback"):
            return
        import time
        if time.time() - getattr(self, "_last_reopen_time", 0) < 5.0:
            return
        self._last_reopen_time = time.time()

        try:
            context = self.cache.get("_playback_context")
            if not context:
                return

            media_type = context.get("media_type", "movie")
            if media_type not in ["movie", "series"]:
                return

            content_id = context.get("content_id", "")
            finished_id = self.cache.get("_playback_finished_naturally")
            if finished_id and finished_id in (content_id, "__completed__"):
                log("Skipping stream reopen after natural playback completion", level="info")
                return
            title = context.get("title", "")
            series_imdb = context.get("imdb_id", "")
            season = context.get("season", "")
            episode = context.get("episode", "")
            poster = context.get("poster", "")

            if not content_id and not title:
                return

            from urllib.parse import quote
            base = f"plugin://{Config.ADDON_ID}"
            url = (
                f"{base}?action=streams"
                f"&imdb_id={content_id}&media_type={media_type}"
                f"&title={quote(title)}"
                f"&series_imdb={series_imdb}"
                f"&season={season}&episode={episode}"
                f"&poster={quote(poster)}"
            )
            if auto_resume:
                url += "&skip_resume_prompt=true"

            log("Reopening streams list after stopped/cancelled playback", level="info")
            def _delayed_open():
                from resources.lib import compat
                if compat.wait_for_abort(1.0):
                    return
                if not self.cache.get("_is_launching_playback") and not self._playing and not self.isPlaying():
                    xbmc.executebuiltin(f"Container.Update({url})")

            import threading
            threading.Thread(target=_delayed_open, daemon=True).start()
        except Exception as e:
            log(f"Reopen streams error: {e}", level="debug")


class StremioService(xbmc.Monitor):
    """Main service: runs cache cleanup and playback monitor."""

    def __init__(self):
        super().__init__()
        self.cache = CacheDB()
        self.player = PlaybackMonitor(self.cache)
        log("Service v2 started", level="info")

    def _clean_abandoned_torrents(self):
        """Clean leftover torrents from previous sessions if Kodi is not currently playing."""
        if xbmc.Player().isPlaying():
            return
        import urllib.request, json
        # Clean Torrest
        try:
            req = urllib.request.Request("http://127.0.0.1:61235/torrents", headers={"User-Agent": "Kodi"})
            with urllib.request.urlopen(req, timeout=1.5) as r:
                torrents = json.loads(r.read().decode())
                for t in torrents:
                    ih = t.get("info_hash")
                    if ih:
                        del_req = urllib.request.Request(f"http://127.0.0.1:61235/torrents/{ih}?delete=true", method="DELETE")
                        urllib.request.urlopen(del_req, timeout=1.5)
                        log(f"Auto-cleaned abandoned Torrest session: {ih}", level="info")
        except Exception:
            pass

        # Clean/pause leftover Elementum background torrents on startup when nothing is playing
        try:
            from resources.lib.config import Config
            keep_dl = Config.download_playback_enabled()
            elem_req = urllib.request.Request("http://127.0.0.1:65220/torrents/list", headers={"User-Agent": "Kodi"})
            with urllib.request.urlopen(elem_req, timeout=1.5) as r:
                elem_torrents = json.loads(r.read().decode())
                for t in elem_torrents:
                    tid = t.get("id")
                    if not tid:
                        continue
                    status = str(t.get("status") or "")
                    if not keep_dl:
                        del_req = urllib.request.Request(f"http://127.0.0.1:65220/torrents/delete/{tid}?files=false")
                        urllib.request.urlopen(del_req, timeout=1.5)
                        log(f"Cleaned leftover Elementum torrent on startup: {tid} ({t.get('name', '')})", level="info")
                    elif status != "Paused":
                        pause_req = urllib.request.Request(f"http://127.0.0.1:65220/torrents/pause/{tid}")
                        urllib.request.urlopen(pause_req, timeout=1.5)
                        log(f"Paused Elementum torrent on startup: {tid} ({t.get('name', '')})", level="info")
        except Exception:
            pass

        # Purge orphaned temporary streaming files when Kodi is idle and download mode is off
        try:
            from resources.lib.config import Config
            if not Config.download_playback_enabled():
                temp_dir = xbmcvfs.translatePath("special://temp/elementum_downloads")
                if temp_dir and os.path.isdir(temp_dir):
                    cleaned = 0
                    for entry in os.listdir(temp_dir):
                        full_p = os.path.join(temp_dir, entry)
                        try:
                            if os.path.isdir(full_p):
                                shutil.rmtree(full_p, ignore_errors=True)
                            else:
                                os.remove(full_p)
                            cleaned += 1
                        except Exception:
                            pass
                    if cleaned:
                        log(f"Cleaned {cleaned} orphaned item(s) in elementum_downloads", level="info")
        except Exception:
            pass

    def _configure_kodi_subtitles_default(self):
        """Ensure Kodi uses Stremio OpenSubtitles as default subtitle service if unset."""
        try:
            res_movie = xbmc.executeJSONRPC('{"jsonrpc": "2.0", "method": "Settings.GetSettingValue", "params": {"setting": "subtitles.movie"}, "id": 1}')
            data_movie = json.loads(res_movie) if res_movie else {}
            val_movie = data_movie.get("result", {}).get("value", "")

            res_tv = xbmc.executeJSONRPC('{"jsonrpc": "2.0", "method": "Settings.GetSettingValue", "params": {"setting": "subtitles.tv"}, "id": 2}')
            data_tv = json.loads(res_tv) if res_tv else {}
            val_tv = data_tv.get("result", {}).get("value", "")

            if not val_movie:
                xbmc.executeJSONRPC('{"jsonrpc": "2.0", "method": "Settings.SetSettingValue", "params": {"setting": "subtitles.movie", "value": "plugin.video.stremio4kodi"}, "id": 3}')
                log("Configured Kodi default movie subtitle service to plugin.video.stremio4kodi", level="info")

            if not val_tv:
                xbmc.executeJSONRPC('{"jsonrpc": "2.0", "method": "Settings.SetSettingValue", "params": {"setting": "subtitles.tv", "value": "plugin.video.stremio4kodi"}, "id": 4}')
                log("Configured Kodi default TV subtitle service to plugin.video.stremio4kodi", level="info")
        except Exception as e:
            log(f"Notice: Kodi subtitle settings config: {e}", level="debug")

    def _start_embedded_engine_bg(self):
        """Boot the embedded engine silently in background when Integrado/Auto is active."""
        try:
            if Config.torrent_engine() not in ("Integrado", "Auto"):
                return
            import threading

            def _boot():
                try:
                    from resources.lib.engine import get_supervisor
                    profile_dir, cache_root = Config.embedded_engine_dirs()
                    get_supervisor().ensure_running(
                        profile_dir=profile_dir,
                        cache_root=cache_root,
                        addon_id=Config.ADDON_ID,
                        server_url=Config.embedded_engine_url(),
                        download_if_missing=True,
                        memory_cache_mb=Config.embedded_cache_mb(),
                    )
                except Exception as exc:
                    log(f"Embedded engine startup notice: {exc}", level="debug")

            threading.Thread(target=_boot, name="s4k-embedded-boot", daemon=True).start()
        except Exception:
            pass

    def run(self):
        # Initial cleanup, Kodi FileCache optimization, and embedded engine bootstrap
        if not self.waitForAbort(2):
            try:
                from resources.lib import dependencies
                dependencies.ensure_kodi_stream_cache()
            except Exception as exc:
                log(f"Stream cache tune notice: {exc}", level="debug")
            self._start_embedded_engine_bg()
        if not self.waitForAbort(3):
            self._clean_abandoned_torrents()
            self._configure_kodi_subtitles_default()

        tick_counter = 0
        while not self.abortRequested():
            if self.waitForAbort(MONITOR_INTERVAL):
                break

            # Playback monitor tick
            try:
                self.player.tick()
            except Exception:
                pass

            # Cache cleanup and torrent watchdog every hour
            tick_counter += 1
            if tick_counter >= (CLEANUP_INTERVAL // MONITOR_INTERVAL):
                tick_counter = 0
                try:
                    self._clean_abandoned_torrents()
                    removed = self.cache.cleanup_expired()
                    if removed > 0:
                        log(f"Cache cleanup: {removed} entries removed", level="info")
                except Exception:
                    pass

        try:
            from resources.lib.engine import get_supervisor
            get_supervisor().stop()
        except Exception:
            pass
        log("Service stopped", level="info")


if __name__ == "__main__":
    try:
        service = StremioService()
        service.run()
    except Exception as e:
        try:
            import xbmc
            xbmc.log(f"[Stremio4Kodi] Service error: {e}", xbmc.LOGERROR)
        except Exception:
            pass
