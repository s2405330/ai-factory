# Phase 1 Demo Scope

Last updated: 2026-03-10

## Frozen Execution Spec

Status: Frozen for execution planning as of 2026-03-10.

This document supersedes the earlier draft-spec wording and defines the execution-ready Phase 1 boundary for the current managed-system slice.

### Source Of Truth

Primary execution-spec file:

- `docs/phase-1-demo-scope.md`

Alignment references that must stay consistent with this frozen spec:

- `docs/managed-system-roadmap.md`
- `docs/validation-status.md`
- `services/controller/app/services/project_planner.py`

### Freeze Intent

This frozen spec is meant to be used as an execution gate, not just background context.

Downstream work should be screened against this document before implementation starts, during task execution, and again before a task is marked complete. If a proposed task cannot be framed, verified, and completed using the rules below, the task should be narrowed, split, or sent back for spec revision instead of being allowed to drift.

### Raw Goal

Turn the current production-v1 controller into the smallest credible managed-system demo by adding project/spec/plan context above the task layer without changing the production-v1 execution kernel.

### Clarified Goal

Define a narrow Phase 1 demo that proves the controller can hold project context above the task layer while keeping live apply and broader orchestration concerns out of the initial implementation slice.

The Phase 1 demo proves the controller can hold:

- project record
- draft spec
- draft plan
- milestone records
- milestone-linked tasks
- first-pass role hints for orchestrator/executor collaboration

### Execution Deliverables

- Project creation with a stored raw goal.
- A persisted clarify-draft spec with explicit scope, constraints, success criteria, approval boundary, suggested roles, and execution handoff guidance for downstream tasks: task class, change surface, verification artifact expectations, and live-apply posture.
- A persisted plan draft with milestone descriptions that map the work into `Clarify scope`, `Implement core work`, and `Apply and verify`.
- Materialized milestone-linked tasks that retain project, plan-version, milestone, and role-assignment context.
- Supporting documentation that makes the Phase 1 boundary understandable without implying a live apply has already happened.
- Task-result artifacts that show what was verified for Phase 1 work without overstating live runtime validation.

### Deliverable-To-Evidence Map

Each Phase 1 deliverable should have a narrow evidence shape so downstream tasks do not over-claim completion:

- Project creation:
  - evidence: source-level inspection or static verification showing raw-goal persistence and project snapshot readback
- Clarify-draft spec:
  - evidence: source-level inspection or static verification showing explicit clarified goal, scope lists, constraints, success criteria, approval boundary, suggested roles, and execution handoff guidance for downstream work
- Plan draft:
  - evidence: source-level inspection or static verification showing milestone descriptions, role context, and separate `Apply and verify` handling
- Materialized milestone tasks:
  - evidence: source-level inspection or static verification showing durable project/plan/milestone linkage plus role-assignment carry-forward
- Supporting documentation:
  - evidence: docs/runbook text that matches code behavior and does not imply unperformed live apply
- Task-result artifacts:
  - evidence: task-result JSON and optional verification note that accurately describe repository changes and verification mode

### Milestone Success Gates

Each baseline Phase 1 milestone now has an explicit exit gate so downstream work can tell whether it is clarifying scope, implementing planning-layer behavior, or performing a separate apply step:

- `Clarify scope`:
  - gate: the frozen spec explicitly names in-scope work, out-of-scope work, constraints, success criteria, approval boundary, allowed task classes, task-intake expectations, and spec-revision triggers
- `Implement core work`:
  - gate: planning-layer repository/schema/API behavior can carry project/spec/plan/milestone/role context forward without changing the execution kernel contract
- `Apply and verify`:
  - gate: any live rebuild/restart/deploy step remains explicitly separate, approval-bearing, and paired with exact post-apply verification notes

### In Scope

- Create a project with a raw goal.
- Generate a draft clarification spec that captures:
  - clarified goal
  - in-scope boundaries
  - out-of-scope boundaries
  - constraints
  - success criteria
  - approval boundary
  - suggested roles
