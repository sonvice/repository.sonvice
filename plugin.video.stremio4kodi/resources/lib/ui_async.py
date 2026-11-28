# -*- coding: utf-8 -*-
"""
Responsive Kodi dialog helpers for cancellable background work and countdowns.

Runs blocking I/O on a daemon worker thread while polling Kodi's DialogProgress
and Monitor.waitForAbort every ~100ms so pressing Back cancels promptly instead
of freezing the TV remote until HTTP timeouts expire.
"""
import math
import threading
import time

import xbmcgui

from resources.lib import compat
from resources.lib.textutil import clean_text

CANCELLED = object()


class ProgressReporter:
    """Thread-safe monotonic progress and status carrier for run_cancellable."""

    def __init__(self, initial_percent=5, initial_message=""):
        self._lock = threading.Lock()
        self._percent = max(0, min(95, int(initial_percent)))
        self._message = clean_text(initial_message)

    def set(self, percent, message=None):
        with self._lock:
            pct = max(0, min(95, int(percent)))
            if pct > self._percent:
                self._percent = pct
            if message is not None:
                self._message = clean_text(message)

    def snapshot(self):
        with self._lock:
            return self._percent, self._message


def run_cancellable(func, heading, message="", poll_interval=0.1, reporter=None, cancel_event=None):
    """Run ``func()`` in a daemon thread with a cancellable, strictly monotonic DialogProgress.

    Uses a smooth asymptotic curve combined with optional ``ProgressReporter`` updates so
    the progress bar never jumps backward or loops repeatedly, reaching 100% only on finish.
    If ``cancel_event`` is provided, sets it immediately when the user cancels.
    Returns ``CANCELLED`` if cancelled/aborted, re-raises worker exceptions, or returns result.
    """
    done = threading.Event()
    result_box = {"value": None, "error": None}
    tracker = reporter if reporter is not None else ProgressReporter(5, message)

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
    base_msg = clean_text(message)
    dlg.create(clean_heading, base_msg)

    start_ts = time.monotonic()
    shown_pct = 5
    try:
        while not done.is_set():
            if compat.abort_requested() or dlg.iscanceled():
                if cancel_event is not None:
                    cancel_event.set()
                return CANCELLED
            elapsed = time.monotonic() - start_ts
            # Smooth asymptotic curve 5% -> 90% (~4.5s half-life) that never rewinds
            auto_pct = min(90, int(5 + 85 * (1.0 - math.exp(-elapsed / 4.5))))
            rep_pct, rep_msg = tracker.snapshot()
            target_pct = max(shown_pct, auto_pct, rep_pct)
            shown_pct = min(95, target_pct)
            dlg.update(shown_pct, rep_msg or base_msg)
            if done.wait(timeout=poll_interval):
                break
            if compat.abort_requested():
                if cancel_event is not None:
                    cancel_event.set()
                return CANCELLED
        _, final_msg = tracker.snapshot()
        dlg.update(100, final_msg or base_msg)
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
