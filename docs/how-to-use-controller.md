# How to use ai-factory controller (current production-v1 path)

This guide explains how to use the current `ai-factory/controller` runtime path.

Current path:

```text
controller -> RuntimeAdapter -> ResponsesAdapter -> OpenClaw /v1/responses
```

---

## 1. Start the stack

From `workspace/ai-factory`:

```bash
docker compose up -d --build
```

Check status:

```bash
docker compose ps
```

Expected services:

- `postgres`
- `memory-service`
- `controller`

Controller listens on:

```text
http://127.0.0.1:18000
```

---

## 2. Health check

```bash
curl http://127.0.0.1:18000/health
```

Expected:

```json
{"ok": true}
```

Read-only operator snapshot:

```bash
curl 'http://127.0.0.1:18000/ops/summary'
```

Expected response shape:

```json
{
  "completed_task_count": 18,
  "failure_count": 3,
  "repair_count": 1,
  "retryable_task_count": 2,
  "dead_letter_count": 0,
  "dispatching_task_count": 1,
  "oldest_dispatching_updated_at": "2026-03-09T00:03:00+00:00",
  "dispatch_lease_seconds": 1200
}
```

Interpret the dispatching health fields together:

- `dead_letter_count` is the current `failed_permanent` bucket size
- `dispatching_task_count` is the number of tasks presently leased in `dispatching`
- `oldest_dispatching_updated_at` is the oldest `updated_at` among those leased tasks
- compare `oldest_dispatching_updated_at` to current time and `dispatch_lease_seconds` before declaring a dispatch fault

Detailed operator snapshot:

```bash
curl 'http://127.0.0.1:18000/ops/observability?limit=20'
```

Expected response shape:

```json
{
  "failures": [
    {
      "task_id": 42,
      "case_id": "...",
      "status": "failed_retryable",
      "attempts": 1,
      "max_attempts": 3,
      "next_retry_at": "2026-03-09T00:00:30+00:00",
      "last_error": "...",
      "updated_at": "2026-03-09T00:00:00+00:00"
    }
  ],
  "repairs": [
    {
      "task_id": 41,
      "repaired_at": "2026-03-09T00:05:00+00:00",
      "status": "success",
      "summary": "Recovered task state from result contract on disk."
    }
  ]
}
```

Read-only single-task investigation:

```bash
curl 'http://127.0.0.1:18000/ops/tasks/42?event_limit=10&artifact_limit=10'
```

Expected response shape:

```json
{
  "overview": {
    "task_id": 42,
    "case_id": "...",
    "status": "failed_retryable",
    "attempts": 1,
    "max_attempts": 3,
    "next_retry_at": "2026-03-09T00:00:30+00:00",
    "lease_owner": null,
    "lease_expires_at": null,
    "last_error": "...",
    "created_at": "2026-03-09T00:00:00+00:00",
    "updated_at": "2026-03-09T00:00:00+00:00",
    "event_count": 4,
    "artifact_count": 2,
    "latest_event_type": "dispatch_failed",
    "latest_event_at": "2026-03-09T00:00:00+00:00"
  },
  "events": [
    {
      "id": 101,
      "event_type": "dispatch_failed",
      "detail": "{\"error\": \"...\"}",
      "created_at": "2026-03-09T00:00:00+00:00"
    }
  ],
  "artifacts": [
    {
      "id": 55,
      "kind": "result_text",
      "path": null,
      "content_preview": "BEGIN_TASK_RESULT ...",
      "metadata_preview": "{}",
      "created_at": "2026-03-09T00:00:05+00:00"
    }
  ]
}
```

Read-only retry queue snapshot:

```bash
curl 'http://127.0.0.1:18000/ops/retry-queue?limit=20'
```

Expected response shape:

```json
{
  "tasks": [
    {
      "task_id": 42,
      "case_id": "...",
      "status": "failed_retryable",
      "attempts": 1,
      "max_attempts": 3,
      "next_retry_at": "2026-03-09T00:00:30+00:00",
      "last_error": "...",
      "updated_at": "2026-03-09T00:00:00+00:00"
    }
  ]
}
```

Read-only dead-letter snapshot (current production-v1 = `failed_permanent` bucket):

```bash
curl 'http://127.0.0.1:18000/ops/dead-letter?limit=20'
```

