"""Public recorder and run/call handles."""

from __future__ import annotations

import asyncio
import contextvars
import functools
import hashlib
import hmac
import inspect
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from os import PathLike
from typing import Any, Self

from . import feedback
from .contract import EVENTS, TOKEN, canonical, require, uid, validate
from .state import State
from .storage import Store, event, project_key
from .writer import Writer

_active = contextvars.ContextVar("agent_feedback_run", default=None)
_call = contextvars.ContextVar("agent_feedback_call", default=None)


@dataclass(frozen=True)
class Resource:
    source_type: str
    stable_id: str | None = field(default=None, repr=False)
    revision: str | None = field(default=None, repr=False)
    chunk_id: str | None = field(default=None, repr=False)


def elapsed(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 4)


def _exit_status(error, normal, failure):
    if error and issubclass(error, asyncio.CancelledError):
        return "cancelled"
    return failure if error else normal


def _refs(values):
    return [v.id if isinstance(v, Call) else v for v in values]


class Recorder:
    """Create one recorder per database. Use as a context manager or call close()."""

    def __init__(self):
        self.writer = None
        self.project = "disabled"
        self.key = b""
        self.key_version = "disabled"
        self.rules = {}
        self.rule_version = "v1"
        self.closed = False
        self.surveys = set()

    @classmethod
    def disabled(cls) -> Self:
        return cls()

    @classmethod
    def open(
        cls,
        path: str | PathLike[str],
        *,
        project: str,
        key: bytes | None = None,
        required_checks: dict[str, Sequence[str]] | None = None,
        rule_version: str = "v1",
        queue_size: int = 4096,
        health: Callable[[str, int], None] | None = None,
        retention_days: int | None = None,
    ) -> Self:
        """Open a project. Only pass developer-defined categories and operation aliases."""
        self = cls()
        self.project = project
        validate(TOKEN, rule_version)
        self.rule_version = rule_version
        for task, checks in (required_checks or {}).items():
            validate(TOKEN, task)
            require(isinstance(checks, (list, tuple)) and len(checks) <= 64, "bad_rules")
            for name in checks:
                validate(TOKEN, name)
            self.rules[task] = list(dict.fromkeys(checks))
        store = Store(path, project, retention_days=retention_days)
        try:
            self.key = hmac.digest(
                project_key(path, key, create="key_version" not in store.settings),
                project.encode(),
                "sha256",
            )
            self.key_version = hashlib.sha256(self.key).hexdigest()[:16]
            require(
                store.settings.get("key_version", self.key_version) == self.key_version,
                "key_mismatch",
            )
            store.setting("key_version", self.key_version)
            self.writer = Writer(store, queue_size, health)
        except BaseException:
            store.db.close()
            raise
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        try:
            await self.drain()
        finally:
            self.close()

    @property
    def counters(self) -> dict[str, int]:
        return dict(self.writer.counters) if self.writer else {}

    def flush(self, timeout: float = 5) -> bool:
        """Wait for earlier writes. Inspect counters for drops even after a successful flush."""
        return self.writer.flush(timeout) if self.writer else True

    async def drain(self):
        if self.surveys:
            await asyncio.gather(*list(self.surveys), return_exceptions=True)

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            if self.writer:
                self.writer.close()

    def run(
        self,
        *,
        agent: str,
        task: str,
        hooks: Iterable[str] = (),
        parent_call: Call | None = None,
        **details,
    ) -> Run:
        if parent_call is not None:
            details.update(parent_run_id=parent_call.run.id, parent_call_id=parent_call.id)
        return Run(
            self,
            dict(
                agent=agent,
                task=task,
                hooks=list(hooks),
                required_checks=self.rules.get(task, []),
                rule_version=self.rule_version,
                **details,
            ),
        )

    @property
    def current_run(self) -> Run | None:
        run = _active.get()
        return run if run and run.rec is self and not run.closed else None

    def wrap(self, tool: str, fn: Callable | None = None) -> Callable:
        """Wrap a function or coroutine without reading arguments, results, or exception text."""
        if fn is None:
            return lambda f: self.wrap(tool, f)
        if not self.writer or tool == "report_feedback":
            return fn
        validate(TOKEN, tool)
        if inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(fn.__call__):

            @functools.wraps(fn)
            async def invoke(*args, **kwargs):
                run = self.current_run
                if run is None:
                    return await fn(*args, **kwargs)
                with run.call(tool):
                    return await fn(*args, **kwargs)
        else:

            @functools.wraps(fn)
            def invoke(*args, **kwargs):
                run = self.current_run
                if run is None:
                    return fn(*args, **kwargs)
                with run.call(tool):
                    return fn(*args, **kwargs)

        return invoke

    def _late(self, run_id, items):
        if self.closed or not self.writer:
            return False
        try:
            if not self.flush():
                raise TimeoutError
            self.writer.store.append(run_id, items)
            return True
        except Exception:
            self.writer.notice("late_rejected")
            return False

    def check(
        self, run_id: str, *, check_id: str, name: str, verdict: str, scope: str = "task", **details
    ) -> bool:
        """Append an application check after the run closes. Return False on rejection."""
        payload = dict(check_id=check_id, name=name, scope=scope, verdict=verdict, **details)
        return self._late(run_id, [("check.recorded", payload, "validator")])


