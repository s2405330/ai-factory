# Scope-Decision Enforcement Progression

Last updated: 2026-03-10

## Purpose

Define the next implementation phase after the current informational-only scope-decision integration.

## Implementation status

Slice 1 is now implemented in code:

- `services/controller/app/services/scope_decision_effects.py` evaluates active scope decisions into structured non-blocking `scope_decision_effects` payloads
- `materialization_guard`, materialized task `execution_spec`, task `execution_handoff`, stored `apply_followup`, and dispatcher preflight task events now carry those payloads where relevant

Still deferred from this design:

- prompt-specific warning blocks beyond the embedded JSON contracts
- approval-backed `confirmation_required` scope gates
- any hard blocking in materialization, dispatch, or apply

This note is intentionally narrow:

- build on the planner/materialization/task metadata that already exists
- add deeper enforcement in ordered slices
- avoid risky hard blocking in this phase
- reuse existing controller mechanisms where possible (`materialization_guard`, `approval_requests`, `board_lane`, `control_summary`, `autopilot_blockers`, task events)

## Current baseline in code

Existing scope-decision behavior already lands in four places:

- planner semantics
  - `services/controller/app/services/project_planner.py`
  - `_scope_decision_plan_context()`
  - `_plan_scope_decision_semantics()`
- materialization and project guard shaping
  - `services/controller/app/main.py`
  - `_materialization_scope_decision_context()`
  - `_compute_materialization_guard()`
  - `materialize_plan_api()`
- task-facing execution/apply metadata
  - `services/controller/app/main.py`
  - `_build_task_execution_contract()`
  - apply-followup injection during plan materialization
- execution/runtime handoff
  - `services/controller/app/services/prompt_builder.py`
  - `build_task_prompt()`

Important current boundary:

- scope decisions are propagated as read-only context today
- the dispatcher/runtime path does not yet consume them for gating
- the only hard gate in this area today is the existing plan-revision confirmation path in `materialization_guard`
- `repositories/tasks.py::fetch_ready_task()` already knows how to respect task dependencies and pending approvals, which is the safest existing gating primitive to reuse later

## Common evaluation record

Slice 1 introduced one shared evaluator instead of embedding phase-specific heuristics in multiple places.

Current service boundary:

- `services/controller/app/services/scope_decision_effects.py`
- entrypoint shape:
  - `evaluate_scope_decision_effects(*, phase, materialization_scope_context=None, planner_semantics=None, active_scope_decisions=None)`

Suggested normalized result shape:

```json
{
  "phase": "plan|materialize|execute|apply",
  "enforcement_level": "informational|soft_warning|confirmation_required|hard_block",
  "effect_codes": ["exclude_attention_needed", "constraint_attention_needed"],
  "summary": "Accepted scope decisions affect this step.",
  "matching_decisions": [
    {
      "decision_key": "...",
      "decision_type": "exclude",
      "applies_to_phase": "apply",
      "status": "accepted"
    }
  ],
  "recommended_action": "none|warn|create_approval_request|split_task|revise_plan",
  "non_blocking": true
}
```

Notes:

- first slice does **not** require new SQL tables
- store this record inside existing JSON payloads and events first
- keep `materialization_guard` revision confirmation separate; this new record should augment it, not overload its current meaning

## Enforcement levels

### 0. `informational`

Meaning:

- current behavior
- carry scope-decision context and summaries forward
- no change to control flow

Applies in:

- planner
- materializer
- task read models
- prompt context

### 1. `soft_warning`

Meaning:

- controller detects likely tension between accepted scope decisions and the current step
- execution is still allowed
- operator/worker sees a structured warning and the controller records it in events/read models

Applies in:

- planner: mark the plan/spec as needing attention, but do not refuse draft/revision creation
- materializer: attach warning metadata to `materialization_guard`, `execution_spec`, `execution_handoff`, and `apply_followup`
- execution/runtime: add a short preflight warning block before dispatch and record a task event
- apply: make approval detail and verification notes explicitly mention the warning

### 2. `confirmation_required`

