import asyncio
import json
from pathlib import Path

import pytest

from agent_feedback import Recorder, Resource
from agent_feedback.feedback import parse
from agent_feedback.reports import choices, resources
from agent_feedback.storage import Store


def item(ref, role="direct"):
    return dict(target="ref", id=ref, role=role, issue="none")


def test_membership_duplicates_and_limits(tmp_path):
    with Recorder.open(tmp_path / "d", project="p") as rec:
        with rec.run(agent="bot", task="a") as a, a.call("tool") as c:
            (old,) = c.results([Resource("wiki", "a")])
        with rec.run(agent="bot", task="b", hooks=["survey"]) as b:
            with b.call("tool") as c:
                x, y, z = c.results([Resource("wiki", k) for k in "xyz"])
            b.present([x, y])
            valid = item(x)
            conflict = item(y)
            entries = [
                valid,
                valid,
                conflict,
                item(y, "dead_end"),
                conflict,
                item(old),
                item(z),
                item("forged"),
            ]
            assert b.feedback({"assessments": entries}, report_id="one") == "partial"
            assert b.feedback({"assessments": [item(y)]}, report_id="one") == "duplicate"
            assert b.feedback(dict(assessments=[valid], verdict="pass")) == "invalid"
            assert b.feedback({"assessments": [item(y)]}, source="evaluator") == "valid"
            assert b.feedback_tool()(assessments=[item(x, "dead_end")]) == {"status": "valid"}
            assert b.feedback(dict(assessments=[])) == "empty"
            assert b.feedback_schema()["properties"]["assessments"]["items"]["properties"]["id"][
                "enum"
            ] == sorted([x, y, c.id])
    with Store(tmp_path / "d") as db:
        a, b = db.runs()
        assert b["verdict"] == "unknown"
        assert len(b["assessments"]) == 3
        assert sum(r["assessed"] for r in b["resources"]) == 1
        assert b["resources"][0]["mixed"] and b["resources"][0]["helpful"]
        assert b["complete"] and a["complete"]
        assert len(b["calls"]) == 1


@pytest.mark.parametrize(
    "value",
    [
        None,
        {"assessments": None},
        "{",
        "z" * 8193,
        dict(assessments=[item("x")] * 9),
        {"assessments": [dict(item("x"), extra="private")]},
        '{"assessments":[],"assessments":[]}',
        b"\xff",
        {"assessments": [item("x", "fake")]},
    ],
)
def test_malformed(value):
    assert parse(value, {"x"}, set())[1] == "invalid"


def test_unknown_and_repeated_occurrences(tmp_path):
    with Recorder.open(tmp_path / "d", project="p") as rec:
        for i in range(3):
            hooks = ["exposure", "citations"] if i else []
            with rec.run(agent="bot", task="ask", hooks=hooks) as run:
                with run.call("find") as call:
                    a, b, _local = call.results(
                        [Resource("wiki", "page", revision=v, chunk_id=v) for v in ["a", "b"]]
                        + [Resource("wiki")]
                    )
                if i == 1:
                    run.present([a], delivery="unknown")
                    assert run.feedback(dict(assessments=[item(a)])) == "invalid"
                if i == 2:
                    run.decision(
                        "rerank",
                        selected_refs=[b, a],
                        candidate_refs=[a, b],
                        candidate_coverage="complete",
                        index_version="v3",
                        policy_version="v2",
                    )
                    run.present([a, b])
                    turn = run.present([a])
                    run.cite([], turn=turn)
                    run.feedback(dict(assessments=[item(a), item(b, "dead_end")]))
    with Store(tmp_path / "d") as db:
        rs = db.runs()
        x, y, _ = rs[2]["candidates"]
        assert x["ref"] != y["ref"] and x["resource_key"] == y["resource_key"]
        assert x["revision"] != y["revision"] and x["chunk_key"] != y["chunk_key"]
        (r,) = resources(rs)
        assert r["returned"] == 3 and r["shown_unknown"] == 2 and r["shown"] == 1
        assert r["assessed"] == r["helpful"] == r["mixed"] == 1
        assert r["cited_unknown"] == 2
        assert rs[2]["decisions"][0]["selected_refs"] == [y["ref"], x["ref"]]


