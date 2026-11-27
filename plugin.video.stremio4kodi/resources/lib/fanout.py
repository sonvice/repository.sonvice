# -*- coding: utf-8 -*-
"""
Bounded, ordered fan-out over daemon threads (pure Python, no xbmc* imports).

Avoids concurrent.futures.ThreadPoolExecutor because Python's thread pool
registers an atexit handler that joins every worker on interpreter exit,
which can stall Kodi's 5-second script shutdown timeout when an HTTP request
is still pending.
"""
import queue
import threading


def map_bounded(fn, items, max_workers=4):
    """Run fn(item) across at most max_workers daemon threads and return results in input order."""
    items = list(items)
    if not items:
        return []

    workers = max(1, min(len(items), int(max_workers or 1)))
    work = queue.Queue()
    for index, item in enumerate(items):
        work.put((index, item))
    done = queue.Queue()

    def _worker():
        while True:
            try:
                index, item = work.get_nowait()
            except queue.Empty:
                return
            try:
                done.put((index, True, fn(item)))
            except BaseException as exc:
                done.put((index, False, exc))

    for idx in range(workers):
        t = threading.Thread(target=_worker, name=f"s4k-fanout-{idx}", daemon=True)
        t.start()

    outcomes = [None] * len(items)
    for _ in items:
        index, ok, value = done.get()
        outcomes[index] = (ok, value)

    results = []
    for ok, value in outcomes:
        if not ok:
            raise value
        results.append(value)
    return results


def collect_bounded(fn, items, max_workers=4, on_error=None):
    """Run fn(item) in parallel and return successful results in input order, ignoring per-item failures."""
    items = list(items)
    if not items:
        return []

    def _safe(item):
        try:
            return True, fn(item)
        except Exception as exc:
            if on_error is not None:
                try:
                    on_error(item, exc)
                except Exception:
                    pass
            return False, None

    outcomes = map_bounded(_safe, items, max_workers=max_workers)
    return [val for ok, val in outcomes if ok]
