# Security and privacy

The SDK runs inside the host process. It does not send telemetry over the network. The host owns tool permissions, authorization, prompts and any optional survey callback. Only record candidates a user is allowed to see.

## What leaves the application

- The recorder persists aliases, timings, statuses, decisions, opaque references, bounded assessments and check results. The wrapper does not serialize arguments, return values, documents, exception messages or stack traces.
- Choose fixed aliases for projects, agents, tasks, operations, sources, validation names and versions. These fields are stored literally. A syntactically valid alias can still contain sensitive information. Never derive it from an employee ID, an exception, or a query.
- Use durable upstream IDs for resources. IDs, revisions and optional chunk IDs are keyed before persistence. The project key stays in a separate `.key` file unless you supply your own. Pseudonymous identifiers and timing patterns can still reveal activity.
- Supply only the assessment envelope to the feedback parser. Bind run identity, source, report ID and validator authority in trusted application code. Reject fabricated choices against the host's observed options.

## Storage and sharing

Use a private directory and local disk. New databases, key files and reports request owner-only file permissions. Existing directory permissions, encryption, access controls, backups and retention remain your responsibility. Use separate projects, databases and keys across tenants. Never open an untrusted SQLite file. Share only synthetic data in public.

Treat JSONL as sensitive input. Validation checks shape and references, not the identity of the issuer. The default import rolls back event changes. Only use `--trusted` for data you trust to assert application checks and corrections. Review file size before importing. The importer holds a batch in memory.

HTML reports contain run evidence and should receive the same access controls as exports. Purging local records does not erase earlier copies, filesystem snapshots, SQLite free pages or backups. Keep a separate deletion policy for each.

## Reporting a vulnerability

Use GitHub's private vulnerability reporting option if enabled. Otherwise open an issue requesting a private contact channel without disclosing the details. Do not include real credentials or private traces. Include the SDK version and a synthetic reproduction in private.
