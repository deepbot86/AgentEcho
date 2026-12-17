"""Import synthetic spans without inferring exposure or dependency edges."""

import json
from pathlib import Path

from agent_feedback import Recorder
from agent_feedback.adapters import CallbackAdapter

ALLOWED = {"search_v2": "search", "read_v3": "open"}


def main():
    spans = json.loads(Path(__file__).with_name("spans.json").read_text())
    with Recorder.open("spans.sqlite3", project="traces") as rec:
        bridge = CallbackAdapter(rec)
        bridge.start_run("external-job", agent="support", task="returns")
        for span in spans:
            if span["operation"] not in ALLOWED:
                continue
            bridge.start_call("external-job", span["id"], tool=ALLOWED[span["operation"]])
            bridge.end_call(
                "external-job",
                span["id"],
                duration_ms=span["duration_ms"],
                status="ok" if span["ok"] else "error",
            )
        run_id = bridge.end_run("external-job")
    print(f"agent-feedback inspect {run_id} --db spans.sqlite3")


if __name__ == "__main__":
    main()
