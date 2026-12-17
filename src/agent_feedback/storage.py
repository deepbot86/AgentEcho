"""SQLite log, rebuildable snapshots and local interchange."""

import json
import os
import sqlite3
import threading
from collections import defaultdict
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path

from .contract import TOKEN, canonical, now, require, uid, validate, validate_event
from .projection import project
from .state import State

MAX_LINE = 2 * 1024 * 1024


def private_file(path):
    return os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb")


def project_key(path, key, *, create):
    if key is not None:
        require(isinstance(key, bytes) and len(key) >= 32, "short_key")
        return key
    sidecar = Path(str(path) + ".key")
    if not sidecar.exists():
        require(create, "missing_key")
        with private_file(sidecar) as out:
            out.write(os.urandom(32))
    require(not sidecar.is_symlink(), "key_symlink")
    key = sidecar.read_bytes()
    require(len(key) == 32, "bad_key")
    return key


def event(project_id, run_id, seq, kind, payload, source="host"):
    return dict(
        schema_version=1,
        project=project_id,
        run_id=run_id,
        event_id=uid(),
        seq=seq,
        occurred_at=now(),
        kind=kind,
        source=source,
        payload=payload,
    )


def unpack(row):
    result = dict(row)
    result.pop("received_at")
    result["payload"] = json.loads(result["payload"])
    return result