Expected response shape:

```json
{
  "count": 3,
  "tasks": [
    {
      "task_id": 43,
      "case_id": "...",
      "status": "failed_permanent",
      "attempts": 3,
      "max_attempts": 3,
      "last_error": "...",
      "updated_at": "2026-03-09T00:10:00+00:00"
    }
  ]
}
```

`count` is the total current dead-letter size (`failed_permanent` tasks), while `tasks` remains limited by the `limit` query parameter.

---

## 3. Create a task

Current API entrypoint:

```bash
curl -X POST http://127.0.0.1:18000/cases \
  -H 'Content-Type: application/json' \
  -d '{
    "goal": "Create ai-factory/task-results/hello-controller.txt with exact text hello controller",
    "repo_subdir": "ai-factory"
  }'
```

Expected response shape:

```json
{
  "case_id": "...",
  "task_id": 123
}
```

---

## 3a. Inspect the Phase 1 project/planning layer

Create a project:

```bash
curl -X POST http://127.0.0.1:18000/projects \
  -H 'Content-Type: application/json' \
  -d '{
    "project_key": "phase1-demo",
    "title": "Phase 1 managed-system demo",
    "raw_goal": "Turn the current controller into the smallest credible managed-system demo without changing the execution kernel."
  }'
```

Generate a clarify draft and a plan draft:

```bash
curl -X POST http://127.0.0.1:18000/projects/1/clarify-draft -H 'Content-Type: application/json' -d '{}'
curl -X POST http://127.0.0.1:18000/projects/1/plan-draft -H 'Content-Type: application/json' -d '{}'
```

The clarify draft now carries the frozen execution contract in three coordinated pieces:

- top-level spec fields such as scope, constraints, success criteria, and approval boundary
- a canonical `execution_spec` block with explicit `scope`, `constraints`, `success_criteria`, `task_class`, `change_surface`, `verification_artifact`, and `live_apply_posture`
- an `execution_handoff` block that keeps the compact five-field downstream intake contract and revision-trigger guidance

Downstream execution work should use the canonical `execution_spec` as the frozen boundary and treat `execution_handoff` as the shorter intake summary layered on top of it.

Inspect the project snapshot, latest board, and event stream:

```bash
curl http://127.0.0.1:18000/projects/1
curl http://127.0.0.1:18000/projects/1/status
curl http://127.0.0.1:18000/projects/1/board
curl http://127.0.0.1:18000/projects/1/events
```

The snapshot, status, and board surfaces now expose a typed `control_summary` shape that makes the controller's current planning posture easier to consume:

- `current_gate`: the current human/automation gate inferred from control status plus blockers
- `pending_operator_action_count`: how many controller-owned next steps remain
- `next_recommended_action`: the same action descriptor surfaced as the top recommendation
- `top_blocker` and `autopilot_blockers`: the structured blocker list, including machine-readable blocker codes
- `next_resolution`: the first controller-owned action that can resolve the top blocker when one is available
- `latest_plan_guard_requires_confirmation` / `latest_plan_guard_confirmation_recorded`: whether revision materialization is still waiting for explicit confirmation

Inspect the latest or a specific plan version:

```bash
curl http://127.0.0.1:18000/projects/1/plans
curl http://127.0.0.1:18000/projects/1/plans/2/milestones
curl http://127.0.0.1:18000/projects/1/plans/2/tasks
curl 'http://127.0.0.1:18000/projects/1/materialize-guard?plan_id=2'
```

Those plan-specific milestone/task endpoints are useful after plan materialization because they let operators inspect exactly which milestones and tasks belong to a given plan version instead of inferring it only from the latest project snapshot.

Materialized task records now also expose the frozen downstream execution contract:

- `acceptance_criteria`: the stored task acceptance payload, including the milestone linkage and the resolved `execution_spec` / `apply_followup` contract
- `collaboration_plan`: the stored task collaboration payload, including the milestone role map and the resolved `execution_handoff` / `apply_followup` contract
- `execution_spec`: the task-specific scope, constraints, success criteria, exact task class, narrowed change surface, verification artifact path, and live-apply posture
- `execution_handoff`: the compact five-field intake summary (`deliverable`, `task_class`, `change_surface`, `verification_artifact`, `live_apply_posture`) plus revision-trigger guidance
- `apply_followup` when the milestone is the separate controlled apply step

