# Task Observability

This document is the minimum operator-facing observability entrypoint for the controller.

## What to check first

For any task investigation, check in this order:

1. `GET /ops/summary` — top-level counts for completed, failed, repaired, and retryable tasks
2. `GET /ops/tasks/<task_id>` — concise operator snapshot from existing DB state
3. `GET /ops/retry-queue` — retry backlog ordered by `next_retry_at`
4. `tasks` row — current status, attempts, last error, timestamps
5. `task_events` — timeline of dispatch/retry/repair/completion
6. `task_artifacts` — persisted changed files and artifacts
7. controller logs — dispatch/reconcile execution details
8. `task-results/<task_id>.json` — result contract payload on disk

Operator summary example:

```bash
curl 'http://127.0.0.1:18000/ops/summary'
```

The endpoint is intentionally concise:

- `completed_task_count` counts successful `done` rows in `tasks`
- `failure_count` comes from `task_recent_failures`
- `repair_count` comes from `task_recent_repairs`
- `retryable_task_count` counts scheduled retry rows in `tasks`
- `dead_letter_count` counts current `failed_permanent` rows in `tasks`
- `dispatching_task_count` counts tasks currently in `dispatching`
- `oldest_dispatching_updated_at` highlights the oldest currently dispatching task update time

Use the dispatching fields as a triage hint, not as proof of failure:

- compare `oldest_dispatching_updated_at` to current time and `dispatch_lease_seconds`
- if the oldest dispatch age is still inside the lease window, the task may simply still be running
- if the oldest dispatch age exceeds the lease window, inspect `GET /ops/tasks/<task_id>` and controller logs for stale-dispatch recovery evidence

Developer contract for `GET /ops/summary`:

- `completed_task_count`, `retryable_task_count`, `dead_letter_count`, `dispatching_task_count`, and `oldest_dispatching_updated_at` come directly from `tasks`
- `failure_count` comes from the `task_recent_failures` view
- `repair_count` comes from the `task_recent_repairs` view
- `dispatch_lease_seconds` is injected by the FastAPI layer from `DISPATCH_LEASE_SECONDS`, not from the SQL query itself

Source-level summary query shape:

```sql
select
  (select count(*) from tasks where status = 'done') as completed_task_count,
  (select count(*) from task_recent_failures) as failure_count,
  (select count(*) from task_recent_repairs) as repair_count,
  (
    select count(*)
    from tasks
    where status = 'failed_retryable'
      and next_retry_at is not null
  ) as retryable_task_count,
  (
    select count(*)
    from tasks
    where status = 'failed_permanent'
  ) as dead_letter_count,
  (
    select count(*)
    from tasks
    where status = 'dispatching'
  ) as dispatching_task_count,
  (
    select min(updated_at)
    from tasks
    where status = 'dispatching'
  ) as oldest_dispatching_updated_at;
```

API example:

```bash
curl 'http://127.0.0.1:18000/ops/tasks/42?event_limit=10&artifact_limit=10'
```

The endpoint is intentionally concise:

- overview from `task_observability_overview`
- recent events from `task_events`, newest first, payload truncated to 200 chars
- recent artifacts from `task_artifacts`, newest first, content and metadata truncated to 200 chars

Retry queue example:

```bash
curl 'http://127.0.0.1:18000/ops/retry-queue?limit=20'
```

The endpoint is intentionally concise:

- tasks come directly from `tasks`
- only `failed_retryable` rows with a scheduled `next_retry_at` are returned
- rows are ordered by `next_retry_at`, then `task_id`
- `last_error` is truncated to 200 chars

## Observability views

Applied in:

- `sql/004_observability_views.sql`

Available views:

- `task_observability_overview`
- `task_recent_failures`
- `task_recent_repairs`

### 1) Overview for one task

```sql
select *
from task_observability_overview
where task_id = :task_id;
```

### 2) Recent failures

```sql
select *
from task_recent_failures
limit 50;
```

### 3) Recent repairs

```sql
select *
from task_recent_repairs
limit 50;
```

## Common raw queries

