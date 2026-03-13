# Managed System Roadmap

Goal:

Turn the current production-v1 controller from a durable task-execution kernel into a fully managed system that can:

1. accept a vague high-level request
2. clarify it through multiple turns
3. produce a structured plan
4. decompose that plan into many tasks
5. manage the work through a kanban/project control layer
6. let OpenClaw plan which sub-agents/roles should collaborate on the work
7. execute implementation tasks with Codex as the default coding executor for code-writing phases
8. apply, verify, and summarize delivery

## Architectural principle

Keep the current execution kernel:

- task runtime
- retry / repair / dead-letter
- result-file contract
- observability / operator endpoints
- Postgres durability

Build new layers above it instead of replacing it.

## Layered target system

### Layer 0 — Execution Kernel (already exists)

Current production-v1 path:

```text
controller -> RuntimeAdapter -> ResponsesAdapter -> OpenClaw /v1/responses
```

### Layer 1 — Intake / Clarification

Purpose:

- convert vague user goals into structured specs
- collect constraints, success criteria, and approval boundaries

Useful open-source reference patterns:

- LangGraph (stateful clarification / planning flow concepts)
- Plane / OpenProject (issue/spec modeling ideas)

### Layer 2 — Planning / Decomposition

Purpose:

- create project plans, milestones, and task DAGs
- decide which sub-agents/roles should collaborate on each phase of work
- generate plan versions instead of one-shot static task lists

Useful reference patterns:

- Plane / OpenProject (project + milestone + board semantics)
- LangGraph (planner/refine/approve flow concepts)

### Layer 3 — Kanban / Control Plane

Purpose:

- manage project state beyond execution-only task states
- expose project, milestone, backlog, blocked, review, and apply queues
- let OpenClaw pull work from kanban and assign the right executor/reviewer/tester roles

Useful reference patterns:

- Plane
- OpenProject
- Taiga

### Layer 4 — Durable Workflow / Governance

Purpose:

- approval gates
- long-running project progression
- restart-safe orchestration
- controlled autonomy policy

Useful reference patterns:

- Temporal (durable execution concepts)
- Prefect / Dagster (workflow observability ideas)

### Layer 5 — Apply / Delivery / Acceptance

Purpose:

- separate code completion from live apply
- automate verification and acceptance reporting

Useful reference patterns:

- Argo CD / Flux (GitOps delivery concepts)
- Backstage (operator/developer portal concepts)
- Atlantis (infra apply workflow concepts)

## Execution-layer policy

OpenClaw should act as the orchestration brain:

- clarify
- plan
- decide which sub-agents should collaborate
- pull the next work items from kanban/control-plane state
- hand coding-heavy implementation phases to Codex by default

Default role posture:

- OpenClaw: planner / orchestrator / kanban manager
- Codex: coding executor for implementation-heavy tasks
- future optional roles: reviewer, tester, deploy/apply operator

This roadmap assumes the current execution kernel continues using the existing OpenClaw-integrated runtime path while higher-level project orchestration is added above it.

## 3-phase implementation plan

### Phase 1 — Now

Build the project/spec/plan foundation:

- project data model
- spec version model
- plan version model
- milestone model
- agent-role / collaboration planning model
- link tasks to projects and milestones
- keep execution kernel unchanged

Phase 1 demo scope:

- explicitly clarify in-scope vs out-of-scope boundaries for the demo and use them as the intake gate for downstream execution work
- generate draft specs and plans with milestone descriptions, not just title placeholders
- materialize milestone-linked tasks with first-pass role hints
- require each downstream task to name its deliverable, allowed change surface, verification mode, and apply boundary before execution starts
- treat the frozen spec as the completion/evidence contract too, so tasks either finish with repository evidence plus truthful result artifacts or get split/reopened explicitly
- defer kanban, approval workflow, and live apply automation to later phases

Reference:

- `docs/phase-1-demo-scope.md`

Execution work should stay inside the frozen Phase 1 boundary unless a task hits one of the explicit revision triggers defined in `docs/phase-1-demo-scope.md`.

Current progress in Phase 1 now includes:

- `projects`
- `project_specs`
- `project_plan_versions`
- `milestones`
- `project_role_profiles`
- `task_role_assignments`
- task-level agent hints such as `orchestrator_agent`, `executor_agent`, `reviewer_agent`, and `tester_agent`

### Phase 2 — Next

Build the managed planning layer:

- clarification loop
- planner loop
- task DAG generation
- kanban/control-plane APIs
- approval gate model

### Phase 3 — Later

Build the fully managed delivery layer:

- apply workflows
- verification workflows
- acceptance summaries
- richer autonomy policy
- possibly a dedicated UI/control plane
