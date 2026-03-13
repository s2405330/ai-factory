# Current Runtime Path (Production v1)

## Current authoritative execution path

`ai-factory/controller` currently uses:

```text
RuntimeAdapter -> ResponsesAdapter -> /v1/responses
```

This is the **current production-v1 path**.

---

## Why this is the current path

Because current OpenClaw in this environment reliably exposes:

- `/v1/responses`

And does **not** currently expose a stable public HTTP surface for:

- `/v1/sessions/spawn`
- `/v1/sessions/send`
- `/v1/message`

So controller must not depend on those endpoints today.

---

## Current completion boundary

A task is considered complete when:

1. `/v1/responses` completes successfully
2. the expected result file exists in the shared workspace
3. the result file passes `ResponsesAdapter v1` contract validation
4. controller writes final state to Postgres

---

## Shared workspace requirement

Controller must mount the same host workspace as OpenClaw runtime:

```text
/root/.openclaw/workspace
```

Without this bind mount, controller cannot observe result files written by OpenClaw and will misclassify successful tasks as failed.

## Current operator summary contract

The production-v1 controller now exposes the dispatch lease and two extra task-health signals directly through `GET /ops/summary`:

- `dead_letter_count`
- `dispatching_task_count`
- `oldest_dispatching_updated_at`
- `dispatch_lease_seconds`

This is deliberate. Operators should be able to reason about stale dispatching and current dead-letter pressure from the read-only summary surface without reading environment config or raw SQL first.

Developer implications:

- `dead_letter_count` must stay aligned with the controller's current dead-letter meaning: tasks in `failed_permanent`
- `oldest_dispatching_updated_at` must remain comparable to `dispatch_lease_seconds`, because reconcile uses the same lease boundary to detect stale dispatching
- adding new task states or changing lease semantics should be reflected in both `fetch_operator_summary()` and the operator docs in the same change

---

## Known architecture boundary: self-restarting controller tasks

When a task edits controller runtime code and then validates the change by rebuilding/restarting the controller container, the currently running dispatcher turn can be interrupted by the controller restarting itself.

Observed effect in production-v1 validation:

- task enters `dispatching`
- result file is eventually written to disk
- normal dispatch completion events may never be written
- reconcile later recovers the task through stale-dispatch detection and result-file repair

This is currently treated as a known production-v1 boundary, not just random failure.

Implications:

- controller self-modification tasks may legitimately complete through `dispatch_timeout_recovered` + `task_repaired_from_result_file`
- operator observability must check result files and repair events, not only dispatch success events
- long-term, self-restart validation should move to a safer execution model or a more explicitly result-driven completion flow

## Future path boundaries

### Current
- `ResponsesAdapter`

### Future, when available
- `FutureSessionsAdapter`
- `FutureACPAdapter`

These future adapters should not replace the current path until they are backed by stable runtime/API capabilities.
