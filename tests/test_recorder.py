import asyncio

import pytest

from agent_feedback import Recorder, Resource
from agent_feedback.storage import Store


def test_nested(tmp_path):
    db = tmp_path / "test.db"
    sentinel = object()
    with Recorder.open(db, project="sample") as rec:
        fail = ValueError("private")

        @rec.wrap("inner")
        def inner(obj):
            if obj is None:
                raise fail
            return obj

        outer = rec.wrap("outer", lambda: inner(sentinel))
        with rec.run(agent="demo", task="test") as run:
            assert outer() is sentinel
            with pytest.raises(ValueError) as err:
                inner(None)
            assert err.value is fail
        assert rec.current_run is None and outer() is sentinel
        assert rec.flush()
    with Store(db) as dbs:
        (r,) = dbs.runs()
        assert r["run_id"] == run.id and r["complete"] and r["verdict"] == "unknown"
        first, second, third = r["calls"]
        assert second["parent_call_id"] == first["call_id"]
        assert third["status"] == "error"


def test_coroutines(tmp_path):
    async def scenario():
        with Recorder.open(tmp_path / "test.db", project="demo") as rec:
            delay = rec.wrap("wait", asyncio.sleep)
            with pytest.raises(asyncio.CancelledError), rec.run(agent="bot", task="stop"):
                task = asyncio.create_task(delay(10))
                await asyncio.sleep(0)
                task.cancel()
                await task
            assert rec.current_run is None

            async def job(i):
                obj = object()
                with rec.run(agent="bot", task="work") as run:
                    with run.call("find") as call:
                        (ref,) = call.results([Resource("wiki", str(i))])
                    assert await delay(0, result=obj) is obj
                    assert rec.current_run is run
                    run.present([ref])

            await asyncio.gather(*(job(i) for i in range(100)))

    asyncio.run(scenario())
    with Store(tmp_path / "test.db") as db:
        runs = db.runs()
        assert len(runs) == 101 and all(r["complete"] for r in runs)
        assert runs[0]["status"] == runs[0]["calls"][0]["status"] == "cancelled"
        assert len({r["resources"][0]["resource_key"] for r in runs[1:]}) == 100
        assert all(len(r["calls"]) == 2 for r in runs[1:])
