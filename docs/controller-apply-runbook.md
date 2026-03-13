# Controller Apply Runbook

Use this runbook when a task has changed controller code but intentionally did **not** rebuild/restart the controller inside the same task.

Why this exists:

- controller self-modification tasks can interrupt their own in-flight dispatcher turn if they rebuild/restart the controller during execution
- production-v1 therefore defaults to: code change first, live apply second

## When to use this runbook

Use after a completed task that changed files under:

- `services/controller/app/`
- `services/controller/Dockerfile`
- `sql/`
- operator/debug docs that depend on newly added endpoints

Typical signal:

- task result file shows code changes are complete
- endpoint/code is not live yet until controller is rebuilt

## Apply steps

From `~/.openclaw/workspace/ai-factory`:

```bash
docker compose up -d --build controller
```

## Basic verification

### Health

```bash
curl http://127.0.0.1:18000/health
```

Expected:

```json
{"ok": true}
```

### Logs

```bash
docker compose logs controller --tail=80
```

Expected startup pattern:

- `Started server process`
- `Application startup complete`
- `Uvicorn running on http://0.0.0.0:18000`

## Endpoint-specific verification examples

### Observability snapshot

```bash
curl 'http://127.0.0.1:18000/ops/observability?limit=5'
```

### Single-task investigation

```bash
curl 'http://127.0.0.1:18000/ops/tasks/12?event_limit=5&artifact_limit=5'
```

### Retry queue

```bash
curl 'http://127.0.0.1:18000/ops/retry-queue?limit=10'
```

### Operator summary

```bash
curl 'http://127.0.0.1:18000/ops/summary'
```

## If apply goes wrong

### Symptom: health endpoint fails

Check:

```bash
docker compose ps
docker compose logs controller --tail=200
```

### Symptom: task got stuck in `dispatching`

Check:

- `task_events`
- `task-results/<task_id>.json`
- whether the task rebuilt/restarted the controller during execution

If a result file exists and the task later shows:

- `dispatch_timeout_recovered`
- `task_repaired_from_result_file`

then the task likely completed work but lost its main in-flight dispatch turn during controller restart.

## Production-v1 policy

Default policy for controller self-modification tasks:

1. change code
2. write result file
3. complete task
4. run controller apply as a separate operator step

Only rebuild/restart the controller *inside the same task* when that live apply behavior is explicitly required.