class Run:
    """One objective. Refs, turn IDs and call handles belong to exactly one run."""

    def __init__(self, rec, start):
        self.rec = rec
        self.id = uid()
        self.start = start
        self.state = State()
        self.lock = threading.RLock()
        self.seq = self.dropped = 0
        self.closed = False
        self._survey_ids = set()
        self._survey_status = None
        self._scheduled = False

    def _invalid(self):
        self.dropped += 1
        if self.rec.writer:
            self.rec.writer.notice("invalid_event")

    def _emit(self, kind, payload, source="host"):
        with self.lock:
            if self.closed or self.rec.closed:
                return False
            try:
                sources, schema = EVENTS[kind]
                require(source in sources.split())
                payload = deepcopy(payload)
                validate(schema, payload)
                self.state.accept(kind, payload)
            except Exception:
                self._invalid()
                return False
            self.seq += 1
            if self.rec.writer and not self.rec.writer.submit(
                event(self.rec.project, self.id, self.seq, kind, payload, source)
            ):
                self.dropped += 1
                return False
            return True

    def begin(self):
        self.clock = time.perf_counter()
        self._emit("run.started", self.start)
        return self

    def __enter__(self):
        self.begin()
        self.token = _active.set(self)
        return self

    def __exit__(self, error, *exc):
        try:
            self.end(_exit_status(error, "completed", "failed"))
        finally:
            _active.reset(self.token)

    def end(self, status="completed"):
        with self.lock:
            if self.closed:
                return
            if (
                self._survey_status is None
                and not self._scheduled
                and "survey" not in self.start["hooks"]
            ):
                self.survey_status("disabled")
            self._emit(
                "run.ended",
                dict(status=status, duration_ms=elapsed(self.clock), dropped_count=self.dropped),
            )
            self.closed = True

    def call(
        self,
        tool: str,
        *,
        depends_on: Iterable[Call | str] = (),
        retry_of: Call | str | None = None,
        input_refs: Iterable[str] = (),
        **details,
    ) -> Call:
        parent = _call.get()
        if parent and parent.run is self and not parent.closed:
            details.setdefault("parent_call_id", parent.id)
        if retry_of is not None:
            details["retry_of"] = _refs([retry_of])[0]
        if input_refs:
            details["input_refs"] = list(input_refs)
        return Call(self, tool, _refs(depends_on), details)

    def present(self, refs: Iterable[str], *, delivery: str = "sent", **details) -> str:
        """Record final dispatch order. Use unknown if transport cannot confirm sending."""
        turn = uid()
        try:
            self._emit(
                "context.presented",
                dict(turn_id=turn, refs=list(refs), delivery=delivery, **details),
            )
        except Exception:
            self._invalid()
        return turn

    def cite(self, refs: Iterable[str], *, turn: str, **details) -> bool:
        try:
            return self._emit("answer.cited", dict(turn_id=turn, refs=list(refs), **details))
        except Exception:
            self._invalid()
            return False

    def decision(
        self,
        action: str,
        *,
        selected_refs: Iterable[str] = (),
        source: str = "host",
        decision_id: str | None = None,
        **details,
    ) -> str | None:
        """Record an observed choice, specifying the actor and any known alternatives."""
        decision_id = decision_id or uid()
        try:
            for k in ("candidate_refs", "tool_options"):
                if k in details:
                    details[k] = list(details[k])
            ok = self._emit(
                "decision.made",
                dict(
                    decision_id=decision_id,
                    action=action,
                    selected_refs=list(selected_refs),
                    **details,
                ),
                source,
            )
            return decision_id if ok else None
        except Exception:
            self._invalid()
            return None

    def feedback_schema(
        self, *, pending_refs: Iterable[str] = (), visible_calls: Iterable[str] | None = None
    ) -> dict:
        """Propose IDs for an inline request. This never records an exposure."""
        with self.lock:
            refs = self.state.shown | self.state.refs.intersection(pending_refs)
            calls = self.state.calls.keys()
            if visible_calls is not None:
                calls = calls & set(visible_calls)
            return feedback.schema(refs, calls)

    def _survey(self, status, report_id=None, report=None, source="agent", **details):
        report_id = report_id or uid()
        with self.lock:
            if report_id in self._survey_ids:
                return "duplicate"
            items = []
            if report:
                items.append(("feedback.reported", dict(report_id=report_id, **report), source))
            items.append(
                ("survey.ended", dict(status=status, report_id=report_id, **details), "host")
            )
            self._survey_ids.add(report_id)
            self._survey_status = status
            if self.closed:
                if self.rec.writer:
                    try:
                        for kind, p, s in items:
                            sources, schema = EVENTS[kind]
                            require(s in sources.split())
                            validate(schema, p)
                        self.rec.writer.submit((self.id, deepcopy(items)))
                    except Exception:
                        self._invalid()
            else:
                for kind, p, s in items:
                    self._emit(kind, p, s)
        return status

    def survey_status(self, status, **details):
        return self._survey(status, **details)

    def feedback(
        self,
        value: Any,
        *,
        source: str = "agent",
        report_id: str | None = None,
        mode: str = "inline",
        survey_version: str = "v1",
        visible_calls: Iterable[str] | None = None,
        **survey,
    ) -> str:
        """Accept an untrusted assessment envelope. Set source and mode in host code."""
        with self.lock:
            calls = self.state.calls.keys()
            if visible_calls is not None:
                calls = calls & set(visible_calls)
            clean, status, count = feedback.parse(value, self.state.shown, calls)
            report = (
                dict(assessments=clean, collector_mode=mode, survey_version=survey_version)
                if clean
                else None
            )
            return self._survey(status, report_id, report, source, invalid_count=count, **survey)

    def feedback_tool(self, report_id=None):
        """Return a handler for one invocation. Bind the run and report ID on the host."""
        invocation = report_id or uid()

        def report_feedback(**payload):
            return {"status": self.feedback(payload, mode="tool", report_id=invocation)}

        return report_feedback

    def retrospective(self, callback, *, probability=0.0, source="agent", timeout=2.0):
        """Schedule once in the current event loop. Async recorder exit drains pending tasks."""
        if self._scheduled or not self.rec.writer or self.rec.closed:
            return None
        self._scheduled = True
        if (
            not 0 <= probability <= 1
            or not 0 < timeout <= 2
            or source not in ("agent", "evaluator")
        ):
            self.survey_status("error")
            return None
        sample = int(hashlib.sha256(self.id.encode()).hexdigest(), 16) / 2**256
        if sample >= probability:
            self.survey_status(
                "sampled_out" if probability else "disabled", sampled_probability=probability
            )
            return None
        if not inspect.iscoroutinefunction(callback) or len(self.rec.surveys) >= 32:
            self.survey_status("error", sampled_probability=probability)
            return None
        facts = {"refs": sorted(self.state.shown), "calls": dict(self.state.calls)}

        async def collect():
            started = time.perf_counter()
            try:
                async with asyncio.timeout(timeout):
                    value = await callback(facts)
                status = "timeout" if elapsed(started) >= timeout * 1000 else None
            except TimeoutError:
                status = "timeout"
            except (Exception, asyncio.CancelledError):
                status = "error"
            meta = dict(sampled_probability=probability, duration_ms=elapsed(started))
            if status:
                self.survey_status(status, **meta)
            else:
                self.feedback(value, source=source, mode="retrospective", **meta)

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.survey_status("error", sampled_probability=probability)
            return None
        task = loop.create_task(collect(), context=contextvars.Context())
        self.rec.surveys.add(task)
        task.add_done_callback(self.rec.surveys.discard)
        return task


