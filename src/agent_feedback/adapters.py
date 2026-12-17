"""A callback bridge. External IDs live only in memory and never enter the event log."""

from threading import RLock

from .contract import require


class CallbackAdapter:
    """Bridge non-nested start/end callbacks from an application or trace library."""

    def __init__(self, recorder):
        self.recorder = recorder
        self._runs = {}
        self._calls = {}
        self._lock = RLock()

    def start_run(self, external_id, *, agent, task, hooks=()):
        with self._lock:
            require(external_id not in self._runs, "duplicate_callback_run")
            run = self.recorder.run(agent=agent, task=task, hooks=hooks).begin()
            self._runs[external_id] = run
            self._calls[external_id] = {}
            return run

    def start_call(self, external_id, span_id, *, tool, depends_on=()):
        with self._lock:
            calls = self._calls[external_id]
            require(span_id not in calls, "duplicate_callback_call")
            parents = [calls[p] for p in depends_on]
            call = self._runs[external_id].call(tool, depends_on=parents).begin()
            calls[span_id] = call
            return call

    def end_call(self, external_id, span_id, *, status="ok", duration_ms=None):
        with self._lock:
            self._calls[external_id][span_id].end(status, duration_ms=duration_ms)

    def end_run(self, external_id, *, status="completed"):
        with self._lock:
            run = self._runs.pop(external_id)
            del self._calls[external_id]
            run.end(status)
            return run.id
