"""Local, self-contained report. No scripts, remote assets or API calls."""

from collections import Counter
from html import escape
from importlib.resources import files
from itertools import groupby

from .reports import paths, summary
from .storage import private_file

TEAL = "#58e4ba"
PALE = "#f3f6ff"
MUTED = "#a8b5cf"
AMBER = "#ffc57a"


def _text(x, y, value, size=16, color=PALE, weight=500, anchor="start", mono=False):
    font = "monospace" if mono else "DejaVu Sans, sans-serif"
    return (
        f'<text x="{x}" y="{y}" fill="{color}" font-family="{font}" '
        f'text-anchor="{anchor}" font-weight="{weight}" font-size="{size}">{escape(str(value))}</text>'
    )


def trail(run):
    """One row per stable resource. Markers are observations, not funnel requirements."""
    rows = sorted(run["resources"], key=lambda x: (not x["shown"], x["cited"], x["source_type"]))
    height = 208 + len(rows) * 68
    title = f"Resource trail · {run['task']}"
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1040 {height}" width="1040" height="{height}" role="img">',
        f"<title>{escape(title)}</title>",
        f'<rect width="1040" height="{height}" rx="22" fill="#10192d"/>',
        '<g fill="#58e4ba"><rect x="36" y="34" width="6" height="12" rx="3"/>'
        '<rect x="46" y="24" width="6" height="22" rx="3"/>'
        '<rect x="56" y="29" width="6" height="17" rx="3"/></g>',
        _text(77, 43, "AGENT FEEDBACK", 15, TEAL, 700, mono=True),
        _text(36, 88, "Resource trail", 30, weight=700),
        _text(1004, 42, f"TASK   /   {str(run['task'])[:20].upper()}", 15, MUTED, 600, "end", True),
        _text(
            1004,
            84,
            "Outcome   ·   " + run["verdict"],
            18,
            TEAL if run["verdict"] == "pass" else AMBER,
            600,
            "end",
        ),
    ]
    stages = [
        ("returned", "Returned"),
        ("shown", "Shown"),
        ("reused", "Reused"),
        ("cited", "Cited"),
    ]
    xs = [259, 392, 525, 658]
    parts.append(_text(36, 140, "Resource", 16, MUTED, 600))
    parts.append(_text(772, 140, "Agent assessment", 16, MUTED, 600))
    for x, (_, name) in zip(xs, stages, strict=True):
        parts.append(_text(x, 140, name, 16, MUTED, 600, "middle"))
    refs = {x["ref"]: x["resource_key"] for x in run["candidates"]}
    labels = Counter(r["source_type"] for r in rows)
    for i, r in enumerate(rows):
        y = 190 + 68 * i
        parts.append(f'<path d="M36 {y - 34}H1004" stroke="#2b3750"/>')
        name = r["source_type"]
        if labels[name] > 1:
            name = name[:8] + "·" + r["resource_key"][:5]
        parts.append(
            _text(36, y + 6, name if len(name) < 15 else name[:13] + "…", 17, PALE, 600, mono=True)
        )
        previous = False
        for x, (field, _) in zip(xs, stages, strict=True):
            value = r[field]
            unknown = r.get(field + "_unknown")
            if x != xs[0]:
                attr = (
                    'stroke="#488f87"'
                    if previous and value
                    else 'stroke="#394762" stroke-dasharray="4 6"'
                )
                parts.append(f'<path d="M{x - 119} {y}H{x - 14}" stroke-width="2" {attr}/>')
            if value:
                parts.append(
                    f'<circle cx="{x}" cy="{y}" r="12" fill="{TEAL}"/>'
                    f'<path d="M{x - 5} {y}l3.5 4 7-8" fill="none" stroke="#0d3642" stroke-width="2.8" stroke-linecap="round"/>'
                )
            elif unknown:
                parts.append(_text(x, y + 6, "?", 18, AMBER, 700, "middle"))
            else:
                parts.append(
                    f'<circle cx="{x}" cy="{y}" r="9" stroke="#61718d" fill="none" stroke-width="2"/>'
                )
            previous = value
        facts = [
            a
            for a in run["assessments"]
            if a["source"] == "agent"
            and a["target"] == "ref"
            and refs.get(a["id"]) == r["resource_key"]
        ]
        if not facts:
            parts.append(_text(772, y + 6, "Unassessed", 17, MUTED))
        elif len({(a["role"], a["issue"]) for a in facts}) > 1:
            parts.append(_text(772, y + 6, "Multiple reports", 17, AMBER, 600))
        else:
            a = facts[0]
            parts.append(_text(772, y + 6, a["role"].replace("_", " ").capitalize(), 17, PALE, 600))
            if a["issue"] != "none":
                parts.append(_text(1004, y + 6, a["issue"], 14, AMBER, 500, "end", True))
    parts.extend(
        [
            f'<path d="M36 {height - 52}H1004" stroke="#2b3750"/>',
            _text(36, height - 20, "Reused = passed to another tool", 14, MUTED),
            _text(
                1004,
                height - 20,
                "●  Observed       ○  No record       ?  Unknown",
                14,
                MUTED,
                500,
                "end",
            ),
            "</svg>",
        ]
    )
    return "\n".join(parts)


