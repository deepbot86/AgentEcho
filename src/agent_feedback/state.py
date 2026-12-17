"""Per-run reference integrity, shared by the live recorder and replay."""

from .contract import require

LATE = {"feedback.reported", "survey.ended", "check.recorded"}


class State:
    def __init__(self):
        self.started = self.ended = False
        self.calls = {}
        self.finished = set()
        self.refs = set()
        self.returned = set()
        self.turns = {}
        self.shown = set()
        self.reports = set()
        self.decisions = set()
        self.checks = {}
        self.active = {}

    def accept(self, kind, p):
        require(self.started or kind == "run.started", "missing_start")
        require(not self.ended or kind in LATE, "after_end")
        call = p.get("call_id")
        if kind == "run.started":
            require(not self.started, "duplicate_start")
            require(("parent_call_id" in p) == ("parent_run_id" in p))
            self.started = True
        elif kind == "call.started":
            require(call not in self.calls, "duplicate_call")
            deps = set(p["depends_on"])
            for field in ("retry_of", "parent_call_id"):
                if field in p:
                    deps.add(p[field])
            require(deps <= self.calls.keys(), "unknown_dependency")
            require(set(p.get("input_refs", ())) <= self.refs, "unknown_ref")
            require(
                "decision_id" not in p or p["decision_id"] in self.decisions, "unknown_decision"
            )
            self.calls[call] = p["tool"]
        elif kind in ("call.ended", "results.returned", "resource.opened"):
            require(call in self.calls and call not in self.finished, "inactive_call")
            if kind == "results.returned":
                refs = {x["ref"] for x in p["items"]}
                require(
                    call not in self.returned
                    and len(refs) == len(p["items"])
                    and not refs & self.refs,
                    "duplicate_results",
                )
                require(all(item["rank"] == n for n, item in enumerate(p["items"], 1)), "bad_rank")
                require(p.get("candidate_count", len(refs)) >= len(refs), "bad_count")
                self.refs.update(refs)
                self.returned.add(call)
            elif kind == "resource.opened":
                require(p["ref"] in self.refs, "unknown_ref")
            else:
                require(set(p.get("output_refs", ())) <= self.refs, "unknown_ref")
                self.finished.add(call)
        elif kind == "context.presented":
            refs = set(p["refs"])
            require(refs <= self.refs and len(refs) == len(p["refs"]), "unknown_or_duplicate_ref")
            require(p["turn_id"] not in self.turns, "duplicate_turn")
            require(
                "decision_id" not in p or p["decision_id"] in self.decisions, "unknown_decision"
            )
            sent = refs if p["delivery"] == "sent" else set()
            self.turns[p["turn_id"]] = sent
            self.shown.update(sent)
        elif kind == "answer.cited":
            require(
                p["turn_id"] in self.turns and set(p["refs"]) <= self.turns[p["turn_id"]],
                "unseen_citation",
            )
        elif kind == "decision.made":
            require(p["decision_id"] not in self.decisions, "duplicate_decision")
            options = set(p.get("candidate_refs", self.refs))
            require(set(p["selected_refs"]) <= options <= self.refs, "unknown_option")
            require("turn_id" not in p or p["turn_id"] in self.turns, "unknown_turn")
            require(
                "tool_options" not in p
                or "selected_tool" not in p
                or p["selected_tool"] in p["tool_options"],
                "unknown_tool",
            )
            require(
                ("selection_probability" in p) == ("probability_scope" in p), "probability_scope"
            )
            self.decisions.add(p["decision_id"])
        elif kind == "feedback.reported":
            require(p["report_id"] not in self.reports, "duplicate_report")
            seen = set()
            for a in p["assessments"]:
                key = (a["target"], a["id"])
                require(
                    key not in seen
                    and a["id"] in (self.shown if a["target"] == "ref" else self.calls),
                    "ineligible",
                )
                seen.add(key)
            self.reports.add(p["report_id"])
        elif kind == "check.recorded":
            scope = p["scope"]
            target = p.get("target_id")
            if scope in ("resource", "call"):
                require(
                    target in (self.refs if scope == "resource" else self.calls), "unknown_target"
                )
            else:
                require(target is None, "unexpected_target")
            key = (scope, p["name"], target)
            require(
                p["check_id"] not in self.checks and self.active.get(key) == p.get("supersedes"),
                "conflicting_check",
            )
            self.checks[p["check_id"]] = p
            self.active[key] = p["check_id"]
        elif kind == "run.ended":
            self.ended = True
