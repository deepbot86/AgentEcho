"""Measure caller latency and durable coverage together, on a local disk."""

import argparse
import json
import platform
import sqlite3
import statistics
import tempfile
from pathlib import Path
from time import perf_counter_ns

from agent_feedback import Recorder
from agent_feedback.storage import Store


def noop():
    return None


def sample(recorder, n):
    wrapped = recorder.wrap("noop", noop)
    samples = []
    with recorder.run(agent="benchmark", task="noop"):
        for _ in range(n):
            start = perf_counter_ns()
            wrapped()
            samples.append((perf_counter_ns() - start) / 1000)
    start = perf_counter_ns()
    ok = recorder.flush(60)
    flush_ms = (perf_counter_ns() - start) / 1e6
    return dict(
        median_us=round(statistics.median(samples), 3),
        p95_us=round(statistics.quantiles(samples, n=100)[94], 3),
        flushed=ok,
        flush_ms=round(flush_ms, 2),
        losses=recorder.counters,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--calls", type=int, default=10000)
    parser.add_argument("--queue-size", type=int, default=4096)
    args = parser.parse_args()
    baseline = sample(Recorder.disabled(), args.calls)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "bench.db"
        with Recorder.open(path, project="bench", queue_size=args.queue_size) as rec:
            enabled = sample(rec, args.calls)
        with Store(path) as db:
            stored = db.db.execute(
                "SELECT count(*) FROM events WHERE kind='call.ended'"
            ).fetchone()[0]
            complete = db.runs()[0]["complete"]
    print(
        json.dumps(
            dict(
                platform=platform.system() + " " + platform.machine(),
                python=platform.python_version(),
                sqlite=sqlite3.sqlite_version,
                calls=args.calls,
                queue_size=args.queue_size,
                disabled=baseline,
                enabled=enabled,
                stored_ends=stored,
                complete=complete,
                added_p95_us=round(enabled["p95_us"] - baseline["p95_us"], 3),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
