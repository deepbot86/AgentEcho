# Agent Feedback SDK design

[Project overview](../README.md) · [Usage guide](guide.md) · [Wire contract](../src/agent_feedback/schemas/v1/event.schema.json)

**Status** · Design rationale and acceptance criteria for the 0.1 preview. The usage guide and generated schemas describe the shipped interfaces. The first release focuses on local feedback collection and analysis. Retrieval, reranking, online learning and changes to agent behavior are outside this release.

## 1. The first question the product should answer

An employee asks a Slack bot whether unused vacation carries over. The bot searches the company wiki, opens an old FAQ, follows a link to a benefits policy, then fetches a regional addendum. The answer cites only the addendum.

A list of API calls tells the developer what ran. A citation list tells them what appeared in the answer. The link between the FAQ and the current policy becomes visible when the host records which result the agent followed. If a future ranker learns that every uncited document was useless, it may remove that path.

The SDK should produce a record like this from one run. Names below are synthetic aliases.

| Resource | Observed behavior | Agent feedback | Observed link |
|---|---|---|---|
| FAQ v2 | Shown, opened, link followed | Useful for navigation, outdated for the answer | Link led to policy |
| Policy v7 | Shown, opened | Supporting context | Policy ID passed to regional lookup |
| Regional addendum v3 | Shown, cited | Used in answer | Citation ID matched. Correctness unknown |
| Draft policy | Returned by search, filtered before model input | No assessment | None |

The Slack message was delivered. The answer is **unverified** unless a separate check tests its substance. A useful first release can already report which resources are frequently used, which tools often need retries and which paths recur across runs. Nobody has to click a rating button.

### Product rules

- Capture observable actions and short structured assessments. Never request private reasoning, scratchpads or hidden model states.
- Keep three sources of evidence distinct throughout storage, reports and export. The harness observes behavior, the agent reports usefulness, and a validator checks an outcome.
- Preserve uncertainty. An unmentioned result, an unseen result and an explicitly rejected result have different meanings.
- Treat a run as a sequence of decisions with dependencies. Preserve repeated calls, parallel work and handoffs.
- Leave tool selection, permissions, prompts and responses under host control. The default installation makes zero network calls and zero additional model calls.
- Make feedback useful immediately. A developer can answer the questions in section 9 from a local database without training a model.

## 2. Integrate at the boundary the developer controls

| Available integration point | What the SDK can collect | What stays unknown |
|---|---|---|
| Tool dispatcher or decorator | Attempts, timing, errors, extracted resource IDs | Which results reached the model |
| Retriever and context builder | Candidate order, truncation, actual exposure | Whether the model relied on an item |
| Structured final output or feedback callback | Citations and agent assessments | Whether the answer was correct |
| Test runner, policy checker or application callback | Named checks and delayed outcomes | Which individual item caused success |
| Closed bot exposing only request and response | Run boundary and explicit references if provided | Intermediate calls and resource use |

Start with the dispatcher. Add hooks as the host exposes them. A generic wrapper cannot discover the internals of a closed agent. Each run advertises which hooks were active so missing instrumentation never looks like zero engagement.

### Target installation and first run

A developer should be able to clone this repository, wrap a tool dispatcher, and inspect the first run locally in under ten minutes. A team with several harnesses should be able to compare their behavior using the same event format.

From a fresh clone on Python 3.11 or newer, support these commands without credentials, a database server or a model download.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
agent-feedback demo --db ./demo.sqlite3
agent-feedback summary --db ./demo.sqlite3
agent-feedback paths --db ./demo.sqlite3
python -m pytest -q
```

The demo uses deterministic fake tools and scripted agent feedback. Print the generated run IDs and the command to inspect one. Refuse to overwrite existing data. Repeated demos append a fresh batch.

### Minimal Python integration

```python
from agent_feedback import Recorder

with Recorder.open("./feedback.sqlite3", project="acme") as rec:
    search = rec.wrap("wiki.search", existing_search)
    with rec.run(agent="people_bot", task="pto.carryover") as run:
        results = search(employee_question)
        answer = build_answer(results)
```

The host supplies `existing_search`, `employee_question` and `build_answer`. The wrapper records the operation and timing only. It forwards all arguments, preserves the return object and propagates application exceptions. A clean context exit records `completed` with outcome `unknown`. The question, returned text and answer stay in the application.

### Rich integration with one assessment per task

```python
from agent_feedback import Recorder, Resource

