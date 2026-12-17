import json
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

import pytest

from agent_feedback.cli import main
from agent_feedback.storage import Store

ROOT = Path(__file__).resolve().parents[1]


class Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)


def test_console_and_storage(tmp_path, capsys):
    db = tmp_path / "demo.sqlite3"

    def command(*args, code=0, path=db):
        assert main([*map(str, args), "--db", str(path), "--json"]) == code
        result = capsys.readouterr()
        if code:
            assert not result.out
            return result.err
        return json.loads(result.out)

    assert "missing_file" in command("summary", code=2) and not db.exists()
    ids = command("demo")
    assert command("inspect", ids["A"])["verdict"] == "unknown"
    assert command("summary", "--task", "pto")["runs"] == 2
    assert not command("summary", "--until", "2001-01-01")["pass_rate"]["rate"]
    assert command("summary", "--since", "2001-01-01")["runs"] == 4
    assert command("doctor")["integrity"] == "ok"
    assert command("rebuild")["rebuilt"] == 4
    assert len(command("resources")) == 3
    output = tmp_path / "runs.jsonl"
    count = command("export", "-o", output)["events"]
    assert "output_exists" in command("export", "-o", output, code=2)
    new = tmp_path / "dst.sqlite3"
    assert command("import", output, "--project", "demo", path=new)["added"] == 0
    assert command("import", output, "--project", "demo", "--trusted", path=new)["added"] == count
    assert command("summary", path=new) == command("summary")
    assert not command("purge", "--before", "2099-01-01", "--dry-run")["applied"]
    assert command("purge", "--before", "2099-01-01", "--task", "pto", "--apply")["runs"] == 2
    assert command("summary")["runs"] == 2


def test_fixture_and_dashboard(tmp_path, capsys):
    db = tmp_path / "demo.db"
    html = tmp_path / "report.html"
    with Store(db, "demo") as store:
        store.ingest(ROOT / "tests/fixtures/demo.jsonl", trusted=True)
        rid = store.runs()[0]["run_id"]
    for args in (["inspect", rid], ["summary"], ["paths"], ["resources"], ["tools"], ["choices"]):
        assert main([*args, "--db", str(db)]) == 0
        assert capsys.readouterr().out
    assert main(["dashboard", "--db", str(db), "--output", str(html)]) == 0
    body = html.read_text()
    tags = Tags()
    tags.feed(body)
    assert not {"script", "link", "iframe", "img"}.intersection(tags.tags)
    assert tags.tags.count("details") == 4
    svg = (ROOT / "docs/resource-trail.svg").read_text().strip()
    ElementTree.fromstring(svg)
    assert svg in body and "Navigation" in body and "Unassessed" in body
    assert main(["dashboard", "--db", str(db), "--output", str(html)]) == 2


@pytest.mark.parametrize("example", sorted((ROOT / "examples").glob("*.py")))
def test_examples(example, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src"))
    subprocess.run([sys.executable, str(example)], cwd=tmp_path, timeout=10, check=True)
    (path,) = tmp_path.glob("*.sqlite3")
    with Store(path) as db:
        assert db.runs() and not db.doctor()["issues"]