On read surfaces, any `task-results/<task_id>-...` placeholders inside those stored JSON blobs are resolved to the real task ID so operators see the exact verification artifact path the task is expected to use.

---

## 3b. Revise a draft spec or plan

Create a clarify revision on top of the latest spec:

```bash
curl -X POST http://127.0.0.1:18000/projects/1/clarify-revision \
  -H 'Content-Type: application/json' \
  -d '{
    "overrides": {
      "constraints": [
        "Keep the current execution kernel as the durable runtime foundation.",
        "Treat live apply/rebuild as a separate operator step unless explicitly required.",
        "Document operator-visible behavior before any follow-up apply."
      ]
    }
  }'
```

Create a plan revision on top of the latest plan:

```bash
curl -X POST http://127.0.0.1:18000/projects/1/plan-revision \
  -H 'Content-Type: application/json' \
  -d '{
    "overrides": {
      "milestones": [
        {
          "title": "Clarify scope",
          "status": "planned",
          "description": "Freeze the execution spec so downstream work has explicit scope, constraints, success criteria, task class, change surface, verification artifact, and live-apply posture.",
          "roles": {"orchestrator": "openclaw"},
          "board_lane": "ready",
          "requires_approval": false
        },
        {
          "title": "Finalize docs and runbooks",
          "status": "planned",
          "description": "Update operator/developer documentation so the new behavior is understandable and operable.",
          "roles": {"orchestrator": "openclaw", "executor": "codex"},
          "board_lane": "review",
          "requires_approval": false
        },
        {
          "title": "Implement core work",
          "status": "planned",
          "description": "Deliver the main implementation tasks needed to satisfy the agreed project goal.",
          "roles": {"orchestrator": "openclaw", "executor": "codex", "reviewer": "openclaw"},
          "board_lane": "ready",
          "requires_approval": false
        },
        {
          "title": "Apply and verify",
          "status": "planned",
          "description": "Handle any required live apply/rebuild/deployment and post-change verification as a separate controlled step.",
          "roles": {"orchestrator": "openclaw", "tester": "openclaw", "reviewer": "openclaw"},
          "board_lane": "apply_pending",
          "requires_approval": true
        }
      ]
    }
  }'
```

Plan revisions record `plan_json.revision_meta` with:

- `based_on_plan_id`
- `revision_summary`
- `materialization_guard`

The guard requires explicit confirmation only when a revision changes execution-affecting milestone behavior:

- a new approval milestone is introduced
- an existing milestone changes board lane
- an existing milestone changes role assignments

When that happens, `GET /projects/<project_id>/status` returns `control_status: "revision_pending_confirmation"` until the revised plan is materialized.

---

## 3c. Evaluate and confirm revision impact before materialization

Read the latest status and guard:

```bash
curl http://127.0.0.1:18000/projects/1/status
curl 'http://127.0.0.1:18000/projects/1/materialize-guard?plan_id=2'
```

If the guard reports `requires_confirmation: true`, a normal materialization attempt is rejected with HTTP 409:

```bash
curl -X POST http://127.0.0.1:18000/projects/1/materialize-plan \
  -H 'Content-Type: application/json' \
  -d '{"plan_id": 2, "repo_subdir": "ai-factory"}'
```

Expected error shape:

```json
{
  "detail": {
    "message": "materialization requires explicit confirmation for revision impact",
    "project_id": 1,
    "plan_id": 2,
    "materialization_guard": {
      "requires_confirmation": true,
      "reasons": ["milestone board lanes changed"]
    }
  }
}
```

Proceed only when the revision impact is understood:

```bash
curl -X POST http://127.0.0.1:18000/projects/1/materialize-plan \
  -H 'Content-Type: application/json' \
  -d '{
    "plan_id": 2,
    "repo_subdir": "ai-factory",
    "confirm_revision_impact": true
  }'
```

Useful follow-up checks:

- `GET /projects/<project_id>` returns `latest_plan_guard` and `latest_plan_guard_note`
- `GET /projects/<project_id>/board` mirrors the same guard fields on the board snapshot
- `GET /projects/<project_id>/events` shows `project_plan_revised`, `plan_materialization_guard_evaluated`, `plan_materialization_started`, and `plan_materialization_completed`
- `POST /projects/<project_id>/materialize-plan` with `allow_existing=true` reuses an already materialized plan instead of duplicating tasks