- Generate a draft plan with milestone descriptions.
- Materialize milestone tasks that stay linked to the project, plan version, and milestone.
- Persist and expose first-pass collaboration roles at the project, milestone, and task level when relevant to planning work.
- Keep OpenClaw as the planner/orchestrator and Codex as the default coding executor.
- Keep live apply/rebuild as a separate follow-up step for controller self-modification work unless explicitly requested.

### Out of Scope

- A multi-turn automated clarification loop.
- A full kanban or control-plane API surface.
- DAG scheduling, dependency-aware orchestration, or approval gate automation.
- Automatic runtime apply/rebuild during the same implementation task.
- A dedicated UI for project control.
- Replacing the current execution kernel with a new dispatch or runtime architecture.

### Constraints

- Keep the current production-v1 execution kernel unchanged.
- Limit Phase 1 to the project/spec/plan/milestone layer above task execution.
- Treat controller live apply/rebuild as a separate follow-up operator step unless a task explicitly requires it.
- Preserve OpenClaw as the planner/orchestrator and Codex as the default coding executor for implementation-heavy tasks.
- Prefer static verification and source-level evidence inside implementation tasks; live runtime apply belongs to a separate follow-up unless explicitly requested.
- Do not let Phase 1 work silently depend on deferred roadmap items such as richer approvals, DAG orchestration, or UI control surfaces.

### Assumptions

- The existing production-v1 execution kernel remains the durable foundation for task dispatch, retries, repair, and result-file handling.
- The current OpenClaw integration path remains `controller -> RuntimeAdapter -> ResponsesAdapter -> /v1/responses`.
- Phase 1 execution work can be considered complete through repository changes, documentation, and static verification without rebuilding or restarting the controller in the same task.
- Clarify-draft and plan-draft generation remain single-pass helpers, not a human-in-the-loop clarification workflow.

### Scope Lock Rules

A task is inside the frozen Phase 1 boundary only if it directly improves one or more of these areas:

- project/spec/plan/milestone persistence
- draft-spec clarity and plan-draft structure
- role-aware planning or milestone/task linkage
- operator/developer documentation needed to explain the above behavior
- static verification artifacts for the above behavior

A task leaves the frozen Phase 1 boundary and should trigger a spec revision or follow-up proposal if it requires any of the following:

- redesigning dispatch, retry, repair, or result-contract behavior in the execution kernel
- automatic live apply, rebuild, restart, or deployment as part of normal implementation completion
- a new autonomous clarification loop, planner loop, DAG layer, or approval automation layer
- a dedicated operator UI or broader control-plane surface beyond the minimal project/spec/plan APIs
- changing the default orchestrator/executor relationship without explicit approval

### Allowed Change Surface

Execution work under this frozen spec may safely change only the following surfaces unless the spec is revised first:

- SQL schema and persistence needed for projects, specs, plans, milestones, and role metadata
- controller planning-layer APIs, models, and repository behavior needed to create, store, read, and materialize that project context
- planner/template logic that improves draft-spec clarity, milestone descriptions, or role-aware task materialization without changing the execution kernel contract
- documentation and task-result artifacts that explain or verify the above behavior

Changes outside those surfaces should be treated as outside the frozen execution boundary by default.

### Allowed Task Classes

Downstream execution work should fit into one of these task classes:

- `spec-freeze/doc-alignment`
  - purpose: tighten wording, examples, runbooks, validation notes, or static verification artifacts for the frozen Phase 1 boundary
- `planning-layer implementation`
  - purpose: add or refine schema, repository, API, or planner behavior for projects, specs, plans, milestones, or role metadata
- `apply follow-up`
  - purpose: perform a separately approved rebuild/restart/deploy step and record post-apply verification

If a task cannot be honestly described as one of those classes, it should be treated as out of scope until the spec is revised.

### Task Screening Outcomes

When a downstream task is checked against this frozen spec, the expected decision should be one of only four outcomes:

