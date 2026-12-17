import asyncio
import json
import sqlite3
import threading

import pytest

from agent_feedback import Recorder, Resource
from agent_feedback.adapters import CallbackAdapter
from agent_feedback.demo import demo
from agent_feedback.reports import paths
from agent_feedback.storage import Store


def test_privacy(tmp_path, capsys):
    sentinel = "canary_591_unique"
    path = tmp_path / "d"
    with Recorder.open(path, project="p") as rec:

        @rec.wrap("search")
        def search(query):
            return {"url": "https://test.invalid/?q=" + query, "text": sentinel}

        @rec.wrap("fail")
        def fail():
            raise RuntimeError(sentinel)

        with rec.run(agent="bot", task="ask") as run:
            returned = search(sentinel)
            assert returned["text"] == sentinel
            with pytest.raises(RuntimeError):
                fail()
            with run.call("tool") as call:
                (ref,) = call.results([Resource("docs", sentinel, sentinel, sentinel)])
            run.present([ref])
            run.feedback(
                dict(assessments=[dict(target="ref", id=ref, role="direct", issue=sentinel)])
            )
            run.feedback({"verdict": "pass", "text": sentinel})
            run.feedback(
                {
                    "assessments": [
                        {"id": sentinel, "role": "navigation", "issue": "none", "target": "ref"}
                    ]
                }
            )
        bridge = CallbackAdapter(rec)
        bridge.start_run(sentinel, agent="adapter", task="read")
        bridge.start_call(sentinel, sentinel, tool="search")
        bridge.end_call(sentinel, sentinel)
        bridge.end_run(sentinel)
        assert rec.flush()
        with Store(path) as db:
            db.export(tmp_path / "events.jsonl")
        assert (tmp_path / "d-wal").exists()
        for file in tmp_path.iterdir():
            assert sentinel.encode() not in file.read_bytes()
            assert file.stat().st_mode & 0o077 == 0
    assert sentinel not in str(capsys.readouterr())


def test_untrusted_ingest_and_conflict(tmp_path):
    path = tmp_path / "d"
    ids = demo(path)
    with Store(path, writable=True) as db:
        rows = db.events(ids["B"])
        forged = {
            **rows[-1],
            "seq": rows[-1]["seq"] + 1,
            "event_id": ids["C"],
            "payload": dict(
                rows[-1]["payload"], check_id="new", verdict="fail", supersedes="policy"
            ),
        }
        file = tmp_path / "in.jsonl"
        file.write_text(json.dumps(forged))
        assert db.ingest(file)["applied"] is False
        assert db.runs()[1]["verdict"] == "pass"
        file.write_text(json.dumps(forged) + "\n" + json.dumps(dict(rows[0], source="validator")))
        with pytest.raises(ValueError, match="line 2"):
            db.ingest(file, trusted=True)
        assert len(db.events(ids["B"])) == len(rows)
        conflict = dict(rows[0], payload=dict(rows[0]["payload"], task="different"))
        file.write_text(json.dumps(conflict))
        with pytest.raises(ValueError, match="id_conflict"):
            db.ingest(file, trusted=True)
        for invalid in [dict(rows[0], schema_version=4), dict(rows[0], body="canary")]:
            file.write_text(json.dumps(invalid))
            with pytest.raises(ValueError, match="line 1") as error:
                db.ingest(file, trusted=True)
            assert "canary" not in str(error.value)


def test_delayed_rules_and_replacements(tmp_path):
    path = tmp_path / "d"
    with Recorder.open(
        path, project="p", required_checks={"ask": ["a", "b"]}, rule_version="v3"
    ) as rec:
        with rec.run(agent="bot", task="ask") as run:
            pass
    with Recorder.open(path, project="p", required_checks={}) as rec:

        def check(ident, name, result, **extra):
            return rec.check(run.id, check_id=ident, name=name, verdict=result, **extra)

        def read():
            with Store(path) as db:
                return db.runs()[0]["verdict"]

        assert check("d", "sent", "pass", scope="delivery") and read() == "unknown"
        assert check("a", "a", "fail") and read() == "fail"
        assert not check("a", "a", "pass", supersedes="a")
        assert not check("x", "b", "pass", supersedes="a")
        assert check("b", "b", "pass") and read() == "fail"
        assert check("c", "a", "pass", supersedes="a") and read() == "pass"
        assert not check("f", "a", "fail", supersedes="a")
        with Store(path) as db:
            assert len(db.runs()[0]["checks"]) == 4
            assert db.runs()[0]["rule_version"] == "v3"


def test_parallel_paths_and_child_purge(tmp_path):
    path = tmp_path / "d"

    async def scenario():
        with Recorder.open(path, project="p", retention_days=7) as rec:
            for slow in [1, 2]:
                with rec.run(agent="root", task="help", hooks=["dependencies"]) as run:
                    with run.call("search") as search:
                        with (
                            rec.run(agent="child", task="plan", parent_call=search) as child,
                            child.call("prepare"),
                        ):
                            pass

                    async def op(n, run=run, search=search, slow=slow):
                        with run.call("open", depends_on=[search]) as c:
                            await asyncio.sleep(0.01 if n == slow else 0)
                            return c.id

                    await asyncio.gather(op(1), op(2))
            with rec.run(agent="root", task="other") as r, r.call("open"):
                pass

    asyncio.run(scenario())
    with Store(path, writable=True) as db:
        grouped = paths(db.runs())
        p = next(row for row in grouped if row["task"] == "help")
        assert p["runs"] == 2 and p["layers"] == [["search"], ["open", "open"]]
        assert any(row["child"] for row in grouped)
        assert db.purge("2099", task="help")["runs"] == 4 and len(db.runs()) == 5
        assert db.purge("2099", apply=True, task="help")["roots"] == 2
        assert len(db.runs()) == 1 and db.runs()[0]["path"]["version"] == "sequence-v1"