---

## 3d. Execute the next recommended controller action

The project snapshot and status surfaces now expose `pending_operator_actions` plus a `recommended_operator_action`. For the actions created by the planning layer itself, each action now includes:

- `controller_endpoint`
- `controller_payload`
- `reason_code`
- `reason_context`
- `automation_mode`
- `eligible_for_autopilot`
- `human_gate_required`
- `autopilot_blockers`
- `apply_followup` on pending apply approvals, with the runbook path, verification artifact path, and completion requirements for the separate controlled step

Use `reason_code` as the stable machine-readable explanation for why the action surfaced. `reason_context` carries the key IDs or booleans behind that recommendation, so automation can branch on the controller state without parsing the human-facing `detail` string.
The automation fields tell you whether the recommendation is safe for autopilot-style execution. Current controller-generated modes include `autopilot_eligible`, `human_confirmation_required`, `human_approval_required`, `manual_revision_branch`, and `policy_gated`.
When the recommended action is a pending apply approval, inspect `apply_followup` before approving it. The controller now carries the exact `runbook_path`, the concrete `verification_artifact` path for that task, and the evidence requirements for the separate live-apply step instead of leaving them implicit in the milestone title.

Example:

```bash
curl http://127.0.0.1:18000/projects/1/status
```

If the recommended action includes:

```json
{
  "kind": "create_plan_draft",
  "reason_code": "project_has_spec_but_no_plan",
  "reason_context": {
    "latest_spec_id": 1,
    "has_latest_plan": false
  },
  "controller_endpoint": "/projects/1/act",
  "controller_payload": {
    "action": "create_plan_draft",
    "spec_id": 1
  }
}
```

Current controller-generated `reason_code` values:

- `project_has_no_spec`: create the first clarify draft
- `project_has_spec_but_no_plan`: create the first plan draft from the latest spec
- `spec_revision_available`: create a new clarify revision from the latest spec
- `plan_revision_available`: create a new plan revision from the latest plan
- `latest_revision_needs_confirmation`: confirm the latest revised plan before first materialization
- `latest_plan_ready_to_materialize`: materialize the latest plan
- `pending_approval_request`: decide a pending approval request

you can execute it directly through the controller:

```bash
curl -X POST http://127.0.0.1:18000/projects/1/act \
  -H 'Content-Type: application/json' \
  -d '{
    "action": "create_plan_draft",
    "spec_id": 1
  }'
```

If you want the controller to resolve and run the current highest-priority recommendation itself, use:

```bash
curl -X POST http://127.0.0.1:18000/projects/1/act \
  -H 'Content-Type: application/json' \
  -d '{"action": "run_recommended"}'
```

`run_recommended` and `run_next` are aliases. The response includes:

- `action`: the request you sent
- `executed_action`: the resolved action the controller actually ran
- `audit_event_type`: the project event emitted for the execution trace
- `result.action_result`: the raw payload from that action
- `result.pending_operator_actions`: the refreshed remaining action queue
- `result.before_control_summary` / `result.after_control_summary`: the controller-owned planning posture before and after the action
- `result.control_transition`: the narrated delta between those summaries

`result.control_transition` now carries a stable summary that higher-level automation or operator tooling can render directly:

- `transition_kind`: coarse transition classifier such as `noop_preview`, `gate_cleared`, `advanced_to_planning`, `advanced_to_execution`, `blocker_reduced`, or `blocker_added`
- `transition_focus`: whether the main change was about `preview`, `gate`, `planning`, `execution`, `blocker`, `recommendation`, `automation`, or generic `state`
- `transition_note`: a human-readable explanation of what changed and what the next recommended step is when relevant
- blocker diffs: `blocker_codes_before`, `blocker_codes_after`, `blocker_codes_removed`, and `blocker_codes_added`

The same `before_control_summary`, `after_control_summary`, and `control_transition` payload is also written into the corresponding project event trace so `/projects/{project_id}/events` can be used as a control-loop timeline instead of only a raw action log.