- `accept as-is`
  - use when the task fits an allowed task class, stays inside the allowed change surface, names its verification mode, and keeps live apply either excluded or explicitly split out
- `narrow/clarify before execution`
  - use when the task is probably in scope but does not yet name the exact deliverable, milestone gate, change surface, evidence shape, or apply boundary clearly enough to execute safely
- `split into implementation + follow-up`
  - use when the repository change is in scope but live apply, destructive verification, or operator-only work should happen later as a separate approval-bearing step
- `reopen/revise spec first`
  - use when the task would expand Phase 1 beyond the current execution-kernel-preserving planning layer or would require a new deliverable, change surface, or autonomy expectation

These four outcomes are the intended enforcement mechanism for keeping this spec frozen while still allowing normal execution work to continue.

### Task Intake Checklist

Before accepting a downstream execution task under this frozen spec, the task statement should make all of the following explicit:

- the Phase 1 deliverable, milestone gate, or invariant it intends to change
- the allowed task class it belongs to
- the allowed change-surface area it will touch
- the verification evidence it will produce before claiming completion
- whether live apply is excluded from the task or intentionally split into a later approval-bearing follow-up

If any of those items is missing, contradictory, or only implied, the task should be clarified, narrowed, or rejected before execution starts.

### Task Statement Contract

Every accepted Phase 1 execution task should be able to state the following in one short intake block before work begins:

- deliverable or invariant being changed
- allowed task class
- allowed change-surface area
- planned verification mode and evidence artifact
- live-apply posture: excluded, deferred follow-up, or explicitly requested

If a task cannot state those five items plainly, it is not execution-ready under this frozen spec.

The preferred wording is an explicit five-field intake block using these labels:

- `deliverable`
- `task_class`
- `change_surface`
- `verification_artifact`
- `live_apply_posture`

Tasks may add more context, but they should not omit or rename those five fields in a way that weakens screening.

### Canonical Downstream Execution Spec

To keep downstream work mechanically scoped, every accepted Phase 1 task should be traceable back to one canonical execution-spec block with these exact fields:

- `scope`
- `constraints`
- `success_criteria`
- `task_class`
- `change_surface`
- `verification_artifact`
- `live_apply_posture`

Expected interpretation:

- `scope`:
  - the exact in-scope repository behavior or documentation boundary being changed, plus any closely related out-of-scope exclusions that keep the task narrow
- `constraints`:
  - the non-negotiable execution rules that still apply while doing the work, especially execution-kernel preservation and the separate live-apply boundary
- `success_criteria`:
  - the concrete conditions that must be true before the task can be called complete
- `task_class`:
  - one of the allowed task classes defined in this frozen spec
- `change_surface`:
  - the exact allowed repository surfaces being touched
- `verification_artifact`:
  - the stable artifact path or source-level inspection record that will hold the completion evidence
- `live_apply_posture`:
  - whether live apply is excluded, deferred to follow-up, or explicitly requested

The five-field intake block remains the shortest required task statement, but it should now be treated as a compact handoff summary of this larger execution-spec block rather than a replacement for scope, constraints, or success criteria.

### Execution Boundaries

- Execution work under this spec may change schema, repository, API, and planning-layer behavior needed to support projects, specs, plans, milestones, and role metadata.
- Execution work under this spec must not replace or redesign the current dispatch/retry/repair kernel.
- Execution work under this spec must not require a multi-turn planner, a dedicated UI, or autonomous live deployment behavior.
- If a task modifies controller runtime code, the default completion condition is code plus result-file completion, not live apply.
- The baseline milestone narrative remains `Clarify scope`, `Implement core work`, and `Apply and verify`; docs/runbook work may appear as supporting execution work, but it must not blur the separate apply boundary.

### Entry Criteria

Execution work should start only when all of the following are true:

- the task can be traced back to one of the in-scope Phase 1 deliverables
- the intended repository changes fit inside the allowed change surface
- success can be shown through repository state plus non-destructive verification
- any live apply, rebuild, restart, or environment mutation has been explicitly split into a later approval-bearing step if it is needed at all