with Recorder.open("./feedback.sqlite3", project="acme") as rec:
    with rec.run(
        agent="people_bot",
        task="pto.carryover",
        hooks=["candidates", "exposure", "citations", "survey"],
    ) as run:
        with run.call("wiki.search") as call:
            docs = existing_search(employee_question)
            refs = call.results([Resource("wiki", d.stable_id, revision=d.version) for d in docs])
        # The host sends selected snippets independently of telemetry.
        selected = [0, 2]
        request = [docs[i].snippet for i in selected]
        visible = [refs[i] for i in selected if i < len(refs)]
        schema = run.feedback_schema(pending_refs=visible, visible_calls=[])
        delivery = host_dispatch(employee_question, request, visible, schema)
        # The transport has now confirmed both items were sent without trimming.
        turn = run.present(visible)
        reply = host_parse_response(delivery)
        run.cite(reply.citations, turn=turn)
        run.feedback(reply.feedback, source="agent", visible_calls=[])
        deliver(reply.answer)
        run_id = run.id
    # A separate, trusted application check may arrive later.
    rec.check(
        run_id, check_id="delivery-1", name="message_delivered", scope="delivery", verdict="pass"
    )
```

The host supplies dispatch and response parsing. For inline assessments, bind occurrence IDs to the request in host code before dispatch. Pass only the final visible IDs to the feedback parser. In a real adapter mark exposure at dispatch after final truncation. If dispatch fails before sending, omit exposure. If delivery to the model is uncertain, mark it unknown. Strip the feedback field before returning the public answer. A malformed feedback field must never invalidate an otherwise usable answer.

## 3. What to build

```mermaid
flowchart TD
    A["Host agent or bot"] --> B["Dispatcher and context hooks"]
    A --> C["Optional agent assessment"]
    D["Application checks"] --> E["Validate and minimize fields"]
    B --> E
    C --> E
    E --> F["Bounded local queue"]
    F --> G["SQLite event log"]
    G --> H["Run and resource views"]
    H --> I["CLI reports and JSONL export"]
