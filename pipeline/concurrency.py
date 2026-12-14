"""Bounded concurrency with a real per-task timeout (FR-1.4).

ThreadPoolExecutor cannot abandon a running task: leaving its `with` block waits for every
thread, so one slow source would still hold up the search. Here each task runs in a daemon
thread, gets its own deadline from the moment it *starts*, and is abandoned when that deadline
passes. An abandoned task's late result is discarded; its thread ends on its own once the
HTTP timeouts in tinyfish.py expire.

Workers must not mutate shared objects: they return values and the caller applies them, so a
late, abandoned task can never change data the caller is already using.
"""
import queue
import threading
import time


class TaskTimeout(Exception):
    pass


def bounded_run(fn, items, max_workers, timeout):
    """Yield (item, result, error) as tasks finish, in completion order.

    At most `max_workers` tasks are in flight. `error` is the raised exception, a TaskTimeout,
    or None.
    """
    items = list(items)
    results = queue.Queue()
    running = {}  # index -> start time
    finished = set()
    nxt = 0

    def worker(i, item):
        try:
            results.put((i, fn(item), None))
        except Exception as e:  # surfaced to the caller, never raised in the thread
            results.put((i, None, e))

    while nxt < len(items) or running:
        while nxt < len(items) and len(running) < max(1, max_workers):
            threading.Thread(target=worker, args=(nxt, items[nxt]), daemon=True).start()
            running[nxt] = time.monotonic()
            nxt += 1
        wait = min(running.values()) + timeout - time.monotonic()
        try:
            i, res, err = results.get(timeout=max(wait, 0.01))
        except queue.Empty:
            now = time.monotonic()
            for i, started in list(running.items()):
                if now - started >= timeout:
                    del running[i]
                    finished.add(i)
                    yield items[i], None, TaskTimeout(f"timed out after {timeout:g}s")
            continue
        if i in finished:  # late answer from an abandoned task
            continue
        running.pop(i, None)
        finished.add(i)
        yield items[i], res, err