class Call:
    """One attempt, including a retry. Positions in results start at one."""

    def __init__(self, run, tool, depends_on, details):
        self.run = run
        self.id = uid()
        self.start = dict(tool=tool, call_id=self.id, depends_on=depends_on, **details)
        self.closed = False

    def begin(self):
        self.clock = time.perf_counter()
        self.run._emit("call.started", self.start)
        return self

    def __enter__(self):
        self.begin()
        self.token = _call.set(self)
        return self

    def __exit__(self, error, *exc):
        try:
            status = (
                "timeout"
                if error and issubclass(error, TimeoutError)
                else _exit_status(error, "ok", "error")
            )
            self.end(status)
        finally:
            _call.reset(self.token)

    def end(self, status="ok", *, duration_ms=None, **details):
        if not self.closed:
            self.closed = True
            self.run._emit(
                "call.ended",
                dict(
                    call_id=self.id,
                    status=status,
                    duration_ms=elapsed(self.clock) if duration_ms is None else duration_ms,
                    **details,
                ),
            )

    def opened(self, ref, **details):
        return self.run._emit("resource.opened", dict(call_id=self.id, ref=ref, **details))

    def _item(self, r, rank):
        rec = self.run.rec

        def digest(*values):
            return hmac.new(rec.key, canonical(values).encode(), "sha256").hexdigest()

        require(type(r) is Resource)
        require(
            r.stable_id is None
            or (type(r.stable_id) is str and r.stable_id and "://" not in r.stable_id)
        )
        key = digest(r.source_type, r.stable_id or uid())
        item = dict(
            ref=uid(),
            rank=rank,
            source_type=r.source_type,
            resource_key=key,
            stable=r.stable_id is not None,
            key_version=rec.key_version,
            revision=digest(key, r.revision) if r.revision is not None else None,
        )
        if r.chunk_id is not None:
            item["chunk_key"] = digest(key, item["revision"], r.chunk_id)
        return item

    def results(self, resources: Iterable[Resource], **details) -> list[str]:
        """Return opaque occurrence refs. Keep the application result independent of this list."""
        try:
            items = []
            for n, r in enumerate(resources, 1):
                require(n <= 2048, "too_many_candidates")
                items.append(self._item(r, n))
            self.run._emit("results.returned", dict(call_id=self.id, items=items, **details))
            return [item["ref"] for item in items]
        except Exception:
            self.run._invalid()
            return []