Meaning:

- the controller should require an explicit human/operator checkpoint before automatically proceeding
- this should reuse existing approval/gating paths instead of introducing new refusal logic

Applies in:

- materializer: create a pending approval request for the affected task/milestone instead of silently letting it flow into `ready`
- execution/runtime: later slice only; block automatic dispatch by leaving a pending approval on the task rather than failing mid-run
- apply: preferred first use; require explicit approval for apply work that conflicts with accepted scope decisions

Implementation rule:

- use `approval_requests` plus existing `fetch_ready_task()` behavior, because pending approvals already stop dispatch safely
- prefer `board_lane = 'blocked'` or existing approval-oriented lanes for visibility, not silent rejection

### 3. `hard_block`

Meaning:

- controller refuses materialization, dispatch, or apply because the action is incompatible with accepted scope decisions

Status:

- explicitly deferred for now
- do not implement until soft-warning and confirmation-required behavior proves useful with real operator traffic

## Decision-type behavior map

### `exclude`

Intent:

- work should not include the excluded area in the stated phase/iteration

Expected behavior:

- planner: keep excluded work out of milestone descriptions and success criteria
- materializer: if a milestone/task/apply-followup clearly targets the excluded area, emit `exclude_conflict`
- execution/runtime: warn if the task handoff still implies excluded work
- apply: if an apply step would execute excluded work, escalate to `confirmation_required`

### `constraint`

Intent:

- work may proceed, but must honor an additional rule or boundary

Expected behavior:

- planner: reflect constraints in plan/spec wording
- materializer: carry them into `execution_spec.constraints` and add `constraint_attention_needed` when the task/apply contract does not visibly mention them
- execution/runtime: include concise reminder/checklist text in prompt preflight
- apply: require verification notes to mention the constraint when relevant

### `sequencing`

Intent:

- work must happen after, before, or alongside some other step

Expected behavior:

- planner: shape milestone order and summaries
- materializer: compare against existing milestone order and default dependency chain
- execution/runtime: if a task is about to run out of the intended order, warn first
- apply: if apply would happen before the prerequisite milestone/task/approval is done, escalate to `confirmation_required`

Important boundary:

- automatic dependency/DAG rewriting beyond the existing simple materialization chain stays deferred in this phase

### `defer`

Intent:

- work is intentionally postponed to a later iteration, later phase, or separate follow-up

Expected behavior:

- planner: keep deferred work out of the current plan body when possible
- materializer: if a current milestone or task still represents deferred work, emit `defer_conflict`
- execution/runtime: warn if the task contract claims deferred deliverables
- apply: treat live apply on deferred work as `confirmation_required`

### `include`

Intent:

- positive guidance that something belongs in scope

Expected behavior:

- planner/materializer: use as shaping guidance
- execution/apply: informative only unless paired with another decision type

### `assumption`

Intent:

- temporary working assumption until clarified or contradicted

Expected behavior:

- planner/materializer/runtime/apply: informational only by default
- if contradicted by newer clarify answers or accepted decisions, open a clarification/revision path rather than introducing immediate hard gating

## Phase-by-phase application

### Planner

Keep the current planner semantics, but add a small structured output for downstream consumers:

- `planner_semantics.scope_decision_summary` stays as the human-readable summary
- add a machine-readable `scope_decision_effects` summary only when the evaluator finds `soft_warning` or stronger
- do not block draft/revision creation here

### Materializer

This is the safest place to deepen enforcement first, because the controller already computes guard state before tasks are created.

Add evaluator output to:

- `materialization_guard.scope_decision_effects`
- `execution_spec.scope_decision_effects`
- `execution_handoff.scope_decision_effects`
- `apply_followup.scope_decision_effects`
- optional project event payloads for `plan_materialization_guard_evaluated` / `plan_materialization_started`

If the level is `confirmation_required` in a later slice:

- create a pending approval request instead of creating a silently runnable task
- prefer a new approval kind such as `scope_confirmation` for non-apply scope checkpoints
- keep the current revision-confirmation flow separate from this new scope-confirmation flow