```

Implement a small framework-independent core. Put provider-specific types at the edges. The local path must work with ordinary functions, async functions and a Slack-style message handler. Include a generic callback adapter that maps external run and call IDs to SDK handles. Provide an example of importing sanitized spans from an existing tracing system using fixtures. Only map explicitly recognized fields. Missing exposure and assessment fields stay unknown.

For other languages, publish versioned JSON Schemas and a local JSONL importer. A JavaScript bot can emit the same events into a file and import them without embedding Python. A hosted collector, remote transport, Slack credentials, framework-specific packages and an always-on sidecar can wait.

## 4. Event contract

One run represents one user objective or scheduled job. A conversation can contain many runs. A retry within a run is a new attempt. A delegated agent gets a child run linked to the parent call. Use opaque IDs with no user content. Every event has the same envelope.

```json
{
  "schema_version": 1,
  "project": "acme",
  "run_id": "r1",
  "event_id": "e5",
  "seq": 5,
  "occurred_at": "2026-12-16T18:00:02.120000Z",
  "kind": "context.presented",
  "source": "host",
  "payload": {
    "turn_id": "t1",
    "refs": ["d1", "d3"],
    "delivery": "sent"
  }
}
```

Use UUIDs for production event and run IDs. Short fixture aliases in this document are for readability. Assign `seq` atomically per run starting at 1. Use UTC for wall time and a monotonic clock for duration. Sequence records observation order, which does not imply causality. The run owner sequences events. External workers use child runs or submit callbacks to that owner. For checks after shutdown the local writer allocates the next sequence in a transaction after the run has closed.

| Kind | Required payload | Optional details |
|---|---|---|
| `run.started` | agent, task, hooks, required_checks, rule_version | agent version, model alias, harness version, parent run and call, policy version |
| `call.started` | call_id, tool, depends_on | retry_of, parent_call_id, input_refs, decision_id |
| `results.returned` | call_id, ordered items | candidate count before truncation, retrieval policy |
| `context.presented` | turn_id, ordered refs, delivery | decision_id, context policy |
| `resource.opened` | ref, call_id | operation |
| `decision.made` | decision_id, action, selected_refs | candidate_refs, turn_id, reason_code |
| `call.ended` | call_id, status, duration_ms | error_code, output_refs |
| `answer.cited` | turn_id, refs | opaque claim ID |
| `feedback.reported` | report_id, assessments | survey version, collector mode |
| `survey.ended` | status | duration_ms, sampled probability |
| `run.ended` | status, duration_ms, dropped_count | termination code |
| `check.recorded` | check_id, name, scope, verdict | target_id, validator version, supersedes |

Each returned item has `ref`, `resource_key`, `revision` (nullable), `source_type` 1-based `rank`, `stable` and `key_version`. A chunked resource can also carry an opaque `chunk_key`. A ref identifies one occurrence within a run. Seeing the same page twice produces two refs and one stable resource key. Use a fresh turn ID per context assembly. A ref may be presented in several turns. Track tool operations separately from the resources they return. An API mutation with no document can receive an assessment by call ID.

Use bounded enums for action (`open`, `use`, `skip`, `retry`, `switch_tool`, `delegate`, `stop`, `rerank`, `select_context`, `select_tool`) and reason (`stale`, `wrong_scope`, `duplicate`, `insufficient`, `error`, `complete`, `unknown`). Emit decisions only from an observable host choice or explicit structured agent output. Record the source. A retry is observable. Its motivation may be unknown.

Calls end in `ok`, `error`, `timeout` or `cancelled`. Runs end in `completed`, `failed` or `cancelled`. Missing end events mean incomplete capture. Preserve incomplete runs for diagnosis. Never silently count them as failures. A completed run can have a failed task check.

### Identity and lineage

- Have the connector choose a durable upstream ID such as page ID, repository plus file path, or API operation name. Store a project-specific HMAC-SHA256 over a canonical JSON array of source namespace and ID. Keep revision separately, using an opaque version key. Never hash a signed URL as the stable identity. If there is no durable identifier, issue a run-local key and exclude it from cross-run counts.
- Generate a local project key on first use, store it separately with restricted access and support an operator-supplied key. Record a key version. Changing keys breaks joins unless the owner provides a migration. Never export the secret.
- A child call references its direct dependencies. A retry references the prior attempt. A navigation edge requires evidence such as an input ref passed to the next tool. Two adjacent events alone establish order only.
- Keep candidate order and presentation order separately. When the host reveals a choice among tools, use a decision with tool option IDs in an optional typed `tool_options` field and the chosen operation in `selected_tool`. Never infer the available choices from the entire installed tool catalog.

## 5. Collect feedback directly from agents

Offer three modes. The operator selects one per integration.

1. **Passive** is the default. Capture hooks, explicit citations, data passed between tools and independent checks. No survey.
2. **Inline** adds an optional structured field to a response the host already requests. Supply a schema fragment and a parser. The application owns the prompt and model call.
3. **Retrospective** runs a host-provided callback after the answer is delivered. Give it the eligible IDs and allowlisted facts. The host can reuse its own conversation context under its own data policy. The SDK never sends a transcript. An evaluator that did not participate must be labeled `evaluator`, distinct from `agent`.

Also expose the same parser as a host-registerable `report_feedback` tool. Bind the handler to the active run in application code. The model supplies no project, run ID, source, outcome or permissions. Acknowledge receipt locally. Exclude this tool from task trajectories and prevent recursive surveys.

### Suggested instruction for the acting agent

> Return at most eight assessments of resources or tool calls from this task. Use only the supplied IDs. Include items that directly supported the result, helped you find another source, verified an action, or led to a dead end. Mark an outdated source as such even if it helped you navigate. Omit items you cannot assess. An empty list is valid. Supply only the requested fields. Do not include reasoning, quotations, user data or a transcript.

```json
{
  "assessments": [
    {"target": "ref", "id": "d1", "role": "navigation", "issue": "stale"},
    {"target": "ref", "id": "d3", "role": "direct", "issue": "none"},
    {"target": "call", "id": "c4", "role": "dead_end", "issue": "wrong_scope"}
  ]
}
```

| Field | Contract |
|---|---|
| `target` | `ref` or `call` |
| `id` | Run-local presented ref or visible call ID supplied by the host |
| `role` | `direct`, `supporting`, `navigation`, `verification`, `dead_end`, `uncertain` |
| `issue` | `none`, `stale`, `wrong_scope`, `duplicate`, `contradiction`, `error`, `insufficient`, `unknown` |

Generate a strict schema with no extra properties. Validate membership again in code. Limit encoded response to 8 KiB and eight entries. Reject malformed envelopes. Drop invalid entries with a bounded diagnostic count, collapse identical duplicates and omit conflicting duplicates for one target within a report. Keep independent reports separate. Bind one report ID per invocation so replay cannot inflate counts.

Sample retrospectives per run using a deterministic hash of run ID and configured probability. Default probability zero. Configure a bounded background worker, one attempt and a two-second deadline for accepting results. Ignore late results, record `timeout` and never hold up the user response. Accept only cooperative async callbacks for this mode. Emit survey status `disabled`, `sampled_out`, `empty`, `valid`, `partial`, `invalid`, `timeout` or `error`. A crash can leave status missing. Keep this distinct from an empty survey.

### What counts as feedback?

Consider a tool that returns an HTTP success response containing an empty result. Record successful transport and zero candidates. If the agent switches tools, also record the switch. Only record a dead end if explicitly reported. Conversely, an agent may report a patch as useful while regression tests fail. Keep both facts.

Checks come from a trusted application callback. Each has scope `task`, `delivery`, `call` or `resource` and verdict `pass`, `fail` or `unknown`. Require target IDs for the last two. A project declares which checks are required for each task category and pins the rule version to the run. Any active required failure yields `fail`. Every required check must pass for `pass`. Otherwise return `unknown`, including when no task checks are configured. Corrections use a fresh check ID and explicitly supersede the same check on the same target. Reject cycles or conflicting replacements. Save the rule version used for each report.

## 6. Count repeated trajectories correctly

A trajectory is the set of observed calls, their dependencies and their outcomes for one objective. Offer two views.

**Timeline** shows every attempt in sequence order, including errors, retries and parallel branches. Keep the original event IDs for inspection.

**Path summary** groups comparable runs. For v1, compute the depth of each call as zero for a root or one plus the maximum depth of its dependencies. Include retry edges. Within a depth sort operation names lexicographically and preserve duplicates. Serialize the array of layers as compact UTF-8 JSON, then SHA-256 it with a format prefix `layers-v1`. Group by project, task, agent version and signature. Show the readable layers beside the digest.

```json
[["wiki.search"],["wiki.open","wiki.open"],["policy.lookup"]]
```

Two parallel opens completing in opposite orders must group together. A retry adds an attempt. A changed page revision does not fragment a tool path. Count distinct root runs, with child runs shown separately and linked through delegation. Exclude the survey and validators from the path.

This summary deliberately groups some different dependency graphs together. Keep exact edges for audit. If dependency capture is unavailable, use observed start order under a separate `sequence-v1` label. Never mix the two. Reject cycles and dangling edges from path aggregation and display the reason. Calls with no recorded edges are parallel roots only when the host declares complete dependency capture.

## 7. Local storage and failure behavior

Use a single SQLite file per project for the first release. Refuse a different project on reopen. Store a versioned event log and rebuildable projections. The following is the minimum durable log.

```sql
CREATE TABLE events (
    event_id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL CHECK (seq > 0),
    project TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    occurred_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    source TEXT NOT NULL,
    payload TEXT NOT NULL CHECK (json_valid(payload)),
    UNIQUE (run_id, seq)
);
CREATE INDEX events_kind_time ON events(kind, occurred_at);
CREATE TABLE schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);
```

Materialize these tables or equivalent views. Use composite keys scoped by run for all local IDs.

| Projection | Grain and important columns |
|---|---|
| `runs` | One row per run with task, agent, parent, capture flags, status, duration, task verdict, survey status and completeness |
| `calls` | One row per attempt with tool, start sequence, retry link, status and duration |
| `edges` | One row per typed dependency with source and destination call IDs |
| `candidates` | One row per ref with call, resource key, revision, rank and stable identity flag |
| `exposures` | One row per turn and ref with position and delivery |
| `assessments` | One row per report and target with source, role and issue |
| `checks` | One row per check ID with scope, target, verdict and replacement link |
| `resource_runs` | One row per run and stable resource key with binary shown, cited, reported_helpful and assessed flags |
| `paths` | One row per eligible run with signature version, digest and readable path |

Define `shown` as at least one sent exposure. In `resource_runs`, `assessed` requires an acting-agent assessment of a shown occurrence with a role other than uncertain. `reported_helpful` means any such assessment was direct, supporting, navigation or verification. Preserve disagreement with a separate `mixed` flag when another assessment reports a dead end. Use occurrence rows for revision-specific analysis.

### Writer semantics

- Validate and minimize before enqueueing. Use a bounded queue of 4,096 events, a single writer thread and batches of up to 100 or 100 ms. Use WAL on a local disk. Keep the first implementation to one writer process per file. Document how independent workers can write separate files and merge exports using shared project identity and key version.
- Commit events and projections together. A repeated event ID with identical canonical content is a no-op. Ignore backend-generated receipt time in that comparison. A conflicting ID or sequence produces a diagnostic and no overwrite. Import complete runs in sequence order. Report unknown versions and unresolved references with line numbers, never raw payloads.
- Maintain active run state with `contextvars` and reset tokens in a finally block. Explicitly propagate run handles to threads. Assign IDs and sequences under a per-run lock. Preserve cancellation and nesting. Provide explicit `flush(timeout)` and idempotent `close()`. Late checks and survey events may follow the run end.
- At runtime, queue saturation, disk errors or invalid plugin output must leave the application result intact. Increment health counters and mark affected runs incomplete when possible. Detect sequence gaps during rebuild. If the entire DB is unavailable, report loss through a local health callback. A process crash may lose buffered events. Expose this limitation.
- Configuration and migration errors at explicit initialization should be clear to the developer. Provide a disabled recorder for deployments that must continue after initialization failure. Never fall back to an unexpected storage location.

## 8. Data boundaries

Store only allowlisted fields. Exclude raw prompts, model outputs, reasoning, documents, tool arguments, credentials, URLs, channel IDs, employee identifiers, exception messages, stack traces and arbitrary metadata. Use developer-defined task categories and operation aliases, never free-form user queries as labels. Reject unexpected fields before logging diagnostics. Treat every model-generated field as untrusted.

Apply the same rules to debug output, exports, dead letters and crash handling. Create local files with owner-only permissions where supported. Pseudonymous keys still reveal patterns of activity. Keep files and exports under the deploying organization's access controls. Supply a purge command with a dry run, deleting complete root families and derived records together. Document that backups and previous exports have separate lifetimes. Make retention configurable and show the active policy in `doctor`. No automatic deletion by default.

## 9. Reports a developer can use on day one

| CLI command | Expected behavior |
|---|---|
| `inspect RUN_ID` | Show timeline, decisions, evidence links, assessments, checks and missing hooks |
| `summary` | Show runs by task, completed and incomplete counts, survey coverage, verification coverage, p50 and p95 duration |
| `resources` | Show distinct runs returned, shown, cited, assessed and reported useful, with mixed signals |
| `tools` | Show calls, distinct runs, retries, errors, latency and explicit call assessments |
| `paths` | Show path frequency, attempts, checked runs and verified pass rate |
| `choices` | Compare selections with known discretionary opportunities |
| `dashboard -o FILE` | Inspect run evidence in a standalone HTML file |
| `export` / `import` | Round-trip versioned JSONL with idempotent replay and a validation summary |
| `rebuild` / `doctor` | Recompute projections or inspect migrations, gaps, losses and configuration |
| `purge --before DATE --dry-run` | Preview affected root families. Require explicit `--apply` to mutate |

Support `--db` everywhere, `--json` for reports and optional task and time filters. Use UTC half-open intervals by run start. Display denominators beside every rate. Use null for undefined ratios.

```sql
SELECT r.task, x.resource_key,
       COUNT(*) AS shown_runs,
       SUM(x.assessed) AS assessed_runs,
       SUM(x.reported_helpful) AS helpful_runs,
       ROUND(1.0 * SUM(x.reported_helpful) /
             NULLIF(SUM(x.assessed), 0), 3) AS helpful_given_assessed
