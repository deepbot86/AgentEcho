"""Run from the repository root after editing contract.py."""

import json
import sys
from pathlib import Path

from agent_feedback.contract import FEEDBACK, SCHEMAS

folder = Path(__file__).resolve().parents[1] / "src/agent_feedback/schemas/v1"
for name, schema in [("feedback", FEEDBACK), ("event", {"oneOf": list(SCHEMAS.values())})]:
    path = folder / f"{name}.schema.json"
    body = (
        json.dumps({"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}, indent=2)
        + "\n"
    )
    if "--check" in sys.argv:
        if path.read_text() != body:
            raise SystemExit(f"stale schema: {name}")
    else:
        path.write_text(body)
