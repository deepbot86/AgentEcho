"""Reports count distinct runs, preserve denominators, and keep unknowns visible."""

import math
from collections import Counter, defaultdict

from .contract import HOOKS


def fraction(n, d):
    return {"numerator": n, "denominator": d, "rate": round(n / d, 4) if d else None}


def latency(items):
    durations = sorted(item["duration_ms"] for item in items if item["duration_ms"] is not None)

    def percentile(p):
        if durations:
            return round(durations[math.ceil(len(durations) * p) - 1], 3)
        return None

    return dict(p50_ms=percentile(0.50), p95_ms=percentile(0.95))


def _totals(rows):
    eligible = [r for r in rows if r["complete"]]
    checks = Counter(r["verdict"] for r in eligible)
    passed = checks["pass"]
    verified = passed + checks["fail"]
    submitted = sum(r["survey"] in ("valid", "partial", "empty") for r in eligible)
    scheduled = sum(r["survey"] not in ("disabled", "sampled_out", None) for r in eligible)
    return dict(
        runs=len(rows),
        completed=sum(r["status"] == "completed" for r in rows),
        incomplete=len(rows) - len(eligible),
        verified=verified,
        passed=passed,
        failed=checks["fail"],
        unknown=checks["unknown"],
        verification=fraction(verified, len(eligible)),
        pass_rate=fraction(passed, verified),
        survey_coverage=fraction(submitted, scheduled),
        survey_status=dict(Counter(r["survey"] or "missing" for r in rows)),
        **latency(eligible),
    )


def summary(rows):
    tasks = defaultdict(list)
    for r in rows:
        tasks[r["task"] or "unknown"].append(r)
    return {**_totals(rows), "tasks": {t: _totals(v) for t, v in sorted(tasks.items())}}


def resources(rows):
    counts = defaultdict(Counter)
    fields = (
        "returned",
        "shown",
        "shown_unknown",
        "cited",
        "cited_unknown",
        "opened",
        "reused",
        "assessed",
        "helpful",
        "navigation",
        "mixed",
    )
    for r in rows:
        if r["complete"]:
            for x in r["resources"]:
                key = (r["task"], x["source_type"], x["key_version"], x["resource_key"])
                counts[key].update({f: int(x[f]) for f in fields})
    return [
        dict(
            task=t,
            source_type=s,
            key_version=v,
            resource_key=k,
            **c,
            helpful_given_assessed=fraction(c["helpful"], c["assessed"]),
            assessment_coverage=fraction(c["assessed"], c["shown"]),
        )
        for (t, s, v, k), c in sorted(counts.items(), key=lambda x: (-x[1]["shown"], x[0]))
    ]


def tools(rows):
    groups = defaultdict(list)
    reports = defaultdict(Counter)
    runs = Counter()
    for r in rows:
        if not r["complete"]:
            continue
        names = {}
        for c in r["calls"]:
            key = (r["task"], c["tool"])
            groups[key].append(c)
            names[c["call_id"]] = key
        runs.update(set(names.values()))
        for a in r["assessments"]:
            if a["target"] == "call" and a["source"] == "agent":
                reports[names[a["id"]]][a["role"]] += 1
    return [
        dict(
            task=t,
            tool=name,
            calls=len(calls),
            runs=runs[t, name],
            retries=sum("retry_of" in c for c in calls),
            errors=sum(c["status"] == "error" for c in calls),
            timeouts=sum(c["status"] == "timeout" for c in calls),
            cancelled=sum(c["status"] == "cancelled" for c in calls),
            assessments=dict(reports[t, name]),
            **latency(calls),
        )
        for (t, name), calls in sorted(groups.items())
    ]


def paths(rows):
    groups = defaultdict(list)
    for r in rows:
        if r["path"] and r["complete"]:
            groups[
                r["task"],
                r["agent"],
                r["agent_version"],
                bool(r["parent_run_id"]),
                r["path"]["version"],
                r["path"]["digest"],
            ].append(r)
    return [
        dict(task=t, agent=a, agent_version=v, child=child, **group[0]["path"], **_totals(group))
        for (t, a, v, child, _, _), group in sorted(
            groups.items(), key=lambda x: (-len(x[1]), str(x[0]))
        )
    ]


def choices(rows):
    """Only explicit, discretionary agent choices with observed alternatives enter the denominator."""
    options = Counter()
    chosen = Counter()
    excluded = 0
    for r in rows:
        for d in r["decisions"]:
            if "selected_tool" not in d:
                continue
            offered = set(d.get("tool_options", []))
            if (
                not r["complete"]
                or d["source"] != "agent"
                or d.get("selection_mode") != "discretionary"
                or d.get("candidate_coverage") != "complete"
                or len(offered) < 2
            ):
                excluded += 1
                continue
            for name in offered:
                options[r["task"], name] += 1
            chosen[r["task"], d["selected_tool"]] += 1
    return {
        "excluded": excluded,
        "options": [
            dict(task=t, tool=name, chosen=fraction(chosen[t, name], count))
            for (t, name), count in sorted(options.items())
        ],
    }


def inspect_run(db, run_id):
    matches = [r for r in db.runs() if r["run_id"] == run_id]
    if not matches:
        raise ValueError("unknown_run")
    r = matches[0]
    return {
        **r,
        "missing_hooks": sorted(set(HOOKS["enum"]) - set(r["hooks"])),
        "children": [x["run_id"] for x in db.runs() if x["parent_run_id"] == run_id],
        "events": db.events(run_id),
    }


REPORTS = {
    "summary": summary,
    "resources": resources,
    "tools": tools,
    "paths": paths,
    "choices": choices,
}
