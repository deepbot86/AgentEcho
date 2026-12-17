# Agent Feedback SDK guide

[Quickstart](../README.md#try-it-offline) · [Examples](../examples) · [Wire schema](../src/agent_feedback/schemas/v1/event.schema.json) · [Security](../SECURITY.md)

## Start at the boundary you control

Open one `Recorder` for the application lifetime. Wrap a function with `rec.wrap("alias", fn)` or decorate it with `@rec.wrap("alias")`. A wrapped call outside a run passes through. Synchronous functions and coroutines retain their original return values and exceptions. A returned generator counts only the time to produce the generator.

Use a run per objective. Pass a short category like `orders.returns` as the task. Give each retry its own call and pass `retry_of=first_call`. Use `depends_on=[search]` for real dependencies. A nested call has a parent but no inferred data dependency. When delegating, pass `parent_call=dispatch` to the new run. Context variables isolate concurrent async tasks. Pass the run handle explicitly to separate threads and finish their work before closing it.

The [callback bridge](../examples/import_spans.py) maps external identifiers to local handles in memory. Map only approved operation names and statuses. Imported durations describe the original calls. The run duration describes the time spent replaying the callbacks.

## Walk through a retrieval

This complete example records one decision, one exposure and one citation. The example stands in for a transport that has confirmed the request was sent.

```python
from agent_feedback import Recorder, Resource

with Recorder.open(
    "retrieval.sqlite3",
    project="example",
    required_checks={"returns": ["answer_match"]},
    rule_version="v1",
) as rec:
    with rec.run(
        agent="support",
        task="returns",
        hooks=["candidates", "exposure", "citations", "decisions", "survey"],
    ) as run:
        with run.call("wiki.search") as call:
            refs = call.results([Resource("wiki", "old"), Resource("wiki", "current")])
        choice = run.decision(
            "select_context",
            candidate_refs=refs,
            selected_refs=refs[1:],
            selection_mode="default",
            candidate_coverage="complete",
            policy_version="policy-v2",
        )
        turn = run.present(refs[1:], decision_id=choice)
        run.cite(refs[1:], turn=turn)
        assessments = [
            {"target": "ref", "id": ref, "role": "direct", "issue": "none"} for ref in refs[1:]
        ]
        run.feedback({"assessments": assessments})

    accepted = rec.check(run.id, check_id="first", name="answer_match", verdict="pass")
    print(run.id, accepted)
```

1. Record the ordered candidate set after authorization. Pass a durable connector ID and optionally `revision` and `chunk_id`. Each occurrence gets its own ref. Omitting a stable ID makes the result local to that run and excludes it from cross-run resource counts.
2. Record the candidate order, the ranker's output and the final sent order separately. A decision can carry `policy_version`, `index_version` and a host-generated `decision_id`. The host can store authorized pre-decision features in its own system keyed by project, run and decision. The SDK does not store query embeddings.
3. Keep the application's request independent of telemetry. Call `present` at final dispatch after trimming. Omit it for a known pre-send failure and use `delivery="unknown"` for uncertain dispatch. A sent result may still go unused. A call to `cite([], turn=turn)` records an observed empty citation list.
4. Declare only the hooks you instrument. Supported names are `candidates`, `exposure`, `citations`, `dependencies`, `survey`, `decisions` and `opens`. Missing observations stay visible in inspection. Declare `dependencies` only when you captured the full graph.
5. Pass `input_refs` to the next call when a result actually flows into it. Use `call.opened(ref)` for an explicit open. Adjacency alone does not establish either relationship.

## Collect feedback

**Passive** is the default. No model call is made. For **inline** feedback, build the request with `run.feedback_schema(pending_refs=selected, visible_calls=[])`. Pending refs do not count as exposures. After the final dispatch hook records what was sent, pass only the returned assessment envelope to `run.feedback(value, visible_calls=[])`. To allow call assessments, pass the same list of visible call IDs to both methods. Omitting the list makes all calls in this run eligible. Keep the public answer separate so malformed feedback cannot invalidate it.

The [feedback schema](../src/agent_feedback/schemas/v1/feedback.schema.json) allows up to eight entries and 8 KiB. Only shown refs and eligible local call IDs can be assessed. Never expose a call ID the agent should not see. Repeated identical entries collapse, conflicting entries for one target are omitted, and invalid entries have bounded diagnostics. Pass the same host-generated `report_id` for a replay. `run.feedback_tool(report_id)` binds one invocation and accepts the envelope as keyword arguments. Do not expose recorder methods directly as model tools.

For a **retrospective**, call `run.retrospective(async_callback, probability=0.1)` after delivery. It receives a dictionary of shown refs and call ID to tool alias mappings. The default probability is zero. Use `source="evaluator"` for a separate judge. A recorder permits up to 32 outstanding cooperative callbacks, each with one attempt and a deadline of at most two seconds. Use `async with Recorder.open(...)` at service scope or await `rec.drain()` before closing. See [async_bot.py](../examples/async_bot.py).

## Verify a task

Set `required_checks` per task. Each run stores its rule version and check names. A required failure yields fail. All required checks must pass for pass. Missing requirements or results yield unknown. Delivery, call and resource checks are independent of task checks. Specify `target_id` for call or resource checks.

Append checks **after** the run closes. You may reopen the same database. A correction must have a fresh ID and supersede the active check on the same scope, target and name.

```python
with Recorder.open("retrieval.sqlite3", project="example") as rec:
    corrected = rec.check(
        run.id, check_id="second", name="answer_match", verdict="fail", supersedes="first"
    )
```

Check the returned boolean. A rejected correction leaves the previous verdict intact. The timeline keeps both events when a correction succeeds. Use the original event times for chronological analysis. The destination's receipt timestamps change during import.

## Read the reports

All commands take `--db PATH`. Add `--json` for machine-readable output. Aggregate reports, dashboard and export support `--task`, `--since` and `--until`. Times apply to run starts in UTC, inclusive at the start and exclusive at the end.

| Command | Interpretation |
| --- | --- |
| `demo` | Append a synthetic batch to a dedicated project called `demo`. |
| `inspect RUN_ID` | Follow the timeline, including retries, links, missing hooks and checks. JSON includes the full minimized events. |
| `summary` | Pass rate divides passes by known checks at task level. Verification coverage divides verified tasks by complete captures. Survey coverage counts valid, partial and empty responses among observed survey attempts. |
| `resources` | Count a stable resource at most once per run. A helpful role is direct, supporting, navigation or verification. Only non-uncertain acting-agent reports count as assessed. Mixed means helpful and dead-end evidence coexist. |
| `tools` | Count attempts, distinct runs, retries, failures, timeouts, latency and explicit call assessments. |
| `paths` | Group by task, agent, version, child status and signature. `layers-v1` uses dependency depth and retry edges. `sequence-v1` uses start order when edges are unavailable. |
| `choices` | Divide selections by known opportunities per tool. Only explicit discretionary agent decisions with a complete list of at least two alternatives qualify. See [choices.py](../examples/choices.py). |
| `dashboard -o FILE` | Write a self-contained HTML file with expandable run details. |
| `doctor` | Check SQLite integrity and show data loss, incomplete captures and retention settings. |
| `rebuild` | Regenerate derived snapshots from events. No missing evidence is fabricated. |

Incomplete runs remain inspectable but are excluded from resource, path and outcome rates. A run can complete while instrumentation loses events. Missing denominators appear as a dash in text and null in JSON. Decisions can include a known selection probability with scope `action`, `slate` or `conditional_slot`. Never substitute a model score or a survey probability. No rate estimates causal impact.

## Export and replay

```bash
agent-feedback export --db demo.sqlite3 -o demo.jsonl
agent-feedback import demo.jsonl --project demo --db replay.sqlite3
agent-feedback import demo.jsonl --project demo --db replay.sqlite3 --trusted
agent-feedback summary --db replay.sqlite3
```

The first import validates without committing events. The destination file and project can be initialized. The second accepts the file's authority to record checks. Only use it with a trusted source. Conflicting IDs or invalid references reject the batch. Replaying identical events is safe. Export skips incomplete captures and children missing an eligible parent in the filtered set. Check the skipped count. Reports and imports operate in memory, so use manageable local batches.

The wheel includes [v1 JSON Schemas](../src/agent_feedback/schemas/v1) and [the SQLite migration](../src/agent_feedback/migrations/001.sql). Use the [synthetic JSONL](../tests/fixtures/demo.jsonl) as an interoperability fixture. The runtime checks membership and sequence rules beyond structural validation.

## Operate locally

- Use one writer per local SQLite file. Close the recorder before maintenance. Independent workers can use separate files with the same project and operator-managed `key` of at least 32 secret bytes. Merge their trusted exports by replay. Keys never appear in exports. Different key versions keep identities separate. A changed or missing key prevents reopening for capture.
- The recorder uses WAL and a queue of 4,096 events by default. The writer batches at most 100 events or 100 ms. A full queue or failed write can lose events. Check `rec.counters`, supply a lightweight `health(code, count)` callback and call `rec.flush(timeout=5)` before reading externally. A successful flush alone does not guarantee lossless capture. A crash can lose buffered data.
- Initialization reports configuration errors explicitly. Use `Recorder.disabled()` if the host chooses to continue without storage. Keep the original application result independent of the recorder and any report IDs.
- Set `retention_days=30` on open to configure a cutoff. Nothing is deleted automatically. Preview with `agent-feedback purge --db feedback.sqlite3 --retention --dry-run` or specify `--before 2026-01-01`. Only `--apply` deletes data. Selection uses root starts and includes all child runs. See [security and retention](../SECURITY.md).
