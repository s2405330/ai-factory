# Production Controller Architecture for ai-factory

## Goal

Build a production-safe orchestration layer on top of OpenClaw that can:

- dispatch work to Codex through ACP
- keep long-lived worker sessions instead of per-task one-shot runs
- reliably recover task results
- survive process restarts and partial failures
- provide auditable task/session/thread state

This architecture is based on the validated Discord path:

- `runtime="acp"`, `mode="session"`, `thread=true` works on Discord
- `sessions_send` can successfully deliver follow-up work into the same Codex ACP session
- Discord thread messages contain the real assistant output
- `sessions_history` is not reliable enough to be the primary result channel

So the production control plane must use:

- **session key for delivery**
- **Discord thread id for result recovery**
- **workspace artifacts for final verification**

---

## Source of truth

Production should not treat OpenClaw transcript APIs as the sole source of truth.

Primary truth sources should be:

1. application database
2. Discord thread events collected by controller
3. verified workspace artifacts / result files

OpenClaw runtime state is an external dependency, not the authoritative task ledger.

---

## Core principles

### 1. Long-lived worker sessions
Do not create a new ACP session per task in the steady state.

Preferred model:

- one worker session per `(project, environment, agent_type)`
- each worker session is bound to one Discord thread
- tasks are streamed into that session via `sessions_send`

### 2. Session key and thread id must both be persisted
Every production delivery path must persist:

- `openclaw_session_key`
- `discord_thread_id`
- `discord_channel_id`
- `discord_guild_id`

A task is not fully dispatched until both the session key and thread binding are known.

### 3. Structured result contract
Codex should be instructed to emit a structured result block and write a matching result file into the workspace.

This makes controller recovery independent from transcript quirks.

### 4. Controller-owned task lifecycle
Task lifecycle belongs in the controller database, not inside OpenClaw.

### 5. Repair loops are required
The system must continuously reconcile:

- tasks stuck in `running`
- sessions with no recent activity
- thread messages not yet indexed
- tasks whose artifacts exist but DB state is incomplete

### 6. Result recovery must be multi-channel
Result collection should use this priority:

1. Discord thread assistant messages
2. workspace result file / artifact verification
3. `sessions_history` only as optional auxiliary signal

---

## High-level production modules

### 1. Task API / Dispatcher
Responsibilities:

- accept incoming tasks
- validate payloads
- compute idempotency key
- insert task row
- enqueue for dispatch

### 2. Session Manager
Responsibilities:

- resolve or create worker session for `(project, env, agent_type)`
- spawn ACP thread-bound session if missing
- persist session key and thread binding
- replace degraded sessions

### 3. Delivery Engine
Responsibilities:

- render task prompt
- send task via `sessions_send`
- record delivery attempts
- track deadlines and retries

### 4. Thread Collector
Responsibilities:

- read Discord thread messages
- normalize assistant messages into DB events
- advance per-thread message cursor
- extract result blocks

### 5. Artifact Verifier
Responsibilities:

- verify expected files / directories / git diff / result json
- attach artifacts to task record
- support completion decisions even if thread recovery is partial

### 6. Reconciler
Responsibilities:

- find inconsistent states
- repair tasks after controller restart
- re-read thread events
- verify artifact-only completions
- rotate broken worker sessions

### 7. Project planning and revision control
Responsibilities:

- persist project specs, plan versions, milestones, and role profiles
- expose project-level control state separately from individual task state
- compute materialization guards for revised plans
- block first materialization of execution-affecting revisions until explicitly confirmed
- emit a project event stream that explains revision and materialization decisions

---

## Recommended task state machine

### Task states

- `queued`
- `dispatching`
- `dispatched`
- `running`
- `waiting_result`
- `completed`
- `failed`
- `timed_out`
- `cancelled`

### Meaning