`POST /projects/<project_id>/act` also accepts controller-owned policy filters for `run_recommended` / `run_next`:

- `allowed_reason_codes`: only permit listed recommendation reasons
- `blocked_reason_codes`: deny listed recommendation reasons
- `allowed_automation_modes`: only permit listed `recommended_operator_action.automation_mode` values
- `require_eligible_for_autopilot`: deny recommendations where `eligible_for_autopilot` is false
- `block_human_gate_actions`: deny recommendations where `human_gate_required` is true

When `run_recommended` or `run_next` is combined with any of these autopilot controls:

- `max_steps > 1`
- `max_mutating_steps`
- `stop_on_reason_codes`
- `stop_on_control_statuses`

the controller treats the request as an autopilot loop instead of a one-step alias. With `dry_run=true` it returns `record_kind: "autopilot_preview"`. Without `dry_run`, it executes the loop and returns `record_kind: "autopilot_run"`.

Example: preview the current recommendation but refuse anything outside the autopilot-safe lane:

```bash
curl -X POST http://127.0.0.1:18000/projects/1/act \
  -H 'Content-Type: application/json' \
  -d '{
    "action": "run_recommended",
    "dry_run": true,
    "allowed_automation_modes": ["autopilot_eligible"],
    "require_eligible_for_autopilot": true,
    "block_human_gate_actions": true
  }'
```

If there is no current recommendation, dry-run now returns a structured preview payload instead of only surfacing HTTP 409:

```json
{
  "project_id": 1,
  "action": "run_recommended",
  "executed_action": "recommended_action_preview",
  "audit_event_type": "project_action_previewed",
  "result": {
    "action_result": {
      "record_kind": "recommended_action_preview",
      "recommended_action": null,
      "policy": null,
      "will_execute_action": null,
      "message": "no recommended operator action available"
    }
  }
}
```

If policy blocks the current recommendation, dry-run likewise returns a preview payload rather than only failing with HTTP 409:

```json
{
  "project_id": 1,
  "action": "run_recommended",
  "executed_action": "recommended_action_preview",
  "audit_event_type": "project_action_previewed",
  "result": {
    "action_result": {
      "record_kind": "recommended_action_policy_blocked",
      "recommended_action": {
        "kind": "decide_approval_request",
        "reason_code": "pending_approval_request",
        "automation_mode": "human_approval_required",
        "eligible_for_autopilot": false,
        "human_gate_required": true,
        "autopilot_blockers": ["approval_decision_required"]
      },
      "policy": {
        "permitted": false,
        "allowed_automation_modes": ["autopilot_eligible"],
        "require_eligible_for_autopilot": true,
        "block_human_gate_actions": true,
        "violations": [
          {"type": "not_in_allowed_automation_modes"},
          {"type": "not_autopilot_eligible"},
          {"type": "human_gate_required"}
        ]
      },
      "will_execute_action": null,
      "message": "recommended action blocked by policy"
    }
  }
}
```

Autopilot dry-run uses the same request surface. Example:

```bash
curl -X POST http://127.0.0.1:18000/projects/1/act \
  -H 'Content-Type: application/json' \
  -d '{
    "action": "run_recommended",
    "dry_run": true,
    "max_steps": 3,
    "allowed_automation_modes": ["autopilot_eligible"],
    "require_eligible_for_autopilot": true,
    "block_human_gate_actions": true,
    "stop_on_reason_codes": ["pending_approval_request"]
  }'
```

The preview response includes `autopilot_summary`, which echoes the requested policy controls so operators can confirm what constrained the preview:

```json
{
  "record_kind": "autopilot_preview",
  "autopilot_summary": {
    "max_steps": 3,
    "planned_step_count": 2,
    "predicted_reason_codes": [
      "project_has_spec_but_no_plan",
      "latest_plan_ready_to_materialize"
    ],
    "automation_mode": "autopilot_eligible",
    "eligible_for_autopilot": true,
    "autopilot_blockers": ["reason_code_boundary"],
    "allowed_automation_modes": ["autopilot_eligible"],
    "require_eligible_for_autopilot": true,
    "block_human_gate_actions": true,
    "stop_on_reason_codes": ["pending_approval_request"],
    "termination_reason": "stop_on_reason_code"
  }
}
```

