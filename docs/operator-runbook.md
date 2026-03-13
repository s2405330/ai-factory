# Operator Runbook Index

Use this page as the production-v1 entrypoint for controller operations.

## Core operator endpoints

### Health

```bash
curl http://127.0.0.1:18000/health
```

### Summary

```bash
curl http://127.0.0.1:18000/ops/summary
```

Current live summary includes counts for:

- completed tasks
- failures
- repairs
- retryable tasks
- dead-letter tasks
- currently dispatching tasks
- current dispatch lease seconds

`/ops/summary` also returns `dispatch_lease_seconds` so operators can confirm the active dispatch lease without inspecting env config on the host.
It now also returns `dead_letter_count`, which is the current read-only count of `failed_permanent` tasks.
`oldest_dispatching_updated_at` is the oldest current `dispatching` task update time. Read it together with `dispatching_task_count` and `dispatch_lease_seconds`: when the oldest dispatching age already exceeds the lease window, inspect the corresponding task before assuming the queue is healthy.

Example shape:

```json
{
  "completed_task_count": 18,
  "failure_count": 3,
  "repair_count": 1,
  "retryable_task_count": 2,
  "dead_letter_count": 1,
  "dispatching_task_count": 1,
  "oldest_dispatching_updated_at": "2026-03-09T00:03:00+00:00",
  "dispatch_lease_seconds": 1200
}
```

Interpret the newer fields this way:

- `dead_letter_count > 0` means at least one task is already in the read-only `failed_permanent` review bucket
- `dispatching_task_count = 0` means there are no currently leased dispatch attempts
- `dispatching_task_count > 0` with an age still inside `dispatch_lease_seconds` is usually normal in-flight work
- `dispatching_task_count > 0` with an age older than `dispatch_lease_seconds` is a stale-dispatch candidate and should trigger `/ops/tasks/<task_id>` plus log review

### Observability snapshot

```bash
curl 'http://127.0.0.1:18000/ops/observability?limit=20'
```

### Retry queue

```bash
curl 'http://127.0.0.1:18000/ops/retry-queue?limit=20'
```

### Dead-letter

```bash
curl 'http://127.0.0.1:18000/ops/dead-letter?limit=20'
```

This queue is read-only in production-v1. It reflects the current `failed_permanent` bucket and is intended for investigation, not blind replay.

### Single-task investigation

```bash
curl 'http://127.0.0.1:18000/ops/tasks/<task_id>?event_limit=10&artifact_limit=10'
```

## Project control endpoints

### Project status

```bash
curl http://127.0.0.1:18000/projects/<project_id>/status
```

This is the fastest read-only check for project-planning control state. It returns:

- `control_status`
- `latest_plan_guard`
- `latest_plan_guard_note`
- `pending_operator_actions`
- `recommended_operator_action`
- `control_summary`

For controller-generated recommended actions, prefer `reason_code` as the stable explanation of why the action surfaced. `reason_context` carries the IDs or booleans needed to route the next step without scraping the human-readable `detail`.
The same action descriptor now exposes `automation_mode`, `eligible_for_autopilot`, `human_gate_required`, and `autopilot_blockers`, which tell you whether the recommendation is safe to hand to controller-owned autopilot logic or still needs a human checkpoint.

`control_summary` is the operator-friendly posture snapshot layered on top of the raw status fields. The most useful fields are:

- `current_gate`: whether the controller is waiting on revision input, materialization confirmation, approval, or no active gate
- `pending_operator_action_count`: how many controller-owned next steps remain
- `top_blocker` and `autopilot_blockers`: the structured blocker list, including machine-readable blocker codes
- `next_resolution`: the first controller-owned action that can clear the top blocker when one exists
- `latest_plan_guard_requires_confirmation` / `latest_plan_guard_confirmation_recorded`: whether a revised plan still needs explicit confirmation before first materialization

The controller also keeps the persisted `projects.status` column synchronized to this derived planning state. If an older row drifts, the next project read repairs it and `GET /projects/<project_id>/events` records `project_status_changed` so the correction is auditable instead of silent.

### Project snapshot and board