- `queued`: accepted, not yet sent
- `dispatching`: resolving session/thread and creating delivery record
- `dispatched`: delivery request sent, awaiting evidence of execution
- `running`: worker thread shows activity or execution has started
- `waiting_result`: execution likely done, waiting for structured result or artifact confirmation
- `completed`: final result confirmed
- `failed`: execution definitively failed
- `timed_out`: no valid completion within SLA
- `cancelled`: cancelled by operator/system

---

## Worker session lifecycle

### Worker session states

- `provisioning`
- `active`
- `degraded`
- `draining`
- `closed`

### Rules

- new task assignment only goes to `active`
- `degraded` sessions remain readable but should stop accepting fresh tasks
- session replacement should create a new Discord thread-bound ACP session and atomically switch routing

---

## Delivery contract with OpenClaw

### Session creation
Use:

- `runtime="acp"`
- `agentId="codex"`
- `thread=true`
- `mode="session"`

Persist returned:

- `childSessionKey`

Then resolve thread binding and persist:

- `discord_thread_id`

### Task delivery
Use:

- `sessions_send(sessionKey, message)`

Do not model success as merely “HTTP 200”.
A delivery is only truly accepted into your state machine if at least one of these occurs:

- new assistant/system activity observed in the bound Discord thread
- expected artifact appears
- explicit result file appears

---

## Result contract for Codex tasks

Every task prompt should require the worker to output and persist the same final result payload.

Example response contract:

```text
BEGIN_TASK_RESULT
{
  "task_id": "<task_id>",
  "status": "success|failed",
  "summary": "...",
  "changed_files": ["..."],
  "artifacts": ["..."],
  "follow_up_needed": false
}
END_TASK_RESULT
```

And also require the same JSON to be written to:

```text
/root/.openclaw/workspace/ai-factory/task-results/<task_id>.json
```

That gives two independent recovery paths:

- thread message parsing
- filesystem result file parsing

---

## Project-planning control model

The controller now has a planning layer above raw task execution. This layer is intended to remain operator-readable and auditable without changing the execution kernel.

### Persisted objects

- `projects`
- `project_specs`
- `project_plan_versions`
- `milestones`
- `project_role_profiles`
- `task_role_assignments`
- `project_events`

### Clarify draft contract

`build_clarify_draft()` and `build_clarify_revision()` now keep the frozen downstream contract synchronized in three layers inside `project_specs.spec_json`:

- top-level planning fields such as clarified goal, scope, constraints, success criteria, approval boundary, and suggested roles
- `execution_handoff`, which holds the compact downstream intake defaults: required handoff fields, allowed task classes, default change surface, verification expectations, live-apply posture, and revision triggers
- `execution_spec`, which derives the canonical execution boundary from those fields and makes `scope`, `constraints`, `success_criteria`, `task_class`, `change_surface`, `verification_artifact`, and `live_apply_posture` explicit in one stable object

The clarify-stage plan milestone is intentionally worded as "freeze the execution spec" so later planning/materialization work treats this contract as the durable boundary above the execution kernel. Materialization later narrows that boundary into task-specific `execution_spec` / `execution_handoff` payloads, but it should not silently widen the Phase 1 scope.

### Latest-plan surfaces

These read models expose the planning control state for operators and higher-level automation:

- `GET /projects/{project_id}`
- `GET /projects/{project_id}/status`
- `GET /projects/{project_id}/board`
- `GET /projects/{project_id}/tasks`
- `GET /projects/{project_id}/plans/{plan_id}/tasks`
- `GET /projects/{project_id}/events`
- `GET /projects/{project_id}/materialize-guard`

The latest project snapshot, status, and board now carry:

- `control_status`
- `latest_plan_guard`
- `latest_plan_guard_note`
- `pending_operator_actions`
- `recommended_operator_action`
- `control_summary`

`control_summary` is the typed read model for the controller's current planning posture. It includes the inferred `current_gate`, the top recommended action, the structured blocker list, the first controller-owned `next_resolution` if one exists, and the current revision-confirmation guard flags.

