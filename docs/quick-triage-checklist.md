# Quick Triage Checklist

Use this checklist for fast production-v1 controller triage.

## 1. Is the controller up?

```bash
curl http://127.0.0.1:18000/health
```

Expected:

```json
{"ok": true}
```

If this fails:

```bash
cd ~/.openclaw/workspace/ai-factory
docker compose ps
docker compose logs controller --tail=200
```

## 2. Is the task actually stuck, or just still running?

Inspect the task:

```bash
curl 'http://127.0.0.1:18000/ops/tasks/<task_id>?event_limit=10&artifact_limit=10'
```

Interpretation:

- `dispatch_started` only → task has been picked and is inside dispatch; check the event payload for `lease_expires_at` and `dispatch_lease_seconds`
- `dispatch_adapter_progress` with `phase = responses_post_started` but no later `responses_post_completed` yet → the adapter is still inside the initial `/v1/responses` POST
- `dispatch_adapter_progress` with `phase = responses_wait_started` but no later completion/timeout yet → the POST already returned and the controller is waiting on a long `/v1/responses/{id}` turn
- `dispatch_adapter_progress` with `phase = acp_wait_started` → the response turn finished and the controller is now waiting on ACP session closure/transcript extraction
- `task_dispatched` + `task_completed` → normal success path
- `dispatch_timeout_recovered` + `task_repaired_from_result_file` → task was recovered after stale dispatching

Important note:

- `/v1/responses` POST can legitimately take several minutes
- minute-level `dispatching` time alone is not enough to declare a fault
- the new adapter progress events are the quickest way to separate a long response turn from a true stall candidate

## 3. Is there already a result file?

```bash
ls -l /root/.openclaw/workspace/ai-factory/task-results/<task_id>.json
```

If present:

```bash
cat /root/.openclaw/workspace/ai-factory/task-results/<task_id>.json
```

Interpretation:

- result file present + task still not `done` → check whether recovery/repair is pending or whether the task lost its main dispatch turn

## 4. Is the task in retry queue or dead-letter?

Retry queue:

```bash
curl 'http://127.0.0.1:18000/ops/retry-queue?limit=20'
```

Dead-letter:

```bash
curl 'http://127.0.0.1:18000/ops/dead-letter?limit=20'
```

## 5. Is this a controller self-modification task?

If the task changes controller runtime code:

- check whether it rebuilt/restarted the controller inside the same task
- in production-v1, this can interrupt the in-flight dispatcher turn
- preferred policy: code change first, apply/rebuild second

See:

- `docs/controller-apply-runbook.md`

## 6. What to do next

### Case A: normal long-running dispatch

Signals:

- `dispatch_started` exists
- recent `dispatch_adapter_progress` exists (`responses_post_*`, `responses_wait_*`, or `acp_wait_*`)
- no recovery event yet
- lease has not expired
- no obvious error

Action:

- continue observing

### Case B: stale dispatch recovered

Signals:

- `dispatch_timeout_recovered`
- possibly followed by `task_repaired_from_result_file`

Action:

- verify the result file
- verify the final task state
- check whether the task rebuilt/restarted controller during execution

### Case C: dead-letter / failed_permanent

Signals:

- task appears in `/ops/dead-letter`
- attempts reached max_attempts

Action:

- inspect `/ops/tasks/<task_id>`
- consult `docs/dead-letter-runbook.md`
- usually prefer creating a fresh corrected task rather than mutating the old one
