"""One bounded queue and one SQLite writer per recorder."""

import queue
import threading
import time
from collections import Counter

from .contract import require


class Writer:
    def __init__(self, store, size, health):
        require(type(size) is int and size > 0, "bad_queue_size")
        self.store = store
        self.queue = queue.Queue(size)
        self.health = health
        self.counters = Counter()
        self.losses = Counter()
        self.lock = threading.Lock()
        self.closed = False
        self.worker = threading.Thread(target=self._work, name="agent-feedback", daemon=True)
        self.worker.start()

    def notice(self, code, count=1):
        with self.lock:
            self.counters[code] += count
        if self.health:
            try:
                self.health(code, count)
            except Exception:
                pass

    def drop(self, rid, code):
        with self.lock:
            self.losses[rid] += 1
        self.notice(code)

    def submit(self, e):
        try:
            with self.lock:
                if self.closed:
                    return False
                self.queue.put_nowait(e)
            # Let SQLite reclaim the GIL during bursts, without waiting for free space.
            if isinstance(e, dict) and self.queue.qsize() > self.queue.maxsize // 3:
                time.sleep(0)
            return True
        except queue.Full:
            self.drop(e[0] if isinstance(e, tuple) else e["run_id"], "queue_full")
            return False

    def _work(self):
        while True:
            item = self.queue.get()
            batch = []
            until = time.monotonic() + 0.1
            while isinstance(item, dict):
                batch.append(item)
                item = False
                if len(batch) == 100:
                    break
                try:
                    item = self.queue.get(timeout=max(0, until - time.monotonic()))
                except queue.Empty:
                    break
            with self.lock:
                lost, self.losses = self.losses, Counter()
            if batch or lost:
                try:
                    self.store.write(batch, lost)
                except Exception:
                    lost.update(e["run_id"] for e in batch)
                    with self.lock:
                        self.losses.update(lost)
                    self.notice("write_error", len(batch) or 1)
            if isinstance(item, tuple):
                try:
                    self.store.append(*item)
                except Exception:
                    self.drop(item[0], "late_rejected")
            if isinstance(item, threading.Event):
                item.set()
            if item is None:
                return

    def flush(self, timeout=5):
        if self.closed:
            return not self.worker.is_alive()
        signal = threading.Event()
        until = time.monotonic() + timeout
        try:
            self.queue.put(signal, timeout=timeout)
        except queue.Full:
            return False
        return signal.wait(max(0, until - time.monotonic())) and not self.losses

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
        self.queue.put(None)
        self.worker.join()
        self.store.db.close()