The task read surfaces (`GET /projects/{project_id}/tasks` and `GET /projects/{project_id}/plans/{plan_id}/tasks`) now expose the full downstream execution contract instead of forcing callers to reconstruct it from milestone titles or raw JSON blobs. Each task row includes:

- `description`
- `acceptance_criteria`
- `collaboration_plan`
- `execution_spec`
- `execution_handoff`
- `apply_followup`

This makes the persisted task contract first-class on read APIs: the controller resolves any `task-results/<task_id>-...` placeholders before returning the task row, so operator tooling and downstream automation can consume the exact verification artifact path without doing their own substitution.

Controller-generated actions now also carry:

- `controller_endpoint`
- `controller_payload`
- `reason_code`
- `reason_context`
- `automation_mode`
- `eligible_for_autopilot`
- `human_gate_required`
- `autopilot_blockers`

`reason_code` is the stable classifier for why the controller surfaced that action. `reason_context` carries the relevant IDs or booleans so higher-level automation can make routing decisions without parsing the human-readable `detail` text.
The automation fields are the controller's own summary of whether a recommended action is safe for autopilot-style execution. Current planning-layer outputs use them to distinguish actions that are directly automatable from ones that still require human confirmation, approval, or revision input.

Current controller-generated reasons are:

- `project_has_no_spec`
- `project_has_spec_but_no_plan`
- `spec_revision_available`
- `plan_revision_available`
- `latest_revision_needs_confirmation`
- `latest_plan_ready_to_materialize`
- `pending_approval_request`

### Revision workflow

The revision path is append-only:

1. `POST /projects/{project_id}/clarify-revision` creates a new spec version with `spec_json.revision_meta`
2. `POST /projects/{project_id}/plan-revision` creates a new plan version with `plan_json.revision_meta`
3. `GET /projects/{project_id}/materialize-guard` evaluates whether the revised plan can be materialized directly
4. `POST /projects/{project_id}/materialize-plan` either materializes the plan or returns HTTP 409 until `confirm_revision_impact=true` is supplied

### Controller action router

`POST /projects/{project_id}/act` is the current planning-layer action router. It exists so operators and higher-level automation can execute the next controller-recommended step without hard-coding every underlying endpoint.

Current action families:

- draft creation: `create_clarify_draft`, `create_plan_draft`
- revision creation: `create_clarify_revision`, `create_plan_revision`
- revision confirmation/materialization: `confirm_latest_revision_impact`, `materialize_latest_plan`
- approval decisions: `approve_request`, `reject_request`

The router also accepts `run_recommended` / `run_next`, which resolves the current highest-priority item from `pending_operator_actions`, copies its `controller_payload`, and returns both the requested action and the concrete `executed_action`. The resolved action metadata preserves `reason_code` and `reason_context`, so audit consumers can still tell why the controller selected that step.

`POST /projects/{project_id}/act` also accepts policy controls that apply specifically to `run_recommended` / `run_next` resolution:

- `allowed_reason_codes`
- `blocked_reason_codes`
- `allowed_automation_modes`
- `require_eligible_for_autopilot`
- `block_human_gate_actions`

Those fields are evaluated against the current recommended action descriptor before execution. The controller returns a policy summary object containing the recommendation's `reason_code`, `automation_mode`, `eligible_for_autopilot`, `human_gate_required`, `autopilot_blockers`, the requested policy inputs, and a `violations` list. Current violation types are:

- `blocked_reason_code`
- `not_in_allowed_reason_codes`
- `not_in_allowed_automation_modes`
- `not_autopilot_eligible`
- `human_gate_required`

The single-step dry-run contract changed as a result. When `dry_run=true` and the request stays in one-step alias mode, the controller now returns structured preview payloads instead of only surfacing HTTP 409 for these conditions:

- no recommendation available: `record_kind: "recommended_action_preview"`, `recommended_action: null`, `policy: null`, `will_execute_action: null`, `message: "no recommended operator action available"`
- recommendation blocked by policy: `record_kind: "recommended_action_policy_blocked"` plus `recommended_action`, `policy`, `will_execute_action: null`, and `message: "recommended action blocked by policy"`

The old HTTP 409 behavior still applies for non-dry-run calls, because those are execution attempts rather than previews.

The same endpoint also hosts the current controller-owned autopilot flow. A `run_recommended` / `run_next` request switches from single-step alias resolution into autopilot mode when any loop control is present:

- `max_steps > 1`
- `max_mutating_steps`
- `stop_on_reason_codes`
- `stop_on_control_statuses`

In dry-run mode, the response is `record_kind: "autopilot_preview"` with `preview_steps`, `termination_reason`, optional `termination_detail`, and an `autopilot_summary`. In execution mode, the response is `record_kind: "autopilot_run"` with executed `steps` plus the same summary family.

`autopilot_summary` now mirrors the safety envelope that constrained the run or preview:

- `allowed_automation_modes`
- `require_eligible_for_autopilot`
- `block_human_gate_actions`
- `stop_on_reason_codes`
- `stop_on_control_statuses`
- `termination_reason`

Execution summaries additionally report step counts and starting/ending control statuses; preview summaries report planned step counts, predicted reason codes, the derived overall `automation_mode`, `eligible_for_autopilot`, and any `autopilot_blockers`.

This keeps the planning control loop controller-owned while still exposing explicit, auditable action metadata to operators.

Each `POST /projects/{project_id}/act` call also emits a project event trace. The success path records both the requested and executed request payloads, whether the request used an alias such as `run_recommended`, the acting user, the control status before and after execution, and the next recommended controller action after the change. When those action descriptors came from `pending_operator_actions`, their `reason_code` and `reason_context` are included in the trace as well.

The action response and the mirrored project-event payload now also carry:

- `before_control_summary`
- `after_control_summary`
- `control_transition`

`control_transition` is the narrated delta between the two summaries. It has a stable `transition_kind`, a higher-level `transition_focus`, a human-readable `transition_note`, and blocker-code diff fields so downstream tools can tell whether the controller merely previewed a step, cleared a human gate, advanced planning/execution state, or changed the blocker posture.

### Materialization guard semantics

`requires_confirmation` is intentionally narrow. It is only set for revised plans when the new version changes execution-affecting milestone behavior relative to its base plan:

- a new approval milestone is introduced
- an existing milestone changes board lane
- an existing milestone changes role assignments

This keeps harmless editorial revisions cheap while forcing an explicit operator checkpoint before the controller creates a materially different set of tasks or approval gates.

### Project control status

`control_status` is derived from the latest project state, not manually set. Project list/read surfaces treat the stored `projects.status` column as a persisted mirror of that derived state: they recompute the current control status, update the row when it drifts, and emit `project_status_changed` so the repair is visible in the project event log instead of silently mutating history.

The important new status is:

- `revision_pending_confirmation`: the latest plan is a revision, its guard requires confirmation, and no tasks for that latest plan have been materialized yet

This status sits alongside the existing operational states such as `intake`, `clarifying`, `planned`, `ready`, `blocked`, `executing`, `review`, `apply_pending`, `retry_queue`, `dead_letter`, and `done`.

### Event stream expectations

Project event consumers should expect these revision-related events:

- `project_event_stream_bootstrapped`
- `project_spec_revised`
- `project_plan_revised`
- `plan_materialization_guard_evaluated`
- `plan_materialization_started`
- `plan_materialization_reused`
- `plan_materialization_completed`
- `approval_requested`
- `approval_decided`
- `project_action_executed`
- `project_action_failed`
- `project_status_changed`

`project_event_stream_bootstrapped` exists so older projects that predated the `project_events` table still gain a clear stream origin the first time `/projects/{project_id}/events` is read. That keeps event consumers from needing a special "no history existed yet" branch.

