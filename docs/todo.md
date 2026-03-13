# ai-factory Controller TODO

Last updated: 2026-03-11

> Status note: Paused by user on 2026-03-11. Keep current progress stored; do not continue active implementation until resumed.

## High priority

### 0. Phase 1 foundation for the fully managed system

Current goal:

- keep the current execution kernel
- add the project/spec/plan/milestone foundation above it
- prepare the system to evolve from task execution into managed project orchestration

Next step:

- keep downstream work inside the frozen Phase 1 task classes and change surfaces defined in `docs/phase-1-demo-scope.md`
- require downstream tasks to carry the five-part intake contract: deliverable, task class, change surface, verification artifact, and live-apply posture
- revise the frozen spec before accepting work that expands runtime/apply/control-plane scope
- split or reopen tasks instead of stretching them once they need broader scope, operator-only verification, or live apply as part of ordinary completion

Current progress:

- `005_project_foundation.sql` added projects/specs/plan versions/milestones and linked tasks to project context
- `006_collaboration_foundation.sql` adds project role profiles, task role assignments, and task-level agent hint fields
- `docs/phase-1-demo-scope.md` now defines the concrete Phase 1 demo boundary, milestone gates, task-intake checklist, screening outcomes, minimum evidence bundle, and revision triggers

### 1. Separate live-apply flow for controller self-modification tasks

Current status:

- controller code tasks can finish without rebuild/restart
- live rebuild inside the same task is a known boundary and can interrupt the active dispatcher turn
- materialized task contracts and apply-approval operator surfaces now carry a machine-readable `live_apply_split` structure so implementation/code completion and live apply are explicitly separated
- apply follow-up contracts now restate that the apply step happens after implementation completion rather than inside ordinary task completion

Next step:

- validate the new `live_apply_split` surface against real operator flows and decide whether result-file closeout should also persist the same phase split explicitly
- optionally add a more explicit controller-change/apply task template if real usage shows the generic apply-follow-up milestone is still too implicit

### 2. Investigate root cause of intermittent `dispatching` stalls

Known facts:

- tasks 11 and 12 stalled in `dispatching`
- tasks 10, 13, 14, 15, 16, and 17 completed normally
- `/v1/responses` POST itself can legitimately take multiple minutes (recent samples roughly 227s, 479s, and 264s)
- stalls are not universal, but they are real

Current status:

- `dispatch_started` now records lease metadata (`lease_owner`, `lease_expires_at`, `dispatch_lease_seconds`) so each attempt shows its expected dispatch window directly in the task timeline
- `ResponsesAdapter` / `run_openclaw_and_wait()` now emit structured `dispatch_adapter_progress` events around the adapter lifecycle:
  - `responses_post_started|completed|failed`
  - `responses_wait_started|completed|timeout`
  - `acp_wait_started|completed|timeout`
  - `adapter_completed`
- `task_dispatched` now records a compact adapter phase summary (`adapter_phase_count`, `adapter_overall_elapsed_ms`, `adapter_last_phase`)
- `dispatch_timeout_recovered` now also records the expired lease owner/timestamp that triggered recovery
- this slice improves root-cause visibility without changing dispatch control flow or retry policy

Next step:

- collect real stalled-task timelines and determine which adapter phase actually stops progressing in practice
- continue validating whether in-task live rebuild/restart is the dominant trigger for recovered controller-code tasks
- continue validating whether the new 20-minute default dispatch lease materially reduces false stale-dispatch recovery for long `/v1/responses` turns
- only consider deeper fixes after the new event trail shows whether the failure boundary is the initial POST, long `/v1/responses/{id}` wait, ACP session closure, or controller self-interruption

### 3. Clarification item events, links, and scope decisions

Current status:

- minimal clarification-item event history is now persisted in `clarification_item_events`
- controller now emits `created`, `status_changed`, `owner_changed`, `answer_recorded`, `linked`, and `unlinked` for the production clarification-item flow
- `GET /projects/{project_id}/clarification-items/{item_id}/events` exposes the per-item timeline
- minimal clarification links are now persisted in `clarification_links`
- controller now supports create, list, and delete for clarification-item links through `/projects/{project_id}/clarification-items/{item_id}/links`
- the current link vocabulary is intentionally constrained:
  - `target_type`: `risk`, `acceptance_item`, `milestone`, `task`, `scope_decision`
  - `link_type`: `blocks`, `clarifies`, `derived_from`, `affects`, `resolves`
- minimal scope decisions are now persisted in `scope_decisions`
- controller now supports create, list, get, minimal patch, and per-decision event listing for scope decisions through `/projects/{project_id}/scope-decisions`
- scope decisions validate constrained vocab in the service layer:
  - `decision_type`: `include`, `exclude`, `constraint`, `defer`, `assumption`, `sequencing`
  - `status`: `proposed`, `accepted`, `applied`, `superseded`
- minimal scope-decision timeline events are now persisted in `scope_decision_events`
- controller now emits scope-decision timeline events for:
  - `created` when a decision is created through the common creation path
  - `status_changed` when patch changes decision status
  - `updated` when patch changes `summary` and/or `payload_json`