def test_queue_loss_does_not_block_app(tmp_path, monkeypatch):
    started = threading.Event()
    release = threading.Event()
    original = Store.write

    def blocked(self, batch, losses):
        started.set()
        release.wait(3)
        original(self, batch, losses)

    monkeypatch.setattr(Store, "write", blocked)
    path = tmp_path / "d"
    obj = object()
    with Recorder.open(path, project="p", queue_size=2) as rec:
        work = rec.wrap("lookup", lambda: obj)
        with rec.run(agent="bot", task="help"):
            assert started.wait(2)
            for _ in range(10):
                assert work() is obj
            assert not rec.flush(0.01)
        release.set()
        assert rec.flush() and rec.counters["queue_full"] > 0
    with Store(path) as db:
        assert db.doctor()["losses"] > 0 and not db.runs()[0]["complete"]
        assert not paths(db.runs())


def test_locked_database_and_recovery(tmp_path):
    path = tmp_path / "d"
    seen = []
    with Recorder.open(path, project="p", health=lambda *x: seen.append(x)) as rec:
        lock = sqlite3.connect(path)
        lock.execute("BEGIN IMMEDIATE")
        with rec.run(agent="bot", task="help"):
            assert rec.wrap("lookup", lambda: 123)() == 123
        assert not rec.flush()
        lock.rollback()
        lock.close()
        assert rec.flush()
        with rec.run(agent="bot", task="ok"):
            pass
    with Store(path) as db:
        assert seen[0][0] == "write_error" and db.doctor()["losses"] > 0
        assert db.runs()[0]["complete"]


def test_migration_guard_and_incomplete(tmp_path):
    path = tmp_path / "d"
    with Recorder.open(path, project="p") as rec:
        rec.run(agent="bot", task="help").begin()
    with Store(path, writable=True) as db:
        assert "missing_end" in db.doctor()["issues"][0]["issues"]
        assert db.rebuild()["incomplete"] == 1
        with pytest.raises(RuntimeError), db.transaction():
            db.db.execute("INSERT INTO schema_migrations VALUES(2,'now')")
            raise RuntimeError("interrupt")
    with pytest.raises(ValueError, match="project"):
        Recorder.open(path, project="other")
    with pytest.raises(ValueError, match="key_mismatch"):
        Recorder.open(path, project="p", key=b"x" * 32)
    with Store(path, writable=True) as db:
        assert db.doctor()["migration"] == 1
        with db.transaction():
            db.db.execute("INSERT INTO schema_migrations VALUES(2,'now')")
    with pytest.raises(ValueError, match="unsupported_migration"):
        Recorder.open(path, project="p")


def test_missing_key_and_disabled(tmp_path):
    path = tmp_path / "project.db"
    with Recorder.open(path, project="demo"):
        pass
    sidecar = tmp_path / "project.db.key"
    sidecar.unlink()
    with pytest.raises(ValueError, match="missing_key"):
        Recorder.open(path, project="demo")
    assert not sidecar.exists()
    with Recorder.disabled() as disabled, disabled.run(agent="bot", task="test") as run:
        work = disabled.wrap("search", lambda x: x)
        obj = object()
        assert work(obj) is obj
        with run.call("search") as call:
            assert len(call.results([Resource("wiki", "doc")])) == 1


def test_gap_and_corrupt_refs(tmp_path):
    path = tmp_path / "d"
    ids = demo(path)
    with Store(path, writable=True) as db:
        with db.transaction():
            db.db.execute("DELETE FROM events WHERE run_id=? AND seq=3", (ids["A"],))
        assert db.rebuild()["incomplete"] == 1
        assert "sequence_gap" in db.runs()[0]["issues"]
        assert "unknown_or_duplicate_ref" in db.runs()[0]["issues"]
        assert all(p["runs"] == 1 for p in paths(db.runs()))
        result = db.export(tmp_path / "complete.jsonl")
        assert result["skipped"] == 1 and result["runs"] == 3


def test_manual_threads_and_cross_run_ref(tmp_path):
    path = tmp_path / "d"
    with Recorder.open(path, project="p") as rec:
        with rec.run(agent="a", task="job") as run:
            with run.call("search") as parent:
                (ref,) = parent.results([Resource("wiki", "guide")])

            def capture():
                with run.call("open", depends_on=[parent], input_refs=[ref]):
                    pass

            workers = [threading.Thread(target=capture) for _ in range(10)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join()
        with rec.run(agent="b", task="job") as other:
            other.present([ref])
    with Store(path) as db:
        a, b = db.runs()
        assert len(a["calls"]) == 11 and a["complete"]
        assert not b["complete"] and b["turns"] == []


def test_untrusted_decision_and_feedback_binding(tmp_path):
    path = tmp_path / "d"
    with Recorder.open(path, project="p") as rec:
        with rec.run(agent="bot", task="job") as run:
            tool = rec.wrap("report_feedback", run.feedback_tool())
            assert tool(assessments=[], source="validator", outcome="pass")["status"] == "invalid"
            assert tool(assessments=[])["status"] == "duplicate"
            assert not run.decision("select_tool", selected_tool="forged", tool_options=["real"])
    with Store(path) as db:
        (data,) = db.runs()
        assert not data["decisions"] and not data["calls"] and data["verdict"] == "unknown"