### 1) Current state for one task

```sql
select
  id,
  case_id,
  status,
  attempts,
  max_attempts,
  next_retry_at,
  lease_owner,
  lease_expires_at,
  left(coalesce(last_error, ''), 200) as last_error,
  created_at,
  updated_at
from tasks
where id = :task_id;
```

### 2) Task event timeline

```sql
select
  id,
  event_type,
  payload,
  created_at
from task_events
where task_id = :task_id
order by id;
```

### 3) Task artifacts

```sql
select
  kind,
  path,
  created_at
from task_artifacts
where task_id = :task_id
order by id;
```

### 4) Recent failed / retryable / permanent tasks

```sql
select
  id,
  status,
  attempts,
  max_attempts,
  next_retry_at,
  left(coalesce(last_error, ''), 200) as last_error,
  updated_at
from tasks
where status in ('failed', 'failed_retryable', 'failed_permanent')
order by updated_at desc
limit 50;
```

### 5) Current dispatching tasks, oldest first

```sql
select
  id,
  case_id,
  attempts,
  lease_owner,
  lease_expires_at,
  updated_at
from tasks
where status = 'dispatching'
order by updated_at asc, id asc
limit 20;
```

Use this query when `dispatching_task_count > 0` and the summary suggests the oldest dispatch may already be beyond the lease window. The first row is the most likely stale-dispatch candidate.

### 6) Recently repaired tasks

```sql
select
  e.task_id,
  e.created_at,
  e.payload
from task_events e
where e.event_type = 'task_repaired_from_result_file'
order by e.created_at desc
limit 50;
```

### 7) Recently completed tasks

```sql
select
  id,
  status,
  attempts,
  updated_at
from tasks
where status = 'done'
order by updated_at desc
limit 50;
```

## Result file on disk

The controller's source of truth for successful completion is:

```text
/root/.openclaw/workspace/ai-factory/task-results/<task_id>.json
```

Quick inspection:

```bash
cat /root/.openclaw/workspace/ai-factory/task-results/<task_id>.json
```

## Controller logs

```bash
cd /root/.openclaw/workspace/ai-factory
docker compose logs controller --tail=200
```

Useful patterns to look for:

- `dispatch: picked task id=`
- `dispatch: adapter=responses`
- `openclaw: responses POST start`
- `openclaw: wait_for_response_completion start`
- `openclaw: wait_for_acp_session start`
- `dispatch: task <id> completed with result contract`
- `dispatch: task <id> failed`
- `reconcile: task <id> repaired from result file`

## Interpretation guide

- `done` + result file exists → normal success path
- `failed_retryable` → automatic retry path still open
- `failed_permanent` → automatic retry exhausted; operator review required
- `task_repaired_from_result_file` event present → repair path was exercised
- `dispatch_timeout_recovered` followed by `task_repaired_from_result_file` on a controller-code task usually means the task rebuilt/restarted the controller while its own dispatch turn was still in flight
- `dispatch_started` now carries lease metadata (`lease_owner`, `lease_expires_at`, `dispatch_lease_seconds`) so the event itself shows the expected dispatch window
- `dispatch_adapter_progress` with `phase = responses_post_started` and no later `responses_post_completed` yet → the adapter is still inside the initial `/v1/responses` POST boundary
- `dispatch_adapter_progress` with `phase = responses_wait_started` and no later completion/timeout yet → the POST returned and the controller is now waiting on a long `/v1/responses/{id}` turn; treat this as potentially normal until the lease window is meaningfully exceeded
- `dispatch_adapter_progress` with `phase = acp_wait_started` → `/v1/responses` completed and the adapter is now waiting for ACP session state/transcript closure
- no events beyond `dispatch_started`/early adapter progress + lease expiry passed → investigate as a true stall candidate rather than a merely long response turn

## Current limitations

- Automatic reconcile-loop closure is still a TODO for full end-to-end validation.
- Current production-v1 dead-letter is the `failed_permanent` bucket. Use `GET /ops/dead-letter` as the current operator-facing entrypoint.