FROM resource_runs AS x
JOIN runs AS r ON r.run_id = x.run_id
WHERE x.shown = 1 AND r.complete = 1
GROUP BY r.task, x.resource_key
ORDER BY shown_runs DESC, x.resource_key;
```

If 100 runs showed a policy, 12 assessed it and nine found it helpful, print **9/12 helpful among assessed, 12/100 assessed**. The other 88 have no label. For path success, divide passed runs by passed plus failed runs and show unknowns alongside. Neither number estimates a causal effect. Frequent paths may reflect a hard-coded default. Difficult tasks may trigger more searches.

## 10. Acceptance fixture

Implement this exact offline dataset. All four runs have complete capture. Use the same alias and version for both runs of each task. The policy key is stable across the first two runs.

| Run | Tool attempts in dependency order | Feedback | Required task check |
|---|---|---|---|
| A · PTO | search → open → lookup | FAQ navigation with stale issue, policy direct and cited, draft returned only | No check received |
| B · PTO | search → open → lookup | Same policy shown twice, survey times out, no citation | Policy match passes |
| C · Code | search → edit → test → test | First test times out, retry passes, edit reported direct | Regression suite passes |
| D · Code | search → edit → test | Edit reported direct | Regression suite fails |

Expected assertions for one demo batch follow.

- Four completed runs, three verified verdicts, two passes, one failure and one unknown. Verified pass rate is 2/3. Verification coverage is 3/4.
- The PTO path occurs twice with one checked run. Policy exposure is two distinct runs, one assessed, one helpful and one cited. The draft has zero exposures. FAQ navigation counts as helpful and retains its stale flag.
- Three test attempts across two code runs, one retry and two different code signatures. A reported useful edit coexists with a failed regression check in D.
- Reimporting the same export twice adds zero events to the original database. Import into a clean database and reproduce the same reports, excluding receipt timestamps.
- Add a separate concurrency fixture with two opens completing in opposite orders. Both yield the same layered signature.

### Additional test cases

1. Wrap a plain function and coroutine. Assert object identity, preserved exceptions, cancellation, nested calls and no active context after exit.
2. Run 100 concurrent tasks with distinct resources. Reject cross-run refs. Verify no attribution leaks between tasks.
3. Inject a malformed survey, invented IDs, conflicting entries, unknown tool names and a fake task-pass field. None may alter a trusted verdict or user response.
4. Inject canary secrets into prompts, URLs, document text, tool arguments, exception messages and model feedback. Scan the database, WAL, logs and JSONL. Fail if any canary persists.
5. Simulate a full queue, locked database, missing end event, duplicate batch and interrupted migration. Check diagnostics and safe restart.
6. Record a delayed failure followed by an explicit correction. Historical events remain inspectable and the current report updates once.
7. Benchmark 10,000 no-op calls with instrumentation disabled and enabled. Report median and p95 added latency, queue losses, platform and flush time. Aim for under 1 ms added p95 on the local hot path. See the [local benchmark](benchmark.md) for a measured result.

## 11. Implementation milestones

The package lives in `src/agent_feedback/`. Keep contracts in `src/agent_feedback/schemas/v1/`, SQL migrations in `src/agent_feedback/migrations/`, executable demos in `examples/` and golden events plus expected reports in `tests/fixtures/`. Package schemas and migrations in the wheel. Prefer standard-library SQLite, context management, queues and CLI parsing. Pick one schema definition as the source of truth and test exported JSON Schema for consistency.

| Milestone | Deliverable | Exit condition |
|---|---|---|
| 1. Record one run | Package, run and call wrappers, queue, first migration, inspect CLI | A fake bot works offline and its run survives restart |
| 2. Attribute evidence | Candidate refs, presentations, citations, dependencies, decisions | Distinguish filtered results and uncited navigation in A |
| 3. Ask the agent | Inline parser, tool binding, optional callback, trusted checks | All four demo runs have expected outcomes |
| 4. Count reuse | Resource and path views, CLI reports, JSONL interchange | Golden counts, retry and concurrency tests pass |
| 5. Prepare for adoption | Sync and async examples, callback adapter, span fixture, purge, doctor, benchmark and CI | Clean wheel installation passes the demo and privacy tests |

## 12. What this sets up for future learning

The eventual training unit is a **decision within a run**. Preserve the task category, available options, their order, selected action, visible resources, later assessments and independently verified outcome. Keep the time of each field so future features can be restricted to information available before the decision. Store the selection probability only if the host actually knows it. Survey sampling probability is a separate quantity.

A future offline experiment could ask whether similar PTO tasks can reach the correct regional policy in fewer sequential calls while maintaining verified accuracy. Split by time and group related runs together. Compare with the existing routing policy. Assess unknowns and selection bias before using the data for training. Resource IDs and task categories alone cannot support arbitrary semantic query matching. That would require a separately approved representation of the request or a local feature computation step.

The first release succeeds when a team can explain which paths agents repeat, what evidence agents say helped, and how often an independent check agrees with the final outcome. That is enough to identify a broken integration or a consistently useful source before building any learned system.
