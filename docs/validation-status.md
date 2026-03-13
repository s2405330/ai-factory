# ai-factory Controller Validation Status

Last updated: 2026-03-10

## Overall

The production-v1 controller path is now validated enough to be considered operational, with one important boundary:

- Normal document/code tasks can complete on the main dispatch path.
- When a controller self-modification task rebuilds/restarts the controller inside the same task, the in-flight dispatcher turn may be interrupted.
- A stale-dispatch recovery + result-file repair path is now implemented and validated as the safety net for that case.

## Current validated path

```text
controller -> RuntimeAdapter -> ResponsesAdapter -> OpenClaw /v1/responses
```

Completion boundary:

1. task work runs through `/v1/responses`
2. result file is written to `task-results/<task_id>.json`
3. controller validates the result contract
4. task reaches `done`, or falls into retry/repair handling

## What is validated

### Retry policy

Validated with task 5:

- retryable failures move to `failed_retryable`
- retry budget exhaustion moves to `failed_permanent`
- attempts/max_attempts behavior is real, not theoretical

### Reconcile / repair core

Validated with manual and real task flows:

- repair-from-result-file logic works
- stale `dispatching` tasks are now detected after lease expiry
- stale dispatching recovery emits `dispatch_timeout_recovered`
- reconcile can then repair from the result file and emit `task_repaired_from_result_file`

### Observability v1

Validated and available:

- SQL views:
  - `task_observability_overview`
  - `task_recent_failures`
  - `task_recent_repairs`
- read-only endpoints live now:
  - `GET /ops/observability`
  - `GET /ops/tasks/{task_id}`
  - `GET /ops/retry-queue`
- operator docs:
  - `docs/task-observability.md`
  - `docs/how-to-use-controller.md`
  - `docs/operator-runbook.md`

### Real business-task samples

Validated samples:

- task 10: operator guide update, main path success
- task 11: observability endpoint task, recovered via stale-dispatch + repair
- task 12: task investigation endpoint task, recovered via stale-dispatch + repair
- task 13: retry queue endpoint task, main path success
- task 14: operator summary endpoint task, main path success without in-task rebuild/restart

### Phase 1 Demo milestone 1: Clarify scope

Static verification for the Phase 1 demo clarify-scope milestone is now in place.

What was verified:

- `docs/phase-1-demo-scope.md` defines the Phase 1 goal, in-scope list, out-of-scope list, and the `Clarify scope` milestone output.
- `docs/phase-1-demo-scope.md` now maps each Phase 1 deliverable to a narrow evidence shape and limits downstream execution work to explicit task classes (`spec-freeze/doc-alignment`, `planning-layer implementation`, or `apply follow-up`).
- `docs/phase-1-demo-scope.md` now adds milestone success gates, explicit task-screening outcomes, a five-part intake/handoff contract, acceptance review questions, a minimum evidence bundle with stable verification-artifact paths, and explicit revision triggers so downstream execution work can be screened before implementation starts and completed without overstating evidence.
- `docs/phase-1-demo-scope.md` now also defines a canonical downstream execution-spec block that keeps scope, constraints, success criteria, task class, change surface, verification artifact, and live-apply posture explicit in one place.
- `docs/managed-system-roadmap.md` and `docs/todo.md` keep the same Phase 1 demo boundary and now treat the frozen spec as the downstream task-intake gate.
- `services/controller/app/services/project_planner.py` now derives a canonical `execution_spec` block from the clarify draft and keeps `execution_handoff` as the compact intake overlay, so downstream work inherits explicit scope, constraints, success criteria, task class, change surface, verification-artifact expectations, and live-apply posture from one persisted contract.
- `services/controller/app/main.py` exposes `/projects/{project_id}/clarify-draft` and records explicit `in_scope`, `out_of_scope`, `constraints`, `success_criteria`, `approval_boundary`, `suggested_roles`, and the derived `execution_spec` fields in the draft spec.
- `services/controller/app/main.py` keeps the plan draft aligned by including a `Clarify scope` milestone description focused on freezing the execution contract for downstream work rather than implying runtime apply.
- `services/controller/app/main.py` now specializes that frozen contract onto each materialized milestone task, so downstream task records carry a task-specific `execution_spec` plus compact `execution_handoff` instead of leaving task class, change surface, verification artifact, and live-apply posture implicit.
- `services/controller/app/services/prompt_builder.py` now injects the task-specific `execution_spec` and `execution_handoff` into the worker prompt, resolving the verification-artifact path against the actual task ID before execution starts.
- `docs/operator-runbook.md` and `docs/production-controller-architecture.md` now explain how operators and developers should read the three-layer clarify contract (top-level spec fields, canonical `execution_spec`, and compact `execution_handoff`) before materializing downstream tasks.

