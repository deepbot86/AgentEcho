"""Four offline runs with deliberately different evidence and outcomes."""

from .recorder import Recorder, Resource

RULES = {"pto": ["policy_match"], "code": ["regression_suite"]}


def _people(rec, first):
    with rec.run(
        agent="people",
        task="pto",
        agent_version="v1",
        hooks=[
            "candidates",
            "exposure",
            "citations",
            "dependencies",
            "opens",
            "decisions",
            "survey",
        ],
    ) as run:
        with run.call("search") as search:
            if first:
                initial, _draft = search.results(
                    [Resource("faq", "leave", "v2"), Resource("draft", "draft")]
                )
            else:
                (initial,) = search.results([Resource("policy", "carryover", "v7")])
        turn = run.present([initial])
        choice = run.decision(
            "open", candidate_refs=[initial], selected_refs=[initial], source="agent", turn_id=turn
        )
        with run.call(
            "open", depends_on=[search], decision_id=choice, input_refs=[initial]
        ) as opened:
            opened.opened(initial)
            (policy,) = opened.results([Resource("policy", "carryover", "v7")])
        final = run.present([policy])
        with run.call("lookup", depends_on=[opened], input_refs=[policy]):
            pass
        run.cite([policy] if first else [], turn=final)
        if first:
            run.feedback(
                {
                    "assessments": [
                        dict(target="ref", id=initial, role="navigation", issue="stale"),
                        dict(target="ref", id=policy, role="direct", issue="none"),
                    ]
                }
            )
        else:
            run.survey_status("timeout", duration_ms=2000)
    if first:
        rec.check(
            run.id, check_id="sent", name="message_delivered", scope="delivery", verdict="pass"
        )
    else:
        rec.check(run.id, check_id="policy", name="policy_match", verdict="pass")
    return run.id


def _code(rec, retry):
    with rec.run(
        agent="developer",
        task="code",
        agent_version="v1",
        hooks=["dependencies", "survey", "decisions"],
    ) as run:
        with run.call("search") as search:
            pass
        with run.call("edit", depends_on=[search]) as edit:
            pass
        try:
            with run.call("test", depends_on=[edit]) as test:
                if retry:
                    raise TimeoutError
        except TimeoutError:
            choice = run.decision("retry", reason_code="error", selection_mode="required")
            with run.call("test", retry_of=test, decision_id=choice):
                pass
        run.feedback(
            {"assessments": [dict(target="call", id=edit.id, role="direct", issue="none")]}
        )
    rec.check(
        run.id, check_id="tests", name="regression_suite", verdict="pass" if retry else "fail"
    )
    return run.id


def demo(path):
    with Recorder.open(path, project="demo", required_checks=RULES) as rec:
        ids = [_people(rec, True), _people(rec, False), _code(rec, True), _code(rec, False)]
        if not rec.flush() or rec.counters:
            raise RuntimeError("demo_capture_failed")
    return dict(zip("ABCD", ids, strict=True))
