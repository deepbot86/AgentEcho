"""The terminal and JSON interfaces share the same report functions."""

import argparse
import json
import shlex
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .contract import canonical
from .demo import demo
from .reports import REPORTS, inspect_run
from .storage import Store


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except ValueError:
        raise argparse.ArgumentTypeError("expected a date or ISO 8601 timestamp") from None


def parser():
    root = argparse.ArgumentParser(
        prog="agent-feedback", description="Follow a result from search to a verified outcome."
    )
    subs = root.add_subparsers(dest="action", required=True)
    help_text = {
        "demo": "Append four synthetic runs to a demo database",
        "inspect": "Read a run timeline and its evidence",
        "summary": "Compare completion and task verification",
        "resources": "Count shown, cited and assessed resources",
        "tools": "Count attempts, retries and errors",
        "paths": "Compare repeated tool paths",
        "choices": "Measure choices among explicitly observed alternatives",
        "dashboard": "Write a self-contained interactive HTML report",
        "doctor": "Check integrity, losses and capture gaps",
        "rebuild": "Regenerate projections from the event log",
        "export": "Write minimized JSONL without overwriting an existing file",
        "import": "Validate JSONL, adding events only with --trusted",
        "purge": "Preview or delete root families before a cutoff",
    }
    for name, help_line in help_text.items():
        p = subs.add_parser(name, help=help_line, description=help_line)
        p.add_argument("--db", required=True, type=Path)
        p.add_argument("--json", action="store_true", help="Emit JSON on stdout")
        if name in REPORTS or name in ("export", "dashboard"):
            p.add_argument("--task")
            p.add_argument("--since", type=timestamp, help="Inclusive UTC start")
            p.add_argument("--until", type=timestamp, help="Exclusive UTC end")
        if name == "inspect":
            p.add_argument("run_id")
        if name in ("export", "dashboard"):
            p.add_argument("--output", "-o", type=Path, required=True)
        if name == "import":
            p.add_argument("file", type=Path)
            p.add_argument("--project", required=True)
            p.add_argument(
                "--trusted",
                action="store_true",
                help="Accept the entire file, including validator authority",
            )
        if name == "purge":
            p.add_argument("--task")
            cutoff = p.add_mutually_exclusive_group(required=True)
            cutoff.add_argument("--before", type=timestamp)
            cutoff.add_argument(
                "--retention", action="store_true", help="Use the configured retention_days"
            )
            mode = p.add_mutually_exclusive_group()
            mode.add_argument("--dry-run", action="store_true")
            mode.add_argument("--apply", action="store_true", help="Delete matching families")
    return root


def execute(a):
    kind = a.action
    if kind == "demo":
        return demo(a.db)
    if kind == "import":
        with Store(a.db, a.project) as db:
            return db.ingest(a.file, trusted=a.trusted)
    with Store(a.db, writable=kind in ("purge", "rebuild")) as db:
        if kind == "doctor":
            return db.doctor()
        if kind == "rebuild":
            return db.rebuild()
        if kind == "inspect":
            return inspect_run(db, a.run_id)
        if kind == "purge":
            cutoff = a.before
            if a.retention:
                if "retention_days" not in db.settings:
                    raise ValueError("retention_disabled")
                cutoff = timestamp(
                    (
                        datetime.now(UTC) - timedelta(days=int(db.settings["retention_days"]))
                    ).isoformat()
                )
            return db.purge(cutoff, a.apply, a.task)
        filters = dict(task=a.task, since=a.since, until=a.until)
        if kind == "export":
            return db.export(a.output, **filters)
        rows = db.runs(**filters)
        if kind == "dashboard":
            from .dashboard import render

            render(db.project, rows, a.output)
            return {"dashboard": str(a.output), "runs": len(rows)}
        return REPORTS[kind](rows)


def _ratio(obj):
    return f"{obj['numerator']}/{obj['denominator']}" if obj["denominator"] else "—"


def _table(headers, rows):
    cells = [[str(x) if x is not None else "—" for x in row] for row in [headers, *rows]]
    widths = [max(map(len, col)) for col in zip(*cells, strict=True)]
    return "\n".join(
        "  ".join(item.ljust(width) for item, width in zip(row, widths, strict=True)).rstrip()
        for row in cells
    )


