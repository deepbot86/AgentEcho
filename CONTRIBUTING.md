# Contributing to Agent Feedback SDK

Start with a workflow you understand. Where would a usage count or a citation give the wrong impression? A small counterexample with expected counts makes an excellent issue.

## Local development

Use Python 3.11+ and SQLite 3.38+ with JSON support. From a checkout, run the following commands.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m pytest -q
ruff check .
ruff format --check src examples scripts tests
python scripts/schemas.py --check
```

The runtime uses only the Python standard library. Tests run on synthetic data and require no accounts or models. [CI](.github/workflows/ci.yml) also installs the wheel in an isolated environment. See the [benchmark](docs/benchmark.md) for the local performance test.

## Change a contract or report

1. Start with a failing test. For a metric include an unknown or partial observation and show the denominator.
2. Edit [contract.py](src/agent_feedback/contract.py) and regenerate schemas with `python scripts/schemas.py`. Treat v1 exports as a compatibility boundary. Use a new version and a migration plan for breaking wire changes.
3. Keep untrusted inputs out of the log, diagnostics and exports. Update [the guide](docs/guide.md) and any affected examples.
4. The [four recorded runs](tests/fixtures/demo.jsonl) are synthetic and contain no key file. Run `python scripts/preview.py` to regenerate the README figure from them.

Open a pull request with a brief description of the behavior, an example and the commands you ran. Keep live traces, personal data, credentials, database files and private source names out of issues and patches.

## License

Unless you explicitly state otherwise, contributions you submit for inclusion in this project are licensed under the [Apache License, Version 2.0](LICENSE), as described in Section 5.
