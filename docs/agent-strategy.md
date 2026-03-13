# Agent Strategy (Phase 1)

This document defines the default role split for the early managed-system architecture.

## Principle

OpenClaw is the orchestration brain.
Codex is the default coding executor.

Do not overload Codex with planning/control-plane responsibility that should remain with OpenClaw.

## Default roles

### OpenClaw

Primary responsibility:

- clarify vague requests
- produce and refine plans
- decide which roles/sub-agents should collaborate
- manage kanban/control-plane state
- decide when to create execution tasks
- decide when human approval is required
- coordinate apply/verify follow-up steps

OpenClaw should behave like:

- planner
- orchestrator
- project manager / control-plane agent

### Codex

Primary responsibility:

- implement coding-heavy tasks
- modify code and docs
- perform implementation-focused verification
- return structured result contracts

Codex should behave like:

- coding executor
- implementation specialist

## Current production-v1 default

Until richer role routing exists, use this default rule:

- controller / planning / task decomposition decisions stay with OpenClaw
- implementation-heavy tasks default to Codex

## Future optional roles

### Reviewer / Architect

Recommended next role after Codex.

Use for:

- design review
- architecture feedback
- challenging plans before expensive execution
- reviewing high-risk or broad refactors

### Tester / Verifier

Use for:

- focused verification
- regression checks
- acceptance testing support

### Apply / Delivery Operator

Use for:

- deployment/apply steps
- environment-specific verification
- post-change operational checks

## Rollout policy

### Phase 1

Use:

- OpenClaw = planner/orchestrator
- Codex = default coding executor

### Phase 2

Add:

- reviewer role
- tester role
- explicit task role assignment logic

### Phase 3

Add:

- richer sub-agent collaboration selection
- policy-based role routing
- approval-aware delivery/apply roles

## Why this policy

This keeps the architecture simple while the project/spec/plan foundation is still being built.

It avoids:

- too many coding agents too early
- blurred ownership between planning and implementation
- unnecessary orchestration complexity before the control plane is ready