- `GET /projects/{project_id}/scope-decisions/{decision_id}/events` exposes the per-decision timeline
- when a scope decision is created from a clarification item, the controller validates the item belongs to the same project and auto-creates a clarification link to the new `scope_decision` target
- answering a clarification item can now also create a small batch of derived scope decisions in the same transaction through `/projects/{project_id}/clarification-items/{item_id}/answer`
- derived decisions default `created_by` to the answer actor, default `source_clarification_item_id` to the answered clarification item unless explicitly set to `null`, and preserve the existing auto-link semantics when sourced from that item
- materialization now carries compact read-only scope-decision context into `materialization_guard`, materialized task `execution_spec`, and task `collaboration_plan` so downstream execution can see active scope guidance without blocking task creation
- materialized task metadata now also carries task-facing scope-decision summaries/notes in `execution_spec`, `execution_handoff`, and `apply_followup` so execution/apply readers can see the current decision boundary without introducing hard enforcement
- `services/controller/app/services/scope_decision_effects.py` now provides a shared evaluator that maps active scope decisions into structured `scope_decision_effects` payloads with `informational`, `soft_warning`, and apply-focused `confirmation_required` levels, effect codes, summaries, and matching decision records
- Slice 1 attachment is now live on `materialization_guard`, materialized task `execution_spec`, task `execution_handoff`, materialized/stored `apply_followup`, and dispatcher preflight task events (`scope_decision_preflight_evaluated`) without changing control flow or approvals
- Slice 2 soft-warning surfacing is now live on operator/runtime-facing reads: `materialization_guard.scope_warnings`, task/read-model `scope_warnings`, control-summary warning summaries, recommended/pending action warning blocks, and worker prompt preflight warning text
- Slice 3 narrow approval-backed confirmation is now live for apply work: apply-phase `exclude` / `defer` / `sequencing` effects escalate to `confirmation_required`, materialization reuses the existing `kind: "apply"` approval path for those cases, and the existing pending-approval hold keeps the task out of dispatch
- apply approval/detail surfaces now carry the scope-conflict explanation through `apply_followup` metadata and approval detail text instead of introducing a new standalone scope gate
- the next-phase enforcement progression is now captured in `docs/scope-decision-enforcement-design.md`

Next step:

- if operator usage proves valuable, extend the same approval-backed pattern to selected non-apply checkpoints before considering any broader execution-time gating
- keep hard blocking/refusal in materialization, dispatcher/runtime, and apply explicitly deferred until the warning + confirmation-required layers are proven in practice
- explicitly defer dispatch-time refusal, prompt-level refusal language, bulk decision editing from the answer response, cross-item derived decision sourcing, richer derived-decision validation, automatic DAG/dependency rewriting, and richer scope-decision event taxonomy/payloads until real operator use justifies them
- only widen the event schema/taxonomy, link vocabulary, or scope-decision enforcement surface after concrete operator or planner needs show up

## Medium priority

### 4. Dead-letter/operator semantics

Current status:

- `failed_permanent` is real and validated
- `GET /ops/dead-letter` now exposes the current production-v1 dead-letter bucket as a read-only operator entrypoint
- `docs/dead-letter-runbook.md` now documents current inspection and recommended handling policy

Next step:

- decide whether dead-letter remains a concept layered on `failed_permanent` or becomes its own richer operator-facing queue/view
- formalize replay/reset/escalation handling beyond the current runbook guidance

### 5. Improve observability beyond v1

Current status:

- views, read-only endpoints, and basic structured logs are in place

Next step:

- add more structured dispatcher timing/latency logging
- expose counts and health in a cleaner operator summary
- consider debug endpoints or metrics for long-running dispatches

### 6. Formalize operator runbooks

Current status:

- `docs/operator-runbook.md` now exists as the production-v1 index
- supporting runbooks now exist for:
  - task observability
  - dead-letter review
  - controller change apply/rebuild
- `docs/quick-triage-checklist.md` now provides a single-page triage flow for stuck dispatching, retry queue, repair, and dead-letter cases

Next step:

- continue tightening examples as new runtime edge cases are discovered

## Lower priority

### 7. Expand real business-task coverage

Examples:

- non-observability controller features
- more repository-level code changes
- API additions outside the operator/debug path

### 8. Replace ad hoc migrations with a formal migration workflow

Current status:

- a minimal `schema_migrations` ledger now exists
- `init_db.py` now skips already-applied SQL files by filename
- `docs/migration-workflow.md` documents the current process

Next step:

- add stronger guarantees such as checksums and richer metadata
- consider a more formal migration framework if schema complexity continues to grow

### 9. Clean up old prototype files

Current status:

- `services/controller/app/LEGACY.md` now marks the old prototype modules as non-active paths
- the legacy files themselves now carry explicit legacy warnings at file header level
- the legacy files are still present, but no longer undocumented

Current progress:

- `app/worker.py` has been reduced to a stub and its historical implementation moved to `app/legacy/worker.py`
- `app/db.py` has been reduced to a stub and its historical implementation moved to `app/legacy/db.py`
- `app/dispatcher.py` is intentionally retained as the current shared helper module for production-v1

Next step:

- no urgent change needed for `app/dispatcher.py`; keep it as a shared helper unless a future refactor creates a clearly better module boundary
