"""Build the README graphic from the same four-run fixture used for replay tests."""

from pathlib import Path
from tempfile import TemporaryDirectory

from agent_feedback.dashboard import trail
from agent_feedback.storage import Store

root = Path(__file__).resolve().parents[1]
with TemporaryDirectory() as directory, Store(Path(directory) / "demo.db", "demo") as db:
    db.ingest(root / "tests/fixtures/demo.jsonl", trusted=True)
    (root / "docs/resource-trail.svg").write_text(trail(db.runs()[0]) + "\n")
