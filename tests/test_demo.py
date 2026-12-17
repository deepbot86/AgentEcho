import json
from pathlib import Path

from agent_feedback.demo import demo
from agent_feedback.reports import REPORTS, inspect_run, paths, resources, summary, tools
from agent_feedback.storage import Store

EXPECTED = json.loads((Path(__file__).parent / "fixtures/expected.json").read_text())


def subset(actual, expected):
    assert {k: actual[k] for k in expected} == expected


def test_golden(tmp_path):
    path = tmp_path / "demo.db"
    ids = demo(path)
    with Store(path) as db:
        rows = db.runs()
        s = summary(rows)
        assert [s[k] for k in list(EXPECTED)[:6]] == list(EXPECTED.values())[:6]
        assert s["verification"]["rate"] == 0.75 and s["pass_rate"]["rate"] == 0.6667
        assert (
            sorted([[p["task"], p["runs"], p["attempts"]] for p in paths(rows)])
            == EXPECTED["paths"]
        )
        assert paths(rows)[0]["verified"] == 1
        for r in resources(rows):
            subset(r, EXPECTED[r["source_type"]])
        assert len(resources(rows)) == 3
        subset(next(t for t in tools(rows) if t["tool"] == "test"), EXPECTED["test"])
        a, b, c, d = (inspect_run(db, ids[key]) for key in "ABCD")
        assert a["assessments"][0]["issue"] == "stale" and a["verdict"] == "unknown"
        assert len(b["turns"]) == 2 and b["survey"] == "timeout"
        assert d["assessments"][0]["role"] == "direct" and d["verdict"] == "fail"
        for name in (
            "calls",
            "candidates",
            "assessments",
            "runs",
            "edges",
            "checks",
            "paths",
            "resource_runs",
            "exposures",
        ):
            assert db.db.execute(f"SELECT count(*) FROM {name}").fetchone()[0] > 0
    demo(path)
    with Store(path) as db:
        assert len(db.runs()) == 8


def test_round_trip(tmp_path):
    original = tmp_path / "first.db"
    exported = tmp_path / "runs.jsonl"
    demo(original)
    with Store(original, writable=True) as source:
        n = source.export(exported)["events"]
        expected = source.runs()
        for _ in range(2):
            result = source.ingest(exported, trusted=True)
            assert result["added"] == 0 and result["duplicates"] == n
    with Store(tmp_path / "second.db", "demo") as dest:
        assert dest.ingest(exported)["added"] == 0
        assert not dest.runs()
        assert dest.ingest(exported, trusted=True)["added"] == n
        assert dest.rebuild() == dict(rebuilt=4, incomplete=0)
        for report in REPORTS.values():
            assert report(expected) == report(dest.runs())
