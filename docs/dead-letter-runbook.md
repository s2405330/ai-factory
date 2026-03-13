# Dead-letter Runbook

Current production-v1 meaning:

- dead-letter == tasks currently in `failed_permanent`
- operator-facing read-only entrypoint:
  - `GET /ops/dead-letter?limit=20`

This runbook explains how to inspect and handle those tasks.

## 1. Inspect the dead-letter queue

```bash
curl 'http://127.0.0.1:18000/ops/dead-letter?limit=20'
```

Expected shape:

```json
{
  "tasks": [
    {
      "task_id": 5,
      "case_id": "...",
      "status": "failed_permanent",
      "attempts": 3,
      "max_attempts": 3,
      "last_error": "...",
      "updated_at": "2026-03-09T00:00:00+00:00"
    }
  ]
}
```

## 2. Investigate one dead-letter task

Use the task investigation endpoint first:

```bash
curl 'http://127.0.0.1:18000/ops/tasks/<task_id>?event_limit=10&artifact_limit=10'
```

Then inspect:

1. `overview.status`
2. recent `events`
3. `artifacts`
4. result file on disk if present
5. controller logs if dispatch behavior is unclear

## 3. Interpret the cause

Typical dead-letter reasons in production-v1:

### Prompt / contract conflict

Signal:

- `failed_permanent`
- repeated `dispatch_failed`
- last error shows contract or instruction conflict

Example: task 5

### Retry budget exhausted

Signal:

- `attempts == max_attempts`
- task remained retryable until budget was used up

### Runtime path issue

Signal:

- dispatch/runtime error repeats across retries
- no valid result file ever appears

## 4. Current operator actions

Current production-v1 supports these operator actions conceptually:

### A. Ignore / keep as dead-letter

Use when:

- task is intentionally invalid
- task goal no longer matters
- permanent failure is acceptable historical record

### B. Investigate and submit a fresh replacement task

Preferred when:

- root cause is in task wording or scope
- the original task should remain as historical evidence
- you want a clean new execution attempt

### C. Manual replay/reset (future formalization)

Not yet packaged as a first-class operator endpoint.

If replay/reset is needed, define it explicitly before operationalizing it.
Current recommendation:

- do not mutate dead-letter tasks casually
- prefer creating a fresh replacement task unless there is a strong reason to preserve task identity

## 5. Recommended production-v1 policy

For now:

1. treat dead-letter as a review bucket, not an auto-replay queue
2. inspect task details with `/ops/tasks/{task_id}`
3. if the task is still needed, create a new corrected task instead of resetting the old one
4. keep the old dead-letter task as evidence of what failed and why

## 6. What is still missing

These are still future improvements:

- first-class replay endpoint
- first-class reset endpoint
- escalation workflow/state
- richer dead-letter categories beyond `failed_permanent`
