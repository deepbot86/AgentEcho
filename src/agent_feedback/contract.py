"""The v1 wire contract. Generate the public schemas with scripts/schemas.py."""

import json
import math
import re
from datetime import UTC, datetime
from uuid import uuid4


def uid():
    return str(uuid4())


def now():
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def canonical(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


def require(condition, code="bad_value"):
    if not condition:
        raise ValueError(code)


def enum(words):
    return {"type": "string", "enum": words.split()}


def array(items, limit=2048):
    return {"type": "array", "items": items, "maxItems": limit}


def record(required, **optional):
    return {
        "type": "object",
        "additionalProperties": False,
        "required": list(required),
        "properties": {**required, **optional},
    }


TOKEN = {"type": "string", "pattern": "^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,79}$"}
UUID = {"type": "string", "pattern": "^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$"}
DIGEST = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
COUNT = {"type": "integer", "minimum": 0, "maximum": 2147483647}
POSITIVE = {**COUNT, "minimum": 1}
DURATION = {"type": "number", "minimum": 0, "maximum": 1e12}
PROBABILITY = {**DURATION, "maximum": 1}
HOOKS = enum("candidates exposure citations dependencies survey decisions opens")
ASSESSMENT = record(
    dict(
        target=enum("ref call"),
        id=TOKEN,
        role=enum("direct supporting navigation verification dead_end uncertain"),
        issue=enum("none stale wrong_scope duplicate contradiction error insufficient unknown"),
    )
)
FEEDBACK = record(dict(assessments=array(ASSESSMENT, 8)))
ITEM = record(
    dict(
        ref=TOKEN,
        resource_key=DIGEST,
        source_type=TOKEN,
        rank=POSITIVE,
        stable={"type": "boolean"},
        key_version=TOKEN,
        revision={"type": ["string", "null"], "pattern": DIGEST["pattern"]},
    ),
    chunk_key=DIGEST,
)

# Source is fixed by the integration, never taken from a model response.
EVENTS = {
    "run.started": (
        "host",
        record(
            dict(
                agent=TOKEN,
                task=TOKEN,
                hooks=array(HOOKS, 10),
                required_checks=array(TOKEN, 64),
                rule_version=TOKEN,
            ),
            agent_version=TOKEN,
            model=TOKEN,
            harness_version=TOKEN,
            policy_version=TOKEN,
            parent_run_id=UUID,
            parent_call_id=TOKEN,
        ),
    ),
    "call.started": (
        "host",
        record(
            dict(call_id=TOKEN, tool=TOKEN, depends_on=array(TOKEN)),
            retry_of=TOKEN,
            parent_call_id=TOKEN,
            input_refs=array(TOKEN),
            decision_id=TOKEN,
        ),
    ),
    "results.returned": (
        "host",
        record(
            dict(call_id=TOKEN, items=array(ITEM)), candidate_count=COUNT, retrieval_policy=TOKEN
        ),
    ),
    "context.presented": (
        "host",
        record(
            dict(turn_id=TOKEN, refs=array(TOKEN), delivery=enum("sent unknown")),
            decision_id=TOKEN,
            context_policy=TOKEN,
        ),
    ),
    "resource.opened": ("host", record(dict(ref=TOKEN, call_id=TOKEN), operation=TOKEN)),
    "decision.made": (
        "host agent",
        record(
            dict(
                decision_id=TOKEN,
                action=enum(
                    "open use skip retry switch_tool delegate stop rerank select_context select_tool"
                ),
                selected_refs=array(TOKEN),
            ),
            candidate_refs=array(TOKEN),
            turn_id=TOKEN,
            reason_code=enum("stale wrong_scope duplicate insufficient error complete unknown"),
            tool_options=array(TOKEN),
            selected_tool=TOKEN,
            policy_version=TOKEN,
            index_version=TOKEN,
            candidate_coverage=enum("complete truncated unknown"),
            selection_mode=enum("discretionary required default unknown"),
            selection_probability={**PROBABILITY, "exclusiveMinimum": 0},
            probability_scope=enum("action slate conditional_slot"),
        ),
    ),
    "call.ended": (
        "host",
        record(
            dict(call_id=TOKEN, status=enum("ok error timeout cancelled"), duration_ms=DURATION),
            error_code=TOKEN,
            output_refs=array(TOKEN),
        ),
    ),
    "answer.cited": ("host", record(dict(turn_id=TOKEN, refs=array(TOKEN)), claim_id=TOKEN)),
    "feedback.reported": (
        "agent evaluator",
        record(
            dict(report_id=TOKEN, assessments=array(ASSESSMENT, 8)),
            survey_version=TOKEN,
            collector_mode=enum("inline tool retrospective"),
        ),
    ),
    "survey.ended": (
        "host",
        record(
            dict(status=enum("disabled sampled_out empty valid partial invalid timeout error")),
            duration_ms=DURATION,
            sampled_probability=PROBABILITY,
            invalid_count=COUNT,
            report_id=TOKEN,
        ),
    ),
    "run.ended": (
        "host",
        record(
            dict(
                status=enum("completed failed cancelled"), duration_ms=DURATION, dropped_count=COUNT
            ),
            termination_code=TOKEN,
        ),
    ),
    "check.recorded": (
        "validator",
        record(
            dict(
                check_id=TOKEN,
                name=TOKEN,
                scope=enum("task delivery call resource"),
                verdict=enum("pass fail unknown"),
            ),
            target_id=TOKEN,
            validator_version=TOKEN,
            supersedes=TOKEN,
        ),
    ),
}
ENVELOPE = dict(
    schema_version={"type": "integer", "const": 1},
    project=TOKEN,
    run_id=UUID,
    event_id=UUID,
    seq=POSITIVE,
    occurred_at={"type": "string", "pattern": r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$"},
)


def event_schema(kind):
    sources, payload = EVENTS[kind]
    return record(
        {
            **ENVELOPE,
            "kind": {"type": "string", "const": kind},
            "source": enum(sources),
            "payload": payload,
        }
    )


SCHEMAS = {k: event_schema(k) for k in EVENTS}


def validate(schema, value):
    """Validate exactly the small JSON Schema subset used in this module."""
    kind = schema["type"]
    if isinstance(kind, list):
        if value is None:
            return
        kind = "string"
    if kind == "object":
        fields = schema["properties"]
        require(
            type(value) is dict and fields.keys() >= value.keys() >= set(schema["required"]),
            "bad_fields",
        )
        for name, item in value.items():
            validate(fields[name], item)
    elif kind == "array":
        require(type(value) is list and len(value) <= schema["maxItems"])
        for item in value:
            validate(schema["items"], item)
    elif kind == "string":
        require(type(value) is str and len(value) <= 80)
        if "pattern" in schema:
            require(re.fullmatch(schema["pattern"], value) is not None, "bad_token")
        if "enum" in schema:
            require(value in schema["enum"], "bad_enum")
    elif kind == "boolean":
        require(type(value) is bool)
    elif kind in ("number", "integer"):
        require(
            type(value) is int
            or (kind == "number" and type(value) is float and math.isfinite(value))
        )
        if "minimum" in schema:
            require(schema["minimum"] <= value <= schema["maximum"])
        if "exclusiveMinimum" in schema:
            require(value > schema["exclusiveMinimum"])
    else:
        raise RuntimeError("unsupported_schema")
    if "const" in schema:
        require(value == schema["const"])


def validate_event(e):
    require(type(e) is dict and e.get("schema_version") == 1, "unknown_version")
    require(e.get("kind") in SCHEMAS, "unknown_kind")
    validate(SCHEMAS[e["kind"]], e)
    datetime.fromisoformat(e["occurred_at"])