def _ratio(s):
    return f"{s['numerator']} / {s['denominator']}" if s["denominator"] else "—"


def _card(run, expanded=False):
    state = run["verdict"] if run["complete"] else "incomplete"
    name = escape(str(run["agent"] or "Unknown agent"))
    rows = []
    reports = run["assessments"]
    names = {item["ref"]: item["source_type"] for item in run["candidates"]}
    for c in run["calls"]:
        refs = ", ".join(names.get(v, "?") for v in c.get("input_refs", []))
        uses = [
            a["role"]
            for a in reports
            if a["target"] == "call" and a["id"] == c["call_id"] and a["source"] == "agent"
        ]
        label = c["tool"] + (" ↻" if "retry_of" in c else "")
        rows.append(
            "<tr>"
            + "".join(
                "<td>" + escape(str(v)) + "</td>"
                for v in [
                    label,
                    refs or "—",
                    c["status"] or "missing",
                    c["duration_ms"],
                    ", ".join(uses) or "—",
                ]
            )
            + "</tr>"
        )
    checks = []
    for c in run["checks"]:
        active = c["check_id"] in run["active_checks"]
        checks.append(
            escape(
                f"{c['scope']} / {c['name']} · {c['verdict']}" + ("" if active else " (superseded)")
            )
        )
    visual = f'<div class="scroll">{trail(run)}</div>' if run["resources"] else ""
    issues = escape(", ".join(run["issues"]))
    return f"""<details{" open" if expanded else ""}><summary>{name} <code>{run["run_id"][:8]}</code>
    <small>{len(rows)} calls · {run["status"]}</small><b class="{state}">{state}</b></summary>
    <div class="inside">{visual}<p>{issues}</p>
    <div class="scroll"><table><thead><tr><th>Tool</th><th>Inputs</th><th>Status</th><th>ms</th><th>Agent report</th></tr></thead>
    <tbody>{"".join(rows)}</tbody></table></div>
    <p>Survey · {run["survey"] or "missing"} &nbsp; / &nbsp; Checks · {" · ".join(checks) or "none"}</p>
    <code>{run["run_id"]}</code></div></details>"""


def render(project, runs, path):
    template = files("agent_feedback").joinpath("dashboard.html").read_text()
    s = summary(runs)
    metrics = [
        ("Runs", s["runs"]),
        ("Verified", _ratio(s["verification"])),
        ("Passed", _ratio(s["pass_rate"])),
        ("Unknown", s["unknown"]),
        ("Incomplete", s["incomplete"]),
    ]
    content = [
        '<div class="metrics">'
        + "".join(f"<div>{label}<strong>{value}</strong></div>" for label, value in metrics)
        + "</div>"
    ]
    content.append("<p>Verified among complete captures · Passed among verified tasks</p>")
    if not runs:
        content.append("<h2>No runs match these filters.</h2>")
    grouped = groupby(sorted(runs, key=lambda r: r["task"] or ""), key=lambda r: r["task"])
    for task, items in grouped:
        group = list(items)
        content.append(
            f"<h2>{escape(task or 'Unknown task')} <small>{len(group)} runs</small></h2>"
        )
        for p in paths(group):
            route = " → ".join(" + ".join(layer) for layer in p["layers"])
            content.append(
                f'<div class="route"><code>{escape(route) or "No calls"}</code><small>{p["runs"]}× · {_ratio(p["pass_rate"])} passed</small></div>'
            )
        content.extend(
            _card(r, expanded=i == 0 and bool(r["resources"])) for i, r in enumerate(group)
        )
    body = template.replace("{{project}}", escape(project)).replace(
        "{{content}}", "\n".join(content)
    )
    with private_file(path) as out:
        out.write(body.encode())
