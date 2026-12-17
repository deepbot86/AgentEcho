-- All JSON columns contain validated, minimized events or deterministic projections.
CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
CREATE TABLE settings(name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE events(
  event_id TEXT PRIMARY KEY NOT NULL,
  run_id TEXT NOT NULL,
  seq INTEGER NOT NULL CHECK(seq > 0),
  project TEXT NOT NULL,
  schema_version INTEGER NOT NULL,
  occurred_at TEXT NOT NULL,
  received_at TEXT NOT NULL,
  kind TEXT NOT NULL,
  source TEXT NOT NULL,
  payload TEXT NOT NULL CHECK(json_valid(payload)),
  UNIQUE(run_id, seq)
);
CREATE INDEX events_kind_time ON events(kind,occurred_at);
CREATE TABLE losses(run_id TEXT PRIMARY KEY, dropped INTEGER NOT NULL);
CREATE TABLE snapshots(run_id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE VIEW runs AS SELECT run_id,data->>'task' AS task,data->>'agent' AS agent,
  data->>'started_at' AS started_at,data->>'status' AS status,data->>'duration_ms' AS duration_ms,
  data->>'parent_run_id' AS parent_run_id,data->>'hooks' AS hooks,data->>'survey' AS survey_status,
  data->>'verdict' AS task_verdict,data->>'complete' AS complete FROM snapshots;
CREATE VIEW calls AS SELECT run_id,j.value->>'call_id' AS call_id,j.value->>'tool' AS tool,
  j.value->>'seq' AS start_seq,j.value->>'retry_of' AS retry_of,j.value->>'status' AS status,
  j.value->>'duration_ms' AS duration_ms FROM snapshots,json_each(data,'$.calls') j;
CREATE VIEW edges AS SELECT run_id,p.value AS parent,j.value->>'call_id' AS child,'depends_on' AS kind
  FROM snapshots,json_each(data,'$.calls') j,json_each(j.value,'$.depends_on') p
  UNION ALL SELECT run_id,retry_of,call_id,'retry' FROM calls WHERE retry_of IS NOT NULL;
CREATE VIEW candidates AS SELECT run_id,j.value->>'call_id' AS call_id,j.value->>'ref' AS ref,
  j.value->>'resource_key' AS resource_key,j.value->>'revision' AS revision,j.value->>'rank' AS rank,
  j.value->>'stable' AS stable FROM snapshots,json_each(data,'$.candidates') j;
CREATE VIEW exposures AS SELECT run_id,t.value->>'turn_id' AS turn_id,r.value AS ref,r.key+1 AS position,
  t.value->>'delivery' AS delivery FROM snapshots,json_each(data,'$.turns') t,json_each(t.value,'$.refs') r;
CREATE VIEW assessments AS SELECT run_id,j.value->>'report_id' AS report_id,j.value->>'target' AS target,
  j.value->>'id' AS target_id,j.value->>'source' AS source,j.value->>'role' AS role,
  j.value->>'issue' AS issue FROM snapshots,json_each(data,'$.assessments') j;
CREATE VIEW checks AS SELECT run_id,j.value->>'check_id' AS check_id,j.value->>'name' AS name,
  j.value->>'scope' AS scope,j.value->>'target_id' AS target_id,j.value->>'verdict' AS verdict,
  j.value->>'supersedes' AS supersedes FROM snapshots,json_each(data,'$.checks') j;
CREATE VIEW resource_runs AS SELECT run_id,j.value->>'resource_key' AS resource_key,
  j.value->>'key_version' AS key_version,j.value->>'shown' AS shown,j.value->>'cited' AS cited,
  j.value->>'shown_unknown' AS shown_unknown,j.value->>'cited_unknown' AS cited_unknown,
  j.value->>'assessed' AS assessed,j.value->>'helpful' AS reported_helpful,j.value->>'mixed' AS mixed
  FROM snapshots,json_each(data,'$.resources') j;
CREATE VIEW paths AS SELECT run_id,data->>'$.path.version' AS version,data->>'$.path.digest' AS digest,
  data->>'$.path.layers' AS layers FROM snapshots WHERE data->>'path' IS NOT NULL;