```bash
curl http://127.0.0.1:18000/projects/<project_id>
curl http://127.0.0.1:18000/projects/<project_id>/board
```

Both surfaces now include the latest plan guard plus the same typed `control_summary`, so operators can see whether a revised plan is waiting on explicit confirmation before materialization and what the controller believes the next safe step is.

### Clarify and plan draft inspection

```bash
curl -X POST http://127.0.0.1:18000/projects/<project_id>/clarify-draft \
  -H 'Content-Type: application/json' \
  -d '{}'
curl -X POST http://127.0.0.1:18000/projects/<project_id>/plan-draft \
  -H 'Content-Type: application/json' \
  -d '{}'
```

When you create or revise a clarify draft, inspect three coordinated layers before materializing any downstream tasks:

- top-level spec fields: goal, in-scope/out-of-scope lists, constraints, success criteria, and approval boundary
- `execution_spec`: the canonical frozen execution boundary with explicit scope, constraints, success criteria, allowed task classes, allowed change surface, verification-artifact expectations, and live-apply posture
- `execution_handoff`: the compact downstream intake summary with the required five-field handoff plus revision triggers

Use `execution_spec` as the durable boundary for deciding whether a downstream task still belongs in the current Phase 1 planning surface. Treat `execution_handoff` as the shorter operator/worker intake summary layered on top of that boundary, not as a replacement for the full spec.
The generated `Clarify scope` milestone description in the plan draft should now read as freezing the execution contract for downstream work rather than implying runtime apply.

### Project task contract inspection

```bash
curl http://127.0.0.1:18000/projects/<project_id>/tasks
curl http://127.0.0.1:18000/projects/<project_id>/plans/<plan_id>/tasks
```

Use the project-wide task list when triaging the current live board. Use the plan-specific task list when you need the exact materialized task set for one plan version.

The task read APIs now expose the downstream execution contract directly on each task row:

- `description`: the persisted task summary, not just the short title
- `acceptance_criteria`: the stored acceptance payload, including milestone linkage and any `apply_followup` contract
- `collaboration_plan`: the stored collaboration payload, including milestone role assignments and any `execution_handoff`
- `execution_spec`: the task-specific frozen scope, constraints, success criteria, task class, change surface, verification artifact path, and live-apply posture
- `execution_handoff`: the compact five-field intake summary for downstream execution work
- `apply_followup`: present on the separate controlled apply step so operators can inspect the runbook path, verification note path, and evidence requirements before approval

Any `task-results/<task_id>-...` placeholders inside those stored JSON payloads are resolved on read surfaces, so the returned task record already names the exact verification artifact path for that task.

### Controller action shortcut

```bash
curl -X POST http://127.0.0.1:18000/projects/<project_id>/act \
  -H 'Content-Type: application/json' \
  -d '{"action": "create_plan_draft"}'
```

Use this when `pending_operator_actions` includes `controller_endpoint` plus `controller_payload`. The endpoint executes the planning-layer action and returns the refreshed `control_status`, `latest_plan_guard`, and next recommended action.
Before replaying a recommendation, verify that its `reason_code` and `reason_context` still match the intended project state. This is safer than checking the action title alone.

If the highest-priority pending action already looks correct, you can ask the controller to resolve and run it directly:

```bash
curl -X POST http://127.0.0.1:18000/projects/<project_id>/act \
  -H 'Content-Type: application/json' \
  -d '{"action": "run_recommended"}'
```

The response includes both the requested `action` and the concrete `executed_action`, so operators can see which controller-generated shortcut actually ran.

It also now includes `result.before_control_summary`, `result.after_control_summary`, and `result.control_transition`. Use `transition_kind` / `transition_focus` for machine-sortable change classification and `transition_note` for the operator-facing explanation of what changed. The blocker-code diff fields tell you exactly which autopilot blockers were added or cleared by the action.

Use the policy filters on `POST /projects/<project_id>/act` when you want the controller to enforce autopilot boundaries instead of relying on callers to inspect the recommendation first:

- `allowed_reason_codes`: only run recommendations whose stable `reason_code` is in the allow-list
- `blocked_reason_codes`: explicitly deny listed recommendation reasons even if they would otherwise qualify
- `allowed_automation_modes`: only run recommendations whose `automation_mode` is in the allow-list
- `require_eligible_for_autopilot=true`: refuse recommendations that are not marked `eligible_for_autopilot`
- `block_human_gate_actions=true`: refuse recommendations that still require a human gate

Example preview-first workflow:

```bash
curl -X POST http://127.0.0.1:18000/projects/<project_id>/act \
  -H 'Content-Type: application/json' \
  -d '{
    "action": "run_recommended",
    "dry_run": true,
    "allowed_automation_modes": ["autopilot_eligible"],
    "require_eligible_for_autopilot": true,
    "block_human_gate_actions": true
  }'
```

Dry-run now returns structured preview payloads for the two most common non-execution cases:

- `record_kind: "recommended_action_preview"` with `message: "no recommended operator action available"` when the queue is empty
- `record_kind: "recommended_action_policy_blocked"` with `recommended_action`, `policy`, and `violations` when the controller found an action but the request policy denied it

Both of those preview shapes are returned as normal `project_action_previewed` responses instead of only surfacing HTTP 409.

For multi-step autopilot flows, keep using `run_recommended` or `run_next`, but add one of the loop controls such as `max_steps > 1`, `max_mutating_steps`, `stop_on_reason_codes`, or `stop_on_control_statuses`. In dry-run mode the response switches to `record_kind: "autopilot_preview"`; on a real run it returns `record_kind: "autopilot_run"`.

Inspect `result.action_result.autopilot_summary` before approving broad automation. It now echoes the effective policy knobs:

- `allowed_automation_modes`
- `require_eligible_for_autopilot`
- `block_human_gate_actions`
- `stop_on_reason_codes`
- `stop_on_control_statuses`
- `termination_reason`

### Project events

```bash
curl 'http://127.0.0.1:18000/projects/<project_id>/events?limit=20'
```

Use this when you need the revision/materialization timeline without going to raw SQL.

The event stream is now the canonical control-loop audit trail. Expect to see:

- `project_event_stream_bootstrapped` the first time events are read for an older project that predated `project_events`
- `project_status_changed` when a project read synchronizes the stored `projects.status` column back to the derived planning `control_status`
- `plan_materialization_started`, `plan_materialization_reused`, and `plan_materialization_completed` for plan rollout
- `approval_requested` and `approval_decided` for explicit approval gates
- `project_action_executed` / `project_action_failed` for controller action-router activity

For action traces, inspect the event payload's `before_control_summary`, `after_control_summary`, and `control_transition` fields. That gives you a narrated timeline of gate changes, blocker changes, and next-step changes without diffing raw project snapshots by hand.

### Approval requests

```bash
curl http://127.0.0.1:18000/projects/<project_id>/approval-requests
curl -X POST http://127.0.0.1:18000/approval-requests/<request_id>/decision \
  -H 'Content-Type: application/json' \
  -d '{"status": "approved", "decided_by": "human"}'
```

Pending approval requests also appear in `pending_operator_actions`. Their action payloads can be executed through `POST /projects/<project_id>/act` with `action: "approve_request"` or `action: "reject_request"` plus `approval_request_id`.
For `kind: "apply"` approvals, inspect the pending action's `apply_followup` block before approving it. That block now points at `docs/controller-apply-runbook.md`, names the expected `task-results/<task_id>-verification.txt` note, and lists the evidence the separate controlled step must record.

## Common operator workflows

### 1. Task looks stuck

Check in this order:

1. `/ops/summary`
2. `/ops/tasks/<task_id>`
3. `task-results/<task_id>.json`
4. controller logs
5. `docs/task-observability.md`

If `/ops/summary` shows `dispatching_task_count > 0`, compare `oldest_dispatching_updated_at` to current time and `dispatch_lease_seconds`. A dispatch age older than the lease window is a stale-dispatch candidate and should be investigated first.

If the task is stuck in `dispatching`:

- compare `lease_expires_at` to current time
- look for `dispatch_started`
- look for later `dispatch_timeout_recovered`
- look for `task_repaired_from_result_file`

### 2. Retry queue review

Use:

- `/ops/retry-queue`
- `/ops/summary`

Questions to answer:

- how many retryable tasks exist?
- when is the next retry due?
- is the queue draining or growing?

### 3. Dead-letter review

Use:

- `/ops/dead-letter`
- `/ops/tasks/<task_id>`
- `docs/dead-letter-runbook.md`

### 4. Controller self-modification apply

Use:

- `docs/controller-apply-runbook.md`

Default production-v1 policy:

- code change first
- result file completion first
- controller rebuild/apply as a separate operator step

### 5. Revised plan requires confirmation

Symptoms:

- `GET /projects/<project_id>/status` returns `control_status: "revision_pending_confirmation"`
- `latest_plan_guard.requires_confirmation` is `true`
- `POST /projects/<project_id>/materialize-plan` returns HTTP 409

Check in this order:

1. `GET /projects/<project_id>/status`
2. `GET /projects/<project_id>/materialize-guard?plan_id=<plan_id>`
3. `GET /projects/<project_id>/plans/<plan_id>/milestones`
4. `GET /projects/<project_id>/plans/<plan_id>/tasks`
5. `GET /projects/<project_id>/events?limit=20`

Interpret the guard reasons:

- `new approval gates introduced` means the revision added at least one milestone with `requires_approval=true`
- `milestone board lanes changed` means an existing milestone moved between board lanes such as `ready`, `review`, or `apply_pending`
- `milestone role assignments changed` means an existing milestone changed which agent owns orchestration, execution, review, or testing

Operator action:

1. Confirm the plan diff is intentional.
2. If the latest plan still needs editing, create another revision with `POST /projects/<project_id>/plan-revision` or `POST /projects/<project_id>/act` using `action: "create_plan_revision"` plus `plan_id` and `overrides`.
3. Record the confirmation with `POST /projects/<project_id>/confirm-plan-revision-impact` or `POST /projects/<project_id>/act`.
4. Materialize the plan with `POST /projects/<project_id>/materialize-plan` or `POST /projects/<project_id>/act`.
5. Re-check `/projects/<project_id>/status` and `/projects/<project_id>/board`.
6. If the plan was already materialized, retry with `allow_existing=true` instead of duplicating tasks.

This confirmation step only applies to revised plans with execution-affecting changes. A low-impact revision still shows guard metadata, but materialization can proceed without the extra confirmation flag.

### 6. Pending approval request

Symptoms:

- `GET /projects/<project_id>/approval-requests` shows one or more rows with `status: "pending"`
- `GET /projects/<project_id>/board` or `/status` shows a `pending_operator_actions` entry with `kind: "decide_approval_request"`
- the task lane is `review` or `apply_pending`

Check in this order:

1. `GET /projects/<project_id>/approval-requests`
2. `GET /projects/<project_id>/tasks`
3. `GET /projects/<project_id>/events?limit=20`
4. `GET /projects/<project_id>/board`

Operator action:

1. Confirm the pending approval title/detail matches the intended checkpoint.
2. Approve with `POST /approval-requests/<request_id>/decision`, or use `POST /projects/<project_id>/act` with `action: "approve_request"` and `approval_request_id`.
3. Reject with `POST /approval-requests/<request_id>/decision` using `status: "rejected"`, or use `POST /projects/<project_id>/act` with `action: "reject_request"`.
4. Re-check `/projects/<project_id>/board` and `/projects/<project_id>/events`.

Approval decisions emit `approval_decided`. Rejected task-linked approvals move the task into the `blocked` lane; approved task-linked approvals clear the explicit board-lane hold so normal routing can resume.

## Supporting docs

- `docs/quick-triage-checklist.md`
- `docs/task-observability.md`
- `docs/dead-letter-runbook.md`
- `docs/controller-apply-runbook.md`
- `docs/current-runtime-path.md`
- `docs/validation-status.md`
- `docs/todo.md`

## Current production-v1 notes

- normal `/v1/responses` dispatches can take minutes, not seconds
- stale-dispatch recovery exists as a safety net
- controller self-restart inside the same task is a known architecture boundary
- dispatch lease is configurable and currently defaults to 20 minutes
- project `control_status` now includes `revision_pending_confirmation` for revised plans whose latest guard requires explicit confirmation before first materialization
