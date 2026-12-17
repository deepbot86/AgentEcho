"""Deterministic run projections. Evidence from different sources stays separate."""

import hashlib
from collections import defaultdict

from .contract import canonical
from .state import State


def signature(calls, layered):
    levels = defaultdict(list)
    depth = {}
    for index, c in enumerate(calls):
        parents = list(c["depends_on"])
        if "retry_of" in c:
            parents.append(c["retry_of"])
        level = 1 + max((depth[x] for x in parents), default=-1) if layered else index
        depth[c["call_id"]] = level
        levels[level].append(c["tool"])
    layers = [sorted(levels[i]) for i in sorted(levels)]
    version = "layers-v1" if layered else "sequence-v1"
    digest = hashlib.sha256((version + ":" + canonical(layers)).encode()).hexdigest()
    return dict(version=version, digest=digest, layers=layers, attempts=len(calls))


def verdict(state, required):
    active = {
        name: state.checks[check]["verdict"]
        for (scope, name, _), check in state.active.items()
        if scope == "task"
    }
    facts = {active.get(name, "unknown") for name in required}
    if "fail" in facts:
        return "fail"
    return "pass" if facts == {"pass"} else "unknown"


def project(events, lost=False):
    """Also tolerate interrupted streams so inspect can explain missing data."""
    state = State()
    issues = set()
    if lost:
        issues.add("writer_loss")
    start = {}
    end = {}
    candidates = {}
    calls = {}
    turns = {}
    cited = set()
    citations_observed = False
    opened = set()
    reused = set()
    decisions = []
    assessments = []
    survey = None
    for seq, e in enumerate(events, 1):
        kind, p = e["kind"], e["payload"]
        if e["seq"] != seq:
            issues.add("sequence_gap")
        try:
            state.accept(kind, p)
        except ValueError as exc:
            issues.add(str(exc))
            continue
        if kind == "run.started":
            start = p
        elif kind == "call.started":
            calls[p["call_id"]] = {**p, "seq": seq, "status": None, "duration_ms": None}
            reused.update(p.get("input_refs", []))
        elif kind == "call.ended":
            calls[p["call_id"]].update(p)
        elif kind == "results.returned":
            for item in p["items"]:
                candidates[item["ref"]] = {**item, "call_id": p["call_id"]}
        elif kind == "context.presented":
            turns[p["turn_id"]] = p
        elif kind == "resource.opened":
            opened.add(p["ref"])
        elif kind == "answer.cited":
            citations_observed = True
            cited.update(p["refs"])
        elif kind == "feedback.reported":
            assessments.extend(
                {**a, "source": e["source"], "report_id": p["report_id"]} for a in p["assessments"]
            )
        elif kind == "decision.made":
            decisions.append({**p, "source": e["source"], "seq": seq})
        elif kind == "survey.ended":
            survey = p["status"]
        elif kind == "run.ended":
            end = p
    if not end:
        issues.add("missing_end")
    if not start:
        issues.add("missing_start")
    if end.get("dropped_count"):
        issues.add("dropped_events")
    if state.finished != state.calls.keys():
        issues.add("unfinished_calls")
    hooks = set(start.get("hooks", []))
    exposure_known = (
        bool(turns) and "exposure" in hooks and all(t["delivery"] == "sent" for t in turns.values())
    )
    roles = defaultdict(set)
    for a in assessments:
        if a["source"] == "agent" and a["target"] == "ref" and a["role"] != "uncertain":
            roles[a["id"]].add(a["role"])

    groups = defaultdict(set)
    resources = []
    for ref, item in candidates.items():
        if item["stable"]:
            groups[item["resource_key"], item["key_version"], item["source_type"]].add(ref)
    for (key, version, source), refs in groups.items():
        used = set().union(*(roles[r] for r in refs))
        good = bool(used - {"dead_end"})
        shown = bool(refs & state.shown)
        resources.append(
            dict(
                resource_key=key,
                key_version=version,
                source_type=source,
                returned=True,
                shown=shown,
                cited=bool(refs & cited),
                opened=bool(refs & opened),
                shown_unknown=not shown and not exposure_known,
                cited_unknown=not refs & cited
                and ("citations" not in hooks or not citations_observed),
                reused=bool(refs & reused),
                assessed=bool(used),
                helpful=good,
                navigation="navigation" in used,
                mixed=good and "dead_end" in used,
            )
        )

    return dict(
        run_id=events[0]["run_id"],
        started_at=events[0]["occurred_at"],
        agent=start.get("agent"),
        task=start.get("task"),
        agent_version=start.get("agent_version"),
        parent_run_id=start.get("parent_run_id"),
        parent_call_id=start.get("parent_call_id"),
        rule_version=start.get("rule_version"),
        hooks=sorted(hooks),
        status=end.get("status", "incomplete"),
        duration_ms=end.get("duration_ms"),
        complete=not issues,
        issues=sorted(issues),
        verdict=verdict(state, start.get("required_checks", [])),
        survey=survey,
        resources=resources,
        calls=list(calls.values()),
        candidates=list(candidates.values()),
        assessments=assessments,
        decisions=decisions,
        checks=list(state.checks.values()),
        active_checks=list(state.active.values()),
        turns=list(turns.values()),
        path=None if issues else signature(calls.values(), "dependencies" in hooks),
    )
