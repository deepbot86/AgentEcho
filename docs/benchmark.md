# Recorder benchmark

Run `python scripts/benchmark.py` from an installed checkout. The script measures 10,000 consecutive calls to the same no-op in a single run, first with recording disabled and then enabled. It uses a temporary local database and the default 4,096-event queue. The caller latency excludes final flushing. The script measures flush separately and counts persisted call ends.

A local measurement on Linux x86-64 with CPython 3.12.3 and SQLite 3.45.1 gave these results.

| Mode | Median per call | p95 per call | Final flush |
| --- | ---: | ---: | ---: |
| Disabled | 0.079 µs | 0.105 µs | 0 ms |
| Enabled | 86.956 µs | 302.107 µs | 365.39 ms |

**10,000 of 10,000 call ends persisted.** The run was complete and no losses were reported. The difference between the two p95 measurements was 0.302 ms. This is a single local observation, not a throughput guarantee.

To model more pressure, try `python scripts/benchmark.py --queue-size 128`. Always inspect `losses`, `stored_ends` and `complete` alongside latency. A recorder that drops work can look faster. Candidate hashing, host callbacks, many short runs, slow filesystems and different database sizes change these costs. Measure a representative workload before deploying.