def test_async_surveys(tmp_path):
    async def successful(facts):
        return dict(assessments=[item(facts["refs"][0])])

    async def slow(facts):
        await asyncio.sleep(2)

    async def broken(facts):
        raise RuntimeError("private")

    async def scenario():
        async with Recorder.open(tmp_path / "d", project="p") as rec:
            for cb, probability in [(successful, 1), (slow, 1), (broken, 1), (successful, 0)]:
                with rec.run(agent="agent", task="help", hooks=["survey"]) as run:
                    with run.call("search") as call:
                        (ref,) = call.results([Resource("wiki", "one")])
                    run.present([ref])
                    run.retrospective(cb, probability=probability, timeout=0.03)
                    assert run.retrospective(cb, probability=probability) is None

    asyncio.run(scenario())
    with Store(tmp_path / "d") as db:
        rows = db.runs()
        assert [r["survey"] for r in rows] == ["valid", "timeout", "error", "disabled"]
        assert rows[0]["resources"][0]["helpful"]
        assert db.events(rows[1]["run_id"])[-1]["kind"] == "survey.ended"


def test_discretionary_choice_denominator(tmp_path):
    with Recorder.open(tmp_path / "d", project="p") as rec:
        with rec.run(agent="shopper", task="stock") as run:
            for source, mode, coverage in [
                ("agent", "discretionary", "complete"),
                ("host", "required", "complete"),
                ("agent", "discretionary", "truncated"),
            ]:
                run.decision(
                    "select_tool",
                    source=source,
                    selection_mode=mode,
                    tool_options=["a", "b"],
                    selected_tool="b",
                    candidate_coverage=coverage,
                )
    with Store(tmp_path / "d") as db:
        c = choices(db.runs())
        assert c["excluded"] == 2
        assert [x["chosen"]["rate"] for x in c["options"]] == [0, 1]


def test_schema_export():
    from jsonschema import Draft202012Validator

    from agent_feedback.contract import FEEDBACK, SCHEMAS

    folder = Path(__file__).parents[1] / "src/agent_feedback/schemas/v1"
    contract = json.loads((folder / "event.schema.json").read_text())
    assert contract["oneOf"] == list(SCHEMAS.values())
    Draft202012Validator.check_schema(contract)
    validator = Draft202012Validator(contract)
    for line in (Path(__file__).parent / "fixtures/demo.jsonl").read_text().splitlines():
        validator.validate(json.loads(line))
    schema = json.loads((folder / "feedback.schema.json").read_text())
    schema.pop("$schema")
    assert schema == FEEDBACK
    Draft202012Validator.check_schema(schema)


def test_prepared_context_is_not_an_exposure(tmp_path):
    with Recorder.open(tmp_path / "d", project="p") as rec:
        with rec.run(agent="q", task="search", hooks=["exposure", "survey"]) as run:
            with run.call("find") as call:
                a, b = call.results([Resource("docs", "a"), Resource("docs", "b")])
            spec = run.feedback_schema(pending_refs=[a, b, "forged"], visible_calls=[])
            ids = spec["properties"]["assessments"]["items"]["properties"]["id"]["enum"]
            assert set(ids) == {a, b}
            run.present([a])
            hidden = dict(item(call.id), target="call")
            assert (
                run.feedback({"assessments": [item(a), item(b), hidden]}, visible_calls=[])
                == "partial"
            )
    with Store(tmp_path / "d") as db:
        (data,) = db.runs()
        assert [a["id"] for a in data["assessments"]] == [a]
        assert [x["shown"] for x in data["resources"]] == [True, False]