The same policy fields also appear in the non-dry-run `autopilot_summary`, alongside `executed_step_count`, `mutating_step_count`, and the start/end control statuses.

Supported action names:

- `create_clarify_draft`
- `create_plan_draft`
- `create_clarify_revision`
- `create_plan_revision`
- `confirm_latest_revision_impact`
- `confirm_plan_revision_impact`
- `materialize_plan`
- `materialize_latest_plan`
- `decide_approval_request`
- `approve_request`
- `reject_request`
- `run_recommended`
- `run_next`

Revision actions accept the same `summary` field plus an `overrides` object and use `spec_id` or `plan_id` as the base version to revise. Example:

```bash
curl -X POST http://127.0.0.1:18000/projects/1/act \
  -H 'Content-Type: application/json' \
  -d '{
    "action": "create_plan_revision",
    "plan_id": 2,
    "overrides": {
      "milestones": [
        {
          "title": "Clarify scope",
          "status": "planned",
          "description": "Freeze the execution spec so downstream work has explicit scope, constraints, success criteria, task class, change surface, verification artifact, and live-apply posture.",
          "roles": {"orchestrator": "openclaw"},
          "board_lane": "ready",
          "requires_approval": false
        },
        {
          "title": "Implement core work",
          "status": "planned",
          "description": "Deliver the main implementation tasks needed to satisfy the agreed project goal.",
          "roles": {"orchestrator": "openclaw", "executor": "codex", "reviewer": "openclaw"},
          "board_lane": "review",
          "requires_approval": false
        },
        {
          "title": "Apply and verify",
          "status": "planned",
          "description": "Handle any required live apply/rebuild/deployment and post-change verification as a separate controlled step.",
          "roles": {"orchestrator": "openclaw", "tester": "openclaw", "reviewer": "openclaw"},
          "board_lane": "apply_pending",
          "requires_approval": true
        }
      ]
    }
  }'
```

The response includes the raw action result plus refreshed project control state:

- `control_status`
- `latest_plan_guard`
- `latest_plan_guard_note`
- `pending_operator_actions`
- `recommended_operator_action`

The project event stream now records a `project_action_executed` entry for each successful `POST /projects/<project_id>/act` call and a `project_action_failed` entry for rejected calls. Successful traces include:

- `requested_action` and `executed_action`
- `requested_request` and `executed_request`
- `actor`
- `request_used_alias` / `requested_alias`
- `control_status_before` and `resulting_control_status`
- `recommended_action_before` and `next_recommended_action`

This keeps the planning-layer control loop inside the controller without changing the execution kernel.

Approval actions use the same endpoint:

```bash
curl http://127.0.0.1:18000/projects/1/approval-requests

curl -X POST http://127.0.0.1:18000/projects/1/act \
  -H 'Content-Type: application/json' \
  -d '{
    "action": "approve_request",
    "approval_request_id": 3
  }'
```

`approve_request` and `reject_request` are controller-action aliases for `POST /approval-requests/<request_id>/decision`.
When the approval is for an apply milestone, the pending action descriptor and the materialized task JSON both include `apply_followup` so operators can see `docs/controller-apply-runbook.md`, the expected `task-results/<task_id>-verification.txt` note, and the evidence requirements before approving the separate live step.

---

## 4. What happens after submission

After task creation:

1. controller writes task into Postgres
2. dispatcher loop picks the task
3. `ResponsesAdapter` sends the orchestration request through `/v1/responses`
4. OpenClaw main agent performs the work
5. the task must write:

```text
/root/.openclaw/workspace/ai-factory/task-results/<task_id>.json
```

6. controller validates that result file
7. task is marked `done`, `failed_retryable`, or `failed_permanent`

For controller self-modification tasks:

- prefer code changes + result file completion first
- do not rebuild/restart the controller inside the same task unless live apply is explicitly requested
- if a live rebuild is needed, treat it as a separate operator/apply step

---

## 5. Check task status in Postgres

```bash
docker exec ai-factory-postgres-1 \
  psql -U ai_factory -d ai_factory \
  -c "select id,status,last_error from tasks order by id desc limit 10;"
```

Common statuses:

- `ready`
- `dispatching`
- `running`
- `done`
- `failed_retryable`
- `failed_permanent`

Operator meaning:

- `failed_retryable` = controller will retry automatically when `next_retry_at` is reached
- `failed_permanent` = retry budget is exhausted; operator review required

---

## 6. Use observability views first

For most investigations, start with these views from `sql/004_observability_views.sql`:

### One-task overview

```bash
docker exec ai-factory-postgres-1 \
  psql -U ai_factory -d ai_factory \
  -c "select * from task_observability_overview where task_id = <task_id>;"
```

### Recent failures

```bash
docker exec ai-factory-postgres-1 \
  psql -U ai_factory -d ai_factory \
  -c "select * from task_recent_failures limit 20;"
```

### Recent repairs

```bash
docker exec ai-factory-postgres-1 \
  psql -U ai_factory -d ai_factory \
  -c "select * from task_recent_repairs limit 20;"
```

---

## 7. Check task events

```bash
docker exec ai-factory-postgres-1 \
  psql -U ai_factory -d ai_factory \
  -c "select task_id,event_type,created_at from task_events order by id desc limit 20;"
```

Useful events:

- `task_dispatched`
- `task_completed`
- `dispatch_failed`
- `task_repaired_from_result_file`

---

## 8. Check artifacts

```bash
docker exec ai-factory-postgres-1 \
  psql -U ai_factory -d ai_factory \
  -c "select task_id,kind,path from task_artifacts order by id desc limit 20;"
```

Expected artifact kinds:

- `result_text`
- `changed_file`
- `artifact`

---

## 9. Inspect result files

Task result files are written to:

```text
/root/.openclaw/workspace/ai-factory/task-results/
```

Example:

```bash
ls -l /root/.openclaw/workspace/ai-factory/task-results/
sed -n '1,120p' /root/.openclaw/workspace/ai-factory/task-results/<task_id>.json
```

Required shape:

```json
{
  "task_id": "<task_id>",
  "status": "success|failed",
  "summary": "...",
  "changed_files": ["..."],
  "artifacts": ["..."]
}
```

---

## 10. Check controller logs

```bash
docker compose logs controller --tail=200
```

Look for:

- `dispatch: picked task`
- `dispatch: adapter=responses`
- `dispatch: task ... completed with result contract`
- `reconcile: task ... repaired from result file`

---

## 11. Example end-to-end workflow

### Submit

```bash
curl -X POST http://127.0.0.1:18000/cases \
  -H 'Content-Type: application/json' \
  -d '{
    "goal": "Create ai-factory/task-results/sample.txt with exact text sample ok",
    "repo_subdir": "ai-factory"
  }'
```

### Observe DB

```bash
docker exec ai-factory-postgres-1 \
  psql -U ai_factory -d ai_factory \
  -c "select id,status,last_error from tasks order by id desc limit 5;"
```

### Observe result file

```bash
ls -l /root/.openclaw/workspace/ai-factory/task-results/
```

### Observe logs

```bash
docker compose logs controller --tail=100
```

---

## 12. What to do if a task fails

Check in this order:

1. `GET /ops/tasks/<task_id>` for the concise operator snapshot
2. `GET /ops/retry-queue` to see the current retry backlog ordered by `next_retry_at`
3. `task_recent_failures` to see whether it is retryable or terminal
4. `task_recent_repairs` to see whether reconcile already repaired it
5. controller logs
6. `task-results/<task_id>.json`

Fast interpretation:

- `failed_retryable`: wait for retry or inspect `last_error` and `next_retry_at`
- `failed_permanent`: retry budget is exhausted; inspect logs, events, and result file
- repair event present: controller recovered the task from the result file
- if the API snapshot is missing detail, fall back to the raw SQL views and tables below

---

## 13. Current limitations

This is the current production-v1 path, not the final target architecture.

Current limitations:

- controller depends on `/v1/responses`
- direct public `sessions/*` HTTP APIs are not assumed
- task result truth depends on shared workspace + result file contract
- long-lived persistent worker sessions are future work for `FutureSessionsAdapter`

---

## 14. Recommended operator habit

For now, the most reliable operator workflow is:

1. submit task through `/cases`
2. check `/ops/tasks/<task_id>` first
3. watch controller logs
4. inspect `task-results/<task_id>.json`
5. inspect generated artifact files

That is the current safe way to operate this controller.