### Spec Revision Triggers

Revise this frozen spec before execution if a proposed task would do any of the following:

- add a new deliverable or milestone expectation that is not already covered by the current Phase 1 narrative
- expand the allowed change surface into dispatch, retry, repair, result-contract, or other execution-kernel behavior
- make live apply, rebuild, restart, or deployment part of normal implementation completion rather than a separate follow-up
- require multi-turn clarification, approval automation, DAG scheduling, dedicated UI/control-plane work, or other deferred dependencies
- change the default role posture so OpenClaw is no longer the planner/orchestrator or Codex is no longer the default implementation executor
- require completion evidence that cannot be represented honestly as repository state, static verification, or an explicitly separate apply artifact

### Execution Invariants

The following statements should remain true throughout Phase 1 execution work:

- Project planning data lives above the existing task-execution kernel rather than replacing it.
- Clarify-draft output stays explicit about in-scope, out-of-scope, constraints, success criteria, and approval boundary fields.
- Plan drafts remain milestone-oriented and readable by humans, not just placeholder titles.
- Materialized tasks keep durable linkage back to project, plan, and milestone context.
- Any live rebuild/restart/apply action is treated as a separately controlled operator step unless a task explicitly says otherwise.
- Verification claims should match the evidence actually produced; static checks must not be described as live runtime validation.

### Deferred Dependencies

The following items may inform later phases, but execution work under this frozen spec must not require them in order to be considered complete:

- interactive clarification turns
- approval gate automation
- DAG/dependency scheduling
- kanban/control-plane expansion beyond the minimal planning APIs
- dedicated UI work
- automatic apply/deploy orchestration

### Success Criteria

- A project snapshot shows project, latest spec, latest plan, and milestones.
- The clarify draft/spec explicitly states what the demo does and does not cover.
- Planner-generated clarify drafts seed the downstream execution handoff with explicit task class, change surface, verification-artifact, and live-apply guidance instead of leaving those expectations implicit.
- The plan draft includes milestone descriptions instead of title-only placeholders.
- Materialized tasks retain project/milestone/plan linkage and agent-role hints.
- Execution-facing docs make it clear that `Apply and verify` is a separate controlled step rather than an implicit part of implementation.
- Execution tasks can complete with repository changes plus static verification evidence without forcing an in-task controller rebuild or restart.
- Downstream tasks can be accepted, rejected, or sent for spec revision by checking task class, change surface, task-intake completeness, and the explicit revision triggers in this document.

### Acceptance Evidence

- Source-level inspection shows the controller can persist and read project/spec/plan/milestone state.
- Source-level inspection shows clarify-draft output includes scope, constraints, success criteria, approval boundary, and suggested-role fields.
- Source-level inspection shows plan drafts and materialized tasks carry milestone and role context forward.
- Source-level inspection shows the frozen spec itself now contains milestone success gates, a task-intake checklist, and explicit revision triggers that can screen downstream work before implementation begins.
- Documentation states that live apply remains separate from ordinary implementation completion.
- Task results record verification artifacts for Phase 1 planning work without claiming a live apply occurred unless one was explicitly requested and performed.

### Deliverable Completion Rules

Each execution task should finish by satisfying the completion rule for the deliverable it changed:

- clarify-draft/spec work:
  - completion rule: the resulting wording reduces ambiguity about scope, constraints, success criteria, or approval boundary, and the change is reflected in the frozen spec or aligned planning-layer output
- plan-draft/milestone work:
  - completion rule: milestone descriptions and role context remain readable, explicit, and consistent with the frozen Phase 1 boundary
- planning-layer implementation work:
  - completion rule: source changes stay above the execution kernel and can be verified without implying a live apply
- docs/runbook work:
  - completion rule: documentation matches repository behavior and clearly separates implementation completion from live apply follow-up
- apply follow-up work:
  - completion rule: the separately approved live step and the exact post-apply verification performed are both recorded explicitly

### Execution Handoff Contract

Every downstream execution task that claims to implement this frozen spec should state all of the following up front:

- which Phase 1 deliverable or invariant it is changing
- which allowed task class it belongs to
- which allowed change-surface area it is touching
- what static verification or source evidence will be produced before the task is considered complete, including the artifact path when one will be written
- whether live apply is not required, or has been explicitly split into a later approval-bearing follow-up

If a task cannot describe itself using those five points, it should be treated as outside the frozen execution boundary until the spec is revised.

At close-out, the task should restate the same contract with actual outcomes:

- the deliverable or invariant that was changed
- the task class actually executed
- the change-surface area actually touched
- the artifact path or source-level verification actually produced
- the live-apply posture actually used

If the close-out contract differs materially from the intake contract, the task should be narrowed, split, or reopened instead of silently accepted as complete.

The expected mapping between the canonical execution-spec block and the compact task handoff is:

- `scope`:
  - represented by the named deliverable or invariant being changed, plus the surrounding in-scope and out-of-scope boundary in this frozen spec
- `constraints`:
  - inherited from this document's constraints and execution invariants unless the task narrows them further
- `success_criteria`:
  - inherited from this document and any tighter task-local completion rules stated at intake
- `task_class`:
  - restated directly in the task handoff
- `change_surface`:
  - restated directly in the task handoff
- `verification_artifact`:
  - restated directly in the task handoff
- `live_apply_posture`:
  - restated directly in the task handoff

### Verification Mode

Default verification mode for work under this spec:

- source inspection
- targeted static checks
- task-result artifacts that record what was verified

Live apply, runtime restart, or post-deploy endpoint verification is optional follow-up work, not part of ordinary completion, unless a task explicitly requires it.

### Minimum Evidence Bundle

Unless a task explicitly requires a separately approved live apply, the minimum evidence bundle for completion under this frozen spec is:

- repository changes that match the claimed deliverable
- a static verification note under `task-results/` or an equivalent source-level inspection artifact with a stable path
- a task-result JSON that records the task id, honest summary, changed files, and artifact paths
- explicit wording about whether live apply was deferred or actually performed

Anything weaker should be treated as partial planning or documentation progress, not full implementation completion.

### Acceptance Review Questions

Before marking a Phase 1 execution task complete, the reviewer or operator should be able to answer `yes` to all of the following:

- did the task stay inside one allowed task class and the declared change surface
- does the recorded evidence match the deliverable or invariant that the task claims to have changed
- does the verification artifact or source-level inspection have a stable path that can be checked later
- does the task-result JSON name the changed files and artifact paths truthfully
- does the completion summary state whether live apply was deferred, explicitly performed, or split into follow-up work

Any `no` answer should push the task into `narrow/clarify before execution`, `split into implementation + follow-up`, or `reopen/revise spec first` rather than letting completion language drift.

### Evidence That Is Not Sufficient

The following do not count as enough evidence, by themselves, to claim completion under this frozen spec:

- roadmap or TODO wording without matching source or repository changes
- docs-only edits that claim controller behavior not reflected in code or static verification artifacts
- task-result summaries that imply runtime apply, rebuild, restart, or endpoint verification when those actions were not actually performed
- broad manual assertions such as "Phase 1 is done" without naming the specific deliverable, invariant, or acceptance evidence that was satisfied
- implementation tasks that silently rely on deferred items such as approval automation, DAG scheduling, or UI work

When only this weaker evidence is available, the task should be recorded as partial clarification, documentation support, or follow-up planning work rather than completed implementation.

### Task-Level Completion Contract

For execution work performed under this frozen spec, a task is normally considered complete when all of the following are true:

- the scoped repository changes are present
- a relevant static verification step or source-level inspection artifact has been recorded
- the task result JSON has been written with accurate changed-file and artifact paths
- the completion summary names the deliverable or invariant satisfied and states whether live apply was deferred or explicitly performed
- the summary describes the repository state honestly and does not imply a live apply unless one actually happened

If a task truly requires live runtime apply or post-deploy validation, that requirement must be called out explicitly as a separate approval-bearing follow-up rather than assumed by default.