Current milestone-1 interpretation:

- Phase 1 clarify scope is considered satisfied when a raw project goal can be turned into a draft spec with explicit scope, constraints, success criteria, planning/apply boundary fields, and a canonical downstream `execution_spec`.
- The frozen scope is considered execution-ready only when downstream tasks can be accepted as-is, narrowed before execution, split into follow-up work, or sent for spec revision from the spec itself by checking deliverable class, allowed change surface, task-intake completeness, evidence requirements, and revision triggers.
- Downstream completion claims are considered trustworthy only when the close-out restates the same five-part contract used at intake and the task-result artifact names stable verification evidence plus the actual live-apply posture.
- The five-field intake block is now documented as a compact handoff summary layered on top of the larger frozen execution-spec contract rather than a replacement for task scope, constraints, or success criteria.
- This milestone is about scope clarity and project-shaping data, not live runtime apply or execution-kernel changes.

### Phase 1 Demo milestone 2: Implement core work

Static verification for the Phase 1 demo core-work milestone is now in place.

What was verified:

- `services/controller/app/repositories/projects.py` now persists and reads `project_role_profiles` and `task_role_assignments` instead of leaving the collaboration schema unused.
- `services/controller/app/main.py` exposes `GET/POST /projects/{project_id}/roles` and `GET /projects/{project_id}/tasks/{task_id}/roles` so the Phase 1 collaboration state is inspectable through the API.
- `services/controller/app/main.py` exposes `GET /projects/{project_id}/plans/{plan_id}/milestones` and `GET /projects/{project_id}/plans/{plan_id}/tasks` so a specific plan version's persisted milestones and materialized tasks can be inspected directly.
- `services/controller/app/main.py` now exposes `POST /projects/{project_id}/act` so controller-generated pending planning actions can be executed through a single planning-layer endpoint instead of only being read from status/board snapshots, including the generic `run_recommended` / `run_next` shortcut that resolves the current top-priority action.
- `services/controller/app/main.py` now lets `/projects/{project_id}/act` create clarify and plan revisions, carry revision `overrides`, surface lower-priority revision shortcuts in `pending_operator_actions` for already-planned projects, and route approval decisions through `approve_request` / `reject_request`.
- `services/controller/app/main.py` now includes `controller_endpoint` and `controller_payload` on controller-generated pending actions so the suggested next step can be replayed mechanically by an operator or higher-level automation.
- The latest project snapshot, status, and board surfaces now expose a structured `control_summary` record instead of leaving the planning posture as an undocumented dict blob; that summary includes the inferred current gate, blocker list, first controller-owned resolution, and revision-confirmation guard flags.
- `POST /projects/{project_id}/act` and the mirrored project event trace now expose `before_control_summary`, `after_control_summary`, and `control_transition`, including stable `transition_kind` / `transition_focus` classifiers plus blocker-code diff fields so planning-state movement can be narrated without parsing free-form text.
- `services/controller/app/main.py` now carries `suggested_roles` forward from the clarify draft into plan-draft `roles` and `role_profiles`, with milestone-level role maps and board-lane hints.
- `services/controller/app/main.py` now materializes milestone tasks with persisted task role assignments in addition to project/milestone/plan linkage and task-level agent hints.
- `services/controller/app/repositories/projects.py` and `services/controller/app/main.py` now expose the materialized task-level `execution_spec`, `execution_handoff`, and `apply_followup` contract on the plan-task and project-task read APIs so operators can inspect the frozen downstream scope directly.
- Those same task-read APIs now also expose the resolved stored `acceptance_criteria` and `collaboration_plan` JSON so operators can inspect the exact persisted planning payload, including the real `task-results/<task_id>-...` verification artifact path after placeholder resolution.
- `docs/operator-runbook.md` and `docs/production-controller-architecture.md` now explain how to read the typed `control_summary` / `control_transition` payloads, inspect the task-level execution contract on project/plan task APIs, interpret `project_event_stream_bootstrapped` plus `project_status_changed` as part of the control-loop audit trail, and use `dead_letter_count` / `dispatching_task_count` / `oldest_dispatching_updated_at` as the operator-facing dispatch-health signals on `/ops/summary`.
- `services/controller/app/main.py` restores the full project board lane ordering so `blocked`, `review`, and `apply_pending` lanes remain visible in the intended order.
- `services/controller/app/main.py` now exposes `POST /projects/{project_id}/clarify-revision`, `POST /projects/{project_id}/plan-revision`, `GET /projects/{project_id}/status`, and `GET /projects/{project_id}/materialize-guard` so revision lineage and latest-plan control state are inspectable through the API.
- `services/controller/app/main.py` now refuses first materialization of an execution-affecting plan revision unless `confirm_revision_impact=true` is supplied, returning HTTP 409 with the full guard payload otherwise.
- `services/controller/app/repositories/projects.py` now derives project `control_status` from the planning/task state and surfaces `revision_pending_confirmation` when the latest revised plan requires explicit confirmation before materialization.