### Execution/runtime

First safe slice:

- evaluate before `adapter.dispatch_task(task)` in `workers/dispatcher_loop.py`
- record a task event such as `scope_decision_preflight_evaluated`
- add a short warning block to `build_task_prompt()` when the level is `soft_warning` or stronger
- do **not** fail dispatch yet

Later safe slice:

- if the task already has a pending scope-related approval request, let existing `fetch_ready_task()` behavior keep it out of dispatch
- do not add mid-turn cancellation or worker-side refusal yet

### Apply

This is the best first real gating target.

Why:

- apply already has explicit approvals
- apply is where `exclude`, `defer`, and `sequencing` decisions are most safety-relevant
- the code already has apply-focused contracts and approval events

Use scope-decision effects to:

- enrich `_build_apply_followup_contract()` output
- enrich approval detail text for apply approvals
- escalate to `confirmation_required` when accepted scope decisions say the apply step is excluded, deferred, or out of order

## Ordered implementation slices

### Slice 1 — shared evaluator + read-only effect payloads

Status: implemented.

The common evaluator now attaches non-blocking `scope_decision_effects` to:

- `materialization_guard`
- materialized task `execution_spec`
- task `execution_handoff`
- `apply_followup`
- dispatch preflight task events (`scope_decision_preflight_evaluated`)

No new gating yet.

### Slice 2 — soft warnings in runtime and operator surfaces

Status: implemented.

Warning propagation now appears in:

- prompt preflight text in `build_task_prompt()`
- `materialization_guard.scope_warnings`
- project/task read models where operators already inspect contracts
- control-summary and recommended/pending action warning summaries

Still non-blocking.

### Slice 3 — confirmation-required for apply and obvious defer/exclude conflicts

Status: implemented narrowly.

Current behavior:

- apply-phase `exclude`, `defer`, and `sequencing` effects now escalate from soft warning to `confirmation_required`
- materialization reuses the existing `kind: "apply"` approval path when an apply follow-up step hits that level, even if the milestone was not already marked `requires_approval`
- pending approvals still do the blocking through the existing `approval_requests` + `fetch_ready_task()` path; no new worker/runtime refusal logic was added
- apply approval detail and apply-follow-up metadata now carry the scope-conflict explanation so operators can see why confirmation is required

Still deferred in this slice:

- non-apply `scope_confirmation` approvals
- dispatcher/runtime-side execution gating beyond the existing pending-approval hold
- any broader hard-block behavior

### Slice 4 — confirmation-required before normal execution dispatch

Expand the same approval-backed pattern to non-apply tasks when the evaluator finds strong scope conflicts.

Still avoid worker-side refusal.

### Slice 5 — revisit hard blocking only after operator validation

Only after the above slices prove useful should the controller consider:

- refusing `materialize_plan_api()` for scope conflicts
- refusing dispatch in `dispatcher_loop.py`
- automatic task rejection or hard board-lane forcing
- hard refusal language in the worker prompt

## Explicitly deferred

The following should remain deferred in this phase:

- hard blocking in `materialize_plan_api()`, `fetch_ready_task()`, or `dispatcher_loop.py` based only on scope decisions
- worker-side or prompt-level refusal as the primary enforcement path
- code-diff-aware semantic conflict detection
- automatic rewriting of task DAG/dependencies beyond the current simple chain
- auto-superseding or auto-closing older scope decisions
- bulk decision editing, cross-item derived decision sourcing, or richer event taxonomy work beyond current needs
- combining scope-decision confirmation with the existing plan-revision confirmation into one opaque gate

## Recommended next implementation slice

Proceed to Slice 4, but keep it narrow.

Slices 1 through 3 now cover the shared evaluator, payload attachment, prompt/runtime warning text, operator-facing warning summaries, and apply-focused approval-backed `confirmation_required` gating for obvious exclude/defer/sequencing conflicts. The next highest-signal step is extending the same approval-backed pattern to selected non-apply execution checkpoints without adding worker-side refusal or broader hard blocking.