class Store:
    """Only an explicit project name can initialize a new file."""

    def __init__(self, path, project_id=None, *, writable=False, retention_days=None):
        path = Path(path)
        require(sqlite3.sqlite_version_info >= (3, 38, 0), "requires_sqlite_3_38")
        self.lock = threading.RLock()
        self.writable = writable or project_id is not None
        require(not path.is_symlink(), "db_symlink")
        if project_id is not None:
            validate(TOKEN, project_id)
            if not path.exists():
                private_file(path).close()
            elif not path.is_file():
                raise ValueError("invalid_database")
        if not path.is_file():
            raise FileNotFoundError("missing_db")
        mode = "rw" if self.writable else "ro"
        self.db = sqlite3.connect(
            path.absolute().as_uri() + "?mode=" + mode,
            uri=True,
            timeout=0.25,
            check_same_thread=False,
        )
        self.db.row_factory = sqlite3.Row
        try:
            tables = {
                r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if not tables and project_id is not None:
                migration = files("agent_feedback").joinpath("migrations/001.sql").read_text()
                self.db.executescript("BEGIN IMMEDIATE;\n" + migration)
                self.db.execute("INSERT INTO schema_migrations VALUES(1,?)", (now(),))
                self.db.execute("INSERT INTO settings VALUES('project',?)", (project_id,))
                self.db.commit()
            else:
                require(
                    {"schema_migrations", "events", "settings", "losses", "snapshots"} <= tables,
                    "invalid_database",
                )
            versions = [r[0] for r in self.db.execute("SELECT version FROM schema_migrations")]
            require(versions == [1], "unsupported_migration")
            self.settings = dict(self.db.execute("SELECT name,value FROM settings"))
            require("project" in self.settings, "invalid_database")
            self.project = self.settings["project"]
            validate(TOKEN, self.project)
            require(project_id is None or self.project == project_id, "project_mismatch")
            if self.writable:
                require(
                    self.db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal",
                    "wal_unavailable",
                )
                if retention_days is not None:
                    require(type(retention_days) is int and retention_days > 0, "bad_retention")
                    self.setting("retention_days", str(retention_days))
        except BaseException:
            self.db.close()
            raise

    def setting(self, key, value):
        with self.transaction():
            self.db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, value))
        self.settings[key] = value

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.db.close()

    @contextmanager
    def transaction(self):
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield

    def run_ids(self):
        return [r[0] for r in self.db.execute("SELECT DISTINCT run_id FROM events ORDER BY run_id")]

    def events(self, run_id):
        return [
            unpack(r)
            for r in self.db.execute("SELECT * FROM events WHERE run_id=? ORDER BY seq", (run_id,))
        ]

    def _insert(self, e):
        self.db.execute(
            """INSERT INTO events VALUES(:event_id,:run_id,:seq,:project,:schema_version,
                         :occurred_at,:received_at,:kind,:source,:payload)""",
            {**e, "payload": canonical(e["payload"]), "received_at": now()},
        )

    def _derive(self, run_id):
        loss = self.db.execute("SELECT dropped FROM losses WHERE run_id=?", (run_id,)).fetchone()
        return project(self.events(run_id), bool(loss))

    def _snapshot(self, run_id):
        data = self._derive(run_id)
        self.db.execute("INSERT OR REPLACE INTO snapshots VALUES(?,?)", (run_id, canonical(data)))
        return data

    def write(self, batch, losses):
        with self.transaction():
            update = set()
            if batch:
                # A single bound value avoids a GIL handoff per column on busy hosts.
                self.db.execute(
                    """INSERT INTO events
                    SELECT value->>'event_id', value->>'run_id', value->>'seq',
                           value->>'project', value->>'schema_version', value->>'occurred_at',
                           ?, value->>'kind', value->>'source', value->'payload' FROM json_each(?)""",
                    (now(), canonical(batch)),
                )
                update.update(e["run_id"] for e in batch if e["kind"] == "run.ended")
            for rid, count in losses.items():
                self.db.execute(
                    """INSERT INTO losses VALUES(?,?) ON CONFLICT(run_id)
                                DO UPDATE SET dropped=dropped+excluded.dropped""",
                    (rid, count),
                )
                self.db.execute("DELETE FROM snapshots WHERE run_id=?", (rid,))
                if self.db.execute(
                    "SELECT 1 FROM events WHERE run_id=? AND kind='run.ended'", (rid,)
                ).fetchone():
                    update.add(rid)
            for run_id in update:
                self._snapshot(run_id)

    def append(self, run_id, items):
        """Late checks and surveys are sequenced by the writer after run.ended."""
        with self.transaction():
            prior = self.events(run_id)
            state = State()
            for e in prior:
                state.accept(e["kind"], e["payload"])
            require(state.ended, "run_not_closed")
            for i, (kind, p, source) in enumerate(items, prior[-1]["seq"] + 1):
                e = event(self.project, run_id, i, kind, p, source)
                validate_event(e)
                state.accept(kind, p)
                self._insert(e)
            self._snapshot(run_id)

    def runs(self, task=None, since=None, until=None):
        with self.lock:
            rows = self.db.execute("""SELECT r.run_id,s.data FROM (SELECT DISTINCT run_id FROM events) r
                                    LEFT JOIN snapshots s ON r.run_id=s.run_id""")
            data = [json.loads(raw) if raw else self._derive(rid) for rid, raw in rows]
        return sorted(
            (
                r
                for r in data
                if (task is None or r["task"] == task)
                and (not since or r["started_at"] >= since)
                and (not until or r["started_at"] < until)
            ),
            key=lambda r: (r["started_at"], r["run_id"]),
        )

    def rebuild(self):
        with self.transaction():
            self.db.execute("DELETE FROM snapshots")
            rows = [self._snapshot(rid) for rid in self.run_ids()]
        return {"rebuilt": len(rows), "incomplete": sum(not r["complete"] for r in rows)}

    def doctor(self):
        rows = [self._derive(rid) for rid in self.run_ids()]
        return dict(
            project=self.project,
            migration=1,
            integrity=self.db.execute("PRAGMA quick_check").fetchone()[0],
            retention_days=self.settings.get("retention_days"),
            key_version=self.settings.get("key_version"),
            runs=len(rows),
            losses=self.db.execute("SELECT coalesce(sum(dropped),0) FROM losses").fetchone()[0],
            issues=[{"run_id": r["run_id"], "issues": r["issues"]} for r in rows if r["issues"]],
        )

    def purge(self, before, apply=False, task=None):
        with self.transaction():
            rows = self.runs()
            families = defaultdict(list)
            roots = []
            for r in rows:
                families[r["parent_run_id"]].append(r["run_id"])
                if (
                    not r["parent_run_id"]
                    and r["started_at"] < before
                    and (not task or r["task"] == task)
                ):
                    roots.append(r["run_id"])
            targets = set()
            pending = roots.copy()
            while pending:
                rid = pending.pop()
                if rid not in targets:
                    targets.add(rid)
                    pending.extend(families[rid])
            if apply:
                for table in ("events", "snapshots", "losses"):
                    self.db.executemany(
                        f"DELETE FROM {table} WHERE run_id=?", [(r,) for r in targets]
                    )
            return dict(roots=len(roots), runs=len(targets), applied=apply)

    def export(self, path, **filters):
        rows = self.runs(**filters)
        # Only export complete histories. Filtered-out ancestors cannot be
        # reconstructed on replay, and must not silently expand the user's scope.
        selected = {r["run_id"]: r for r in rows if r["complete"]}
        while True:
            missing = [
                rid
                for rid, r in selected.items()
                if r["parent_run_id"] and r["parent_run_id"] not in selected
            ]
            if not missing:
                break
            for rid in missing:
                del selected[rid]
        count = 0
        with private_file(path) as out:
            for rid in selected:
                for e in self.events(rid):
                    out.write((canonical(e) + "\n").encode())
                    count += 1
        return {"events": count, "runs": len(selected), "skipped": len(rows) - len(selected)}

    def ingest(self, path, *, trusted=False):
        """Validate the whole file atomically. Trust is an operator decision."""
        groups = defaultdict(list)
        line = 0
        duplicates = 0
        added = 0
        try:
            with open(path, "rb") as stream:
                while raw := stream.readline(MAX_LINE + 1):
                    line += 1
                    require(len(raw) <= MAX_LINE, "line_too_large")
                    e = json.loads(raw)
                    validate_event(e)
                    require(e["project"] == self.project, "project_mismatch")
                    groups[e["run_id"]].append((line, e))
            with self.transaction():
                for rid, items in groups.items():
                    for line_no, e in sorted(items, key=lambda x: x[1]["seq"]):
                        line = line_no
                        old = self.db.execute(
                            "SELECT * FROM events WHERE event_id=?", (e["event_id"],)
                        ).fetchone()
                        if old:
                            require(canonical(unpack(old)) == canonical(e), "id_conflict")
                            duplicates += 1
                        else:
                            self._insert(e)
                            added += 1
                    mapping = {e["seq"]: n for n, e in items}
                    state = State()
                    for seq, e in enumerate(self.events(rid), 1):
                        line = mapping.get(e["seq"], line)
                        require(seq == e["seq"], "sequence_gap")
                        state.accept(e["kind"], e["payload"])
                    require(state.ended and state.calls.keys() == state.finished, "incomplete_run")
                    self._snapshot(rid)
                for rid, items in groups.items():
                    line = items[0][0]
                    start = self.events(rid)[0]["payload"]
                    seen = {rid}
                    while "parent_run_id" in start:
                        parent = start["parent_run_id"]
                        require(parent not in seen, "parent_cycle")
                        seen.add(parent)
                        prior = self.events(parent)
                        require(
                            any(
                                e["kind"] == "call.started"
                                and e["payload"]["call_id"] == start["parent_call_id"]
                                for e in prior
                            ),
                            "unknown_parent",
                        )
                        start = prior[0]["payload"]
                if not trusted:
                    self.db.rollback()
        except (
            ValueError,
            KeyError,
            TypeError,
            OverflowError,
            RecursionError,
            sqlite3.IntegrityError,
        ) as exc:
            reason = (
                str(exc)
                if type(exc) is ValueError and str(exc).replace("_", "").isalpha()
                else "invalid_event"
            )
            raise ValueError(f"line {line}: {reason}") from None
        return dict(
            validated=sum(map(len, groups.values())),
            duplicates=duplicates,
            added=added if trusted else 0,
            applied=trusted,
        )