---

## Completion policy

A task should be considered complete when the controller reaches one of the following confidence levels.

### Strong success

All of:

- structured result block found in thread or result file
- artifact verification passes
- no failure marker detected

### Medium success

All of:

- expected artifacts verified
- thread shows assistant completion message

### Weak success

Only use as operator-reviewed fallback:

- expected artifacts verified
- no structured result, but no error and task objective clearly satisfied

Production automation should normally require strong or medium success.

---

## Failure classes

### Delivery failure
- spawn failed
- `sessions_send` failed
- thread binding missing

### Runtime failure
- worker thread reports error
- structured result status = failed
- expected artifact missing after completion

### Observation failure
- task likely executed but no thread result collected
- artifact exists but collector is behind
- Discord read failed temporarily

### Session failure
- worker session lost
- thread archived/closed unexpectedly
- session degraded / cannot accept follow-up

These should be modeled separately in DB and logs.

---

## Recovery / reconciliation design

A reconciliation loop should run continuously and inspect:

1. `dispatching` tasks older than N seconds
2. `running` tasks with no recent thread activity
3. `waiting_result` tasks with missing structured result
4. sessions in `degraded`
5. tasks whose expected result files already exist but state is unfinished

The reconciler should be able to:

- re-fetch thread messages since last cursor
- re-check artifact paths
- promote task to completed if evidence is sufficient
- mark session degraded and provision a replacement

---

## Observability requirements

The operator summary read model (`GET /ops/summary`) now exposes both failure buckets and dispatch-health state in one cheap poll:

- `dead_letter_count`: current `failed_permanent` bucket size
- `dispatching_task_count`: tasks presently leased in `dispatching`
- `oldest_dispatching_updated_at`: oldest `updated_at` among those leased tasks
- `dispatch_lease_seconds`: the lease window operators should compare against before declaring a dispatch fault

Callers should interpret those fields together. A non-zero `dispatching_task_count` is not automatically a fault; it becomes a stale-dispatch candidate only when `oldest_dispatching_updated_at` is older than the current lease window.

### Metrics

At minimum:

- task dispatch latency
- task completion latency
- task failure rate
- session creation success/failure
- thread collection lag
- reconciliation repair count
- artifact verification failure count

### Logs

For every task:

- task id
- project/env
- worker session id
- openclaw session key
- discord thread id
- delivery attempt id
- message cursor positions
- result parsing outcome

### Auditability

You should be able to answer:

- where was this task sent?
- which session/thread executed it?
- what final message was collected?
- what artifact verified success?
- if failed, where exactly did it fail?

---

## Recommended production database entities

### `tasks`
Canonical task state.

### `worker_sessions`
Long-lived OpenClaw/Discord worker registry.

### `task_deliveries`
All delivery attempts and retries.

### `thread_events`
Normalized Discord thread messages.

### `task_artifacts`
Verified files / outputs / reports.

### `session_health_events`
Worker session health transitions.

### `reconcile_runs`
Repair loop execution records.

---

## Security and operational notes

### 1. Open group + elevated tools is risky
Your current OpenClaw status already warns about this. Production should not expose elevated runtime tooling to broad open Discord surfaces.

### 2. Separate control threads from public chatter
Use dedicated bound worker threads for machine execution and avoid letting general user chat become execution input.

### 3. Prefer allowlists
For production automation, Discord execution surfaces should be allowlisted.

### 4. Write inside project boundaries
Prompts should pin work to the intended project path such as:

```text
/root/.openclaw/workspace/ai-factory
```

---

## Final architecture recommendation

For ai-factory production, the correct route is:

- use Discord thread-bound ACP sessions
- persist both session key and thread id
- deliver follow-up work through `sessions_send`
- collect actual assistant output from Discord thread messages
- require structured result files in workspace
- treat `sessions_history` as optional debugging aid, not the primary data path

That is the production-safe architecture boundary.