Current milestone-2 interpretation:

- Phase 1 core work is considered satisfied when the controller can store and expose project/spec/plan/milestone context plus first-pass collaboration roles at both the project and task level, including direct inspection of a specific plan version's milestones and materialized tasks, revision lineage, a guard/confirmation boundary before a revised plan changes execution behavior, and a minimal controller action path for the next planning-layer step.
- Operators and follow-on automation can now stay inside the project control surface by reading `pending_operator_actions` / `recommended_operator_action`, then either replaying the provided `controller_payload` or using `run_recommended` when the top-priority action is already acceptable.
- This milestone still keeps the execution kernel unchanged; the new work stays in the project-planning layer above task execution.

### Phase 1 Demo milestone 3: Apply and verify

Static verification for the Phase 1 demo apply/verify milestone is now in place.

What was verified:

- `docs/phase-1-demo-scope.md` defines `Apply and verify` as a separate follow-up step and explicitly avoids forced runtime restarts inside the same task.
- `services/controller/app/main.py` keeps the clarify draft approval boundary and plan draft milestone wording aligned to that policy, and now carries a structured `apply_followup` contract on apply approvals plus materialized apply tasks.
- `docs/controller-apply-runbook.md` provides the operator follow-up apply command plus health/log/endpoint verification steps when controller code changes need to go live.

Current milestone-3 interpretation:

- Phase 1 is considered verified when the project/spec/plan/milestone behavior is present and the operator has a documented follow-up apply path.
- This milestone does not require rebuilding or restarting the controller during the same implementation task.

## Observed runtime latency envelope

Recent validated samples show that `/v1/responses` POST itself can remain open for several minutes before returning:

- task 15: ~227s
- task 16: ~479s
- task 17: ~264s

Implication:

- minute-level `dispatching` time is not automatically a fault
- the old 10-minute lease left too little margin
- the current 20-minute default dispatch lease is based on observed runtime behavior, but still needs continued empirical validation

## Known production-v1 boundary

Controller self-modification tasks are sensitive to live rebuild/restart behavior.

Observed pattern:

- if the task edits controller code and also rebuilds/restarts the controller during the same task, the active dispatcher turn may be interrupted
- result files may still be produced successfully
- recovery then depends on stale dispatch detection plus result-file repair

Evidence currently supporting this boundary:

- task 11 summary explicitly states that the new endpoint was verified live after rebuilding the controller container
- task 12 was recovered later, but its `/ops/tasks/{task_id}` endpoint was already live before the task reached final `done`, which strongly suggests an in-task apply/restart happened before the original dispatcher turn had cleanly finished
- tasks 14, 15, and 17 explicitly avoided in-task rebuild/restart and all completed on the main dispatch path

Mitigation already added:

- prompt builder now tells controller self-modification tasks not to rebuild/restart the controller unless explicitly required
- operator docs now treat live apply/rebuild as a separate follow-up step by default
- dispatch lease is now configurable and defaults to 20 minutes (`DISPATCH_LEASE_SECONDS=1200`) to better match observed `/v1/responses` latency
- this 20-minute default is implemented and enabled, but should still be treated as pending further empirical validation rather than fully proven closed

## Current live status notes

- `/ops/observability` is live
- `/ops/tasks/{task_id}` is live
- `/ops/retry-queue` is live
- `/ops/summary` is live
- controller self-modification changes should still be applied through a separate operator step by default; see `docs/controller-apply-runbook.md`
