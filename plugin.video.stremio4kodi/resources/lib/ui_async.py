# -*- coding: utf-8 -*-
"""
Responsive Kodi dialog helpers for cancellable background work and countdowns.

Runs blocking I/O on a daemon worker thread while polling Kodi's DialogProgress
and Monitor.waitForAbort every ~100ms so pressing Back cancels promptly instead
of freezing the TV remote until HTTP timeouts expire.
"""
import threading

import xbmcgui

from resources.lib import compat
from resources.lib.textutil import clean_text

CANCELLED = object()


def run_cancellable(func, heading, message="", poll_interval=0.1):
    """Run ``func()`` in a daemon thread with a cancellable DialogProgress.

    Returns ``CANCELLED`` if the user presses Cancel/Back or Kodi is shutting down,
    re-raises any exception raised by ``func``, or returns ``func()``'s return value.
    """
    done = threading.Event()
    result_box = {"value": None, "error": None}

    def _worker():
        try:
            result_box["value"] = func()
        except Exception as exc:
            result_box["error"] = exc
        finally:
            done.set()

    worker = threading.Thread(target=_worker, name="s4k-ui-async", daemon=True)
    worker.start()

    dlg = xbmcgui.DialogProgress()
    clean_heading = clean_text(heading) or "Stremio4Kodi"
    clean_msg = clean_text(message)
    dlg.create(clean_heading, clean_msg)

    tick = 0
    try:
        while not done.is_set():
            if compat.abort_requested() or dlg.iscanceled():
                return CANCELLED
            pct = 15 + ((tick * 7) % 75)
            dlg.update(pct, clean_msg)
            tick += 1
            if compat.wait_for_abort(poll_interval):
                return CANCELLED
        dlg.update(100, clean_msg)
    finally:
        try:
            dlg.close()
        except Exception:
            pass

    if result_box["error"] is not None:
        raise result_box["error"]
    return result_box["value"]


def confirm_next_episode_countdown(next_title, seconds=10, step=0.25):
    """Show a cancellable countdown dialog before auto-playing the next episode.

    Uses short ``compat.wait_for_abort`` slices so Back/Cancel reacts within ~0.25s.
    Returns ``True`` when the countdown finishes, ``False`` if cancelled or aborted.
    """
    total = max(1, int(seconds))
    slice_sec = max(0.05, float(step))
    steps_per_sec = max(1, int(round(1.0 / slice_sec)))
    total_steps = total * steps_per_sec
    safe_title = clean_text(next_title) or "Siguiente episodio"

    dlg = xbmcgui.DialogProgress()
    dlg.create("Siguiente Episodio", f"Reproduciendo {safe_title} en {total}s...")
    try:
        for i in range(total_steps):
            if compat.abort_requested() or dlg.iscanceled():
                return False
            if compat.wait_for_abort(slice_sec):
                return False
            if dlg.iscanceled():
                return False
            elapsed_steps = i + 1
            remaining = max(0, total - (elapsed_steps // steps_per_sec))
            percent = min(100, int((elapsed_steps / float(total_steps)) * 100))
            dlg.update(percent, f"Reproduciendo {safe_title} en {remaining}s...")
        return True
    finally:
        try:
            dlg.close()
        except Exception:
            pass
