# Agent Feedback SDK

**What replaces the click when an AI agent makes the choice?**

Impressions, clicks, and conversions power digital advertising, search rankings, and recommendations. An agent can compare ten products, check inventory through three APIs, and place an order without a single click. You can count the sale. Can you see how the agent got there?

Agent Feedback is a local Python SDK that records what agents were shown, what they used, and what they reported as helpful. Link those signals to independent checks, inspect runs in your browser, or export decision data for analytics and predictive modeling.

**Python 3.11+** · **Zero runtime dependencies** · **SQLite** · **Apache-2.0** · **0.1.0 preview**

[Quickstart](#try-it-offline) · [Examples](#choose-an-integration) · [SDK guide](docs/guide.md) · [Event schema](src/agent_feedback/schemas/v1/event.schema.json) · [Contribute](CONTRIBUTING.md)

## A useful result can go uncited

A benefits bot follows an outdated FAQ to the current policy. Its answer cites only the policy. If your ranker treats every uncited page as a negative example, it could bury the route that led the agent there.

![A demo run showing the FAQ reused for navigation, the policy cited directly and a draft filtered out. Task correctness is unknown.](docs/resource-trail.svg)

The application confirmed delivery. Nobody checked the answer yet. The SDK preserves that distinction in the report, the database, and the export.

## Try it offline

From a checkout, use Python 3.11 or newer with SQLite 3.38+ and JSON support. The demo uses scripted tools. You need no model, credentials, database server, or API calls.

```bash
PYTHONPATH=src python3 -m agent_feedback demo --db demo.sqlite3
PYTHONPATH=src python3 -m agent_feedback dashboard --db demo.sqlite3 -o report.html
```

Open **`report.html`** in your browser and expand a run. The report is a standalone file with no scripts or remote assets. Each demo appends four runs. Choose a new output filename to keep earlier reports.

For the CLI and Python API, install from the repository root.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
agent-feedback paths --db demo.sqlite3
```

```text
Task  Agent      Format     Runs  Passed  Unknown  Path
pto   people     layers-v1  2     1/1     1        search → open → lookup
code  developer  layers-v1  1     1/1     0        search → edit → test → test
code  developer  layers-v1  1     0/1     0        search → edit → test
```

All four runs completed. Three had verified outcomes. Two of those three passed. In the failed run the agent still rated its edit useful. You can inspect that disagreement using the run ID printed by `demo`.

## Instrument a tool

```python
from agent_feedback import Recorder

with Recorder.open("feedback.sqlite3", project="shop") as rec:

    @rec.wrap("inventory.lookup")
    def inventory(sku):
        return {"available": sku == "blue-mug"}

    with rec.run(agent="shopper", task="stock.check") as run:
        result = inventory("blue-mug")
        print(run.id)
```

Run `agent-feedback tools --db feedback.sqlite3`. The wrapper captures the attempt, duration and status. Tool arguments and return values stay with your app. For exposure, use the final model dispatch hook. For a verified result, attach a check from your application.

## Choose an integration

| Question | Example | Report |
| --- | --- | --- |
| Which candidates reached the model? | [Search, presentation, citations and checks](examples/search.py) | `resources` |
| How often did agents pick an API when given a choice? | [Required vs discretionary tool use](examples/choices.py) | `choices` |
| Can feedback arrive after a response? | [Async message handler](examples/async_bot.py) | `inspect` |
| Did a helpful edit pass the tests? | [Coding agent and validator](examples/coding_agent.py) | `summary` |
| Can I reuse existing traces? | [Allowlisted span adapter](examples/import_spans.py) | `paths` |

Each script runs locally and prints its inspection command. For example, `python examples/choices.py` records three API calls. One is mandatory. Only the two discretionary choices with known alternatives count toward preference.

## From usage to learning

- **Measure coverage.** If nine of twelve assessed results helped across a hundred exposures, report both 9/12 helpful and 12/100 assessed. The other 88 have no label.
- **Keep the decision intact.** Preserve the ordered candidates, selected items, actor, policy version and any known selection probability. Keep survey sampling separate.
- **Verify independently.** A task check can arrive later or be corrected. A passing task alone cannot assign credit to individual results.

The SDK collects and analyzes feedback. You control ranking, inference and learning. See the [design and learning considerations](docs/design.md#12-what-this-sets-up-for-future-learning).

## Data and operating limits

One local writer per database. The bounded queue can drop events under load. Check `agent-feedback doctor --db demo.sqlite3` and the recorder's health counters. Use developer-defined aliases and keep the database, sidecar key, reports and JSONL files private. The SDK does not request private reasoning or log raw conversations.

[Data boundaries](SECURITY.md) · [CLI, replay and retention](docs/guide.md) · [Benchmark](docs/benchmark.md) · [Test fixtures](tests/fixtures)

## License

Copyright 2026 Agent Feedback SDK contributors. Licensed under the [Apache License, Version 2.0](LICENSE).