def _timeline(data):
    calls = {c["call_id"]: c["tool"] for c in data["calls"]}
    names = {c["ref"]: c["source_type"] + "#" + c["ref"][:6] for c in data["candidates"]}

    def label(x):
        return calls.get(x, names.get(x, x))

    def labels(values):
        return ", ".join(map(label, values)) or "∅"

    lines = [
        f"{data['task']} · {data['status']} · task {data['verdict']}",
        "Missing hooks  " + (", ".join(data["missing_hooks"]) or "none"),
    ]
    for e in data["events"]:
        p = e["payload"]
        k = e["kind"]
        if k == "call.started":
            text = p["tool"]
            if p.get("input_refs"):
                text += " ← " + labels(p["input_refs"])
            if p.get("retry_of"):
                text += " (retry)"
        elif k == "results.returned":
            text = labels(x["ref"] for x in p["items"])
        elif k in ("context.presented", "answer.cited"):
            text = labels(p["refs"]) + " " + p.get("delivery", "")
        elif k == "feedback.reported":
            text = ", ".join(
                f"{label(a['id'])} {a['role']} ({a['issue']})" for a in p["assessments"]
            )
        elif k == "resource.opened":
            text = label(p["ref"])
        elif k == "check.recorded":
            text = f"{p['scope']} / {p['name']} {p['verdict']}"
        elif k == "decision.made":
            text = p["action"] + " " + p.get("selected_tool", labels(p["selected_refs"]))
        else:
            text = p.get("status", data["agent"] or "unknown")
        lines.append(f"{e['seq']:>3}  {k:<19} {e['source']:<10} {text}".rstrip())
    if data["issues"]:
        lines.append("Excluded  " + ", ".join(data["issues"]))
    return "\n".join(lines)


def human(kind, data, db):
    if kind == "demo":
        return (
            "Four synthetic runs recorded\n"
            + "\n".join(f"  {k}  {v}" for k, v in data.items())
            + (
                f"\n\nagent-feedback inspect {data['A']} --db {shlex.quote(str(db))}\n"
                f"agent-feedback dashboard --db {shlex.quote(str(db))} -o report.html"
            )
        )
    if kind == "inspect":
        return _timeline(data)
    if kind == "summary":
        return _table(
            [
                "Task",
                "Runs",
                "Completed",
                "Incomplete",
                "Verified",
                "Passed",
                "Unknown",
                "Surveys",
                "p50 ms",
                "p95 ms",
            ],
            [
                [
                    task,
                    r["runs"],
                    r["completed"],
                    r["incomplete"],
                    _ratio(r["verification"]),
                    _ratio(r["pass_rate"]),
                    r["unknown"],
                    _ratio(r["survey_coverage"]),
                    r["p50_ms"],
                    r["p95_ms"],
                ]
                for task, r in [*data["tasks"].items(), ("All", data)]
            ],
        )
    if kind == "resources":
        return _table(
            [
                "Task",
                "Resource",
                "Returned",
                "Shown",
                "Unclear",
                "Cited",
                "Reused",
                "Assessed",
                "Helpful",
                "Mixed",
            ],
            [
                [
                    r["task"],
                    r["source_type"] + "#" + r["resource_key"][:6],
                    r["returned"],
                    r["shown"],
                    r["shown_unknown"],
                    r["cited"]
                    if not r["cited_unknown"]
                    else f"{r['cited']} + {r['cited_unknown']}?",
                    r["reused"],
                    _ratio(r["assessment_coverage"]),
                    _ratio(r["helpful_given_assessed"]),
                    r["mixed"],
                ]
                for r in data
            ],
        )
    if kind == "tools":
        return _table(
            [
                "Task",
                "Tool",
                "Runs",
                "Calls",
                "Retries",
                "Errors",
                "Timeouts",
                "p95 ms",
                "Assessments",
            ],
            [
                [
                    r["task"],
                    r["tool"],
                    r["runs"],
                    r["calls"],
                    r["retries"],
                    r["errors"],
                    r["timeouts"],
                    r["p95_ms"],
                    canonical(r["assessments"]),
                ]
                for r in data
            ],
        )
    if kind == "choices":
        return (
            _table(
                ["Task", "Tool", "Chosen / offered"],
                [[x["task"], x["tool"], _ratio(x["chosen"])] for x in data["options"]],
            )
            + f"\nExcluded decisions  {data['excluded']}"
        )
    if kind == "paths":
        return _table(
            ["Task", "Agent", "Format", "Runs", "Passed", "Unknown", "Path"],
            [
                [
                    p["task"] + (" (child)" if p["child"] else ""),
                    p["agent"],
                    p["version"],
                    p["runs"],
                    _ratio(p["pass_rate"]),
                    p["unknown"],
                    " → ".join(" + ".join(layer) for layer in p["layers"]),
                ]
                for p in data
            ],
        )
    return json.dumps(data, indent=2, ensure_ascii=False)


def main(argv=None):
    a = parser().parse_args(argv)
    try:
        data = execute(a)
        print(canonical(data) if a.json else human(a.action, data, a.db))
        return 0
    except (OSError, ValueError, RuntimeError, sqlite3.Error, OverflowError) as exc:
        message = {FileExistsError: "output_exists", FileNotFoundError: "missing_file"}.get(
            type(exc)
        )
        if not message:
            message = str(exc) if type(exc) in (ValueError, RuntimeError) else "storage_error"
        print(f"agent-feedback: {message}", file=sys.stderr)
        return 2