### Reopen Decision Rule

Do not keep stretching an in-flight task once a reopen trigger is hit.

If the work now requires a new deliverable, a broader change surface, a live apply as part of ordinary completion, or a dependency on deferred roadmap items, stop treating it as a normal Phase 1 execution task and move it into either:

- a narrowed follow-up that fits the current frozen boundary, or
- a spec-revision task that updates this document first

This rule exists to prevent "almost still in scope" work from silently changing the meaning of Phase 1.

### Split-The-Task Triggers

Execution work should be split into a separate follow-up task instead of stretched into the current one when any of the following becomes true:

- the change now requires a live rebuild, restart, deployment, or environment mutation to be considered complete
- the implementation needs a new schema/API/planner surface that is outside the allowed change surface
- verification would need destructive or operator-only actions that were not part of the original task framing
- the work starts depending on deferred roadmap items instead of the current Phase 1 foundation

Splitting the task is the default safety mechanism for keeping this spec frozen while still allowing follow-up execution work to proceed cleanly.

### Exit Criteria

The Phase 1 draft specification is considered frozen enough for downstream execution when:

- no remaining ambiguity exists about what is in scope versus deferred
- the allowed change surface is clear enough to reject out-of-scope implementation requests
- success can be evaluated from repository state and recorded artifacts without relying on implied live apply
- the planner milestone wording still maps cleanly to this document's boundary
- downstream tasks can be classified as `spec-freeze/doc-alignment`, `planning-layer implementation`, or `apply follow-up` without inventing new scope language

### Approval Boundary

Scope clarification, draft planning, and task materialization can proceed without a live controller apply. Any deployment, rebuild, restart, or other live-environment apply action remains a separate follow-up step that requires explicit approval.

### Suggested Roles

- Orchestrator: OpenClaw
- Executor: Codex
- Reviewer: optional later-phase role, not required for the Phase 1 demo boundary
- Tester: optional follow-up verification role, mainly relevant for apply/verify work

### Explicit Non-Goals

- Proving end-to-end live deployment inside the same task that implements controller changes.
- Replacing OpenClaw as orchestrator or Codex as the default implementation executor.
- Delivering approval automation, dependency scheduling, or a full operator control plane in Phase 1.
- Treating docs-only evidence as proof that live runtime changes have already been applied.

### Change-Control Triggers

The frozen spec should be revised before more work proceeds if any planned task would require:

- changing the current execution-kernel contract
- collapsing implementation and live-apply work into one default step
- expanding Phase 1 into interactive clarification, approval automation, DAG orchestration, or UI control-plane work
- changing the default agent-role strategy in a way that affects orchestration ownership or execution expectations

## Demo Milestones

### 1. Clarify scope

Expected output:

- a draft spec that turns the raw goal into a scoped Phase 1 proposal
- explicit in-scope and out-of-scope lists
- clear approval boundary for planning versus live apply

### 2. Implement core work

Expected output:

- the minimal schema/API behavior needed to store project/spec/plan/milestone context
- role-aware plan drafts and materialized milestone tasks

### 3. Apply and verify

Expected output:

- documentation or a follow-up operator step for live apply when needed
- verification of the Phase 1 behavior without forcing runtime restarts inside the same task

## Open Questions And Risks

- The controller planning layer is intentionally ahead of the current live-apply automation story; operators still need the separate runbook for rebuild/restart follow-up.
- Long-running `/v1/responses` turns and controller self-modification tasks remain an operational risk area, even though the Phase 1 planning scope does not depend on solving that problem inside the same task.
- The clarify-draft helper is deterministic and template-driven; richer interactive clarification is deferred to a later phase.
- Board semantics, approval workflow richness, and dependency-aware execution are still roadmap items, so Phase 1 execution work should avoid quietly depending on them.

## Notes

This is intentionally narrower than the long-term managed-system roadmap. Phase 1 proves the project/spec/plan foundation, not the entire managed orchestration stack.
