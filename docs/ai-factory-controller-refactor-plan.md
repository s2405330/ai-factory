# ai-factory Controller Refactor Plan

This document maps the production architecture onto the current `ai-factory` repository.

Current controller files:

- `services/controller/app/main.py`
- `services/controller/app/planner.py`
- `services/controller/app/worker.py`
- `services/controller/app/dispatcher.py`
- `services/controller/app/db.py`
- `services/controller/app/memory_client.py`

Current implementation is a useful prototype, but it is not production-safe because it:

- assumes task-per-run semantics
- blocks waiting for OpenClaw response completion
- relies on transcript/session polling patterns that are not reliable enough
- has no durable session registry
- has no durable Discord thread event collector
- has no repair loop
- mixes orchestration, delivery, result parsing, and DB access together

---

## 1. What should change conceptually

### Current shape

- `planner.py` creates a task
- `worker.py` polls DB and executes the whole task synchronously
- `dispatcher.py` performs OpenClaw call + waits + transcript guessing
- DB layer is task-centric only

### Target shape

Controller becomes a set of cooperating services:

- task intake API
- session manager
- delivery engine
- thread collector
- artifact verifier
- reconciler
- repositories

---

## 2. Recommended target directory layout

```text
services/controller/app/
  main.py
  config.py

  api/
    cases.py
    tasks.py
    sessions.py
    health.py

  domain/
    models.py
    enums.py
    contracts.py

  repositories/
    db.py
    tasks.py
    worker_sessions.py
    deliveries.py
    thread_events.py
    artifacts.py

  services/
    planner.py
    prompt_builder.py
    session_manager.py
    delivery_engine.py
    thread_collector.py
    result_collector.py
    artifact_verifier.py
    reconcile_service.py
    memory_service.py

  integrations/
    openclaw_client.py
    discord_client.py
    filesystem_client.py

  workers/
    dispatcher_loop.py
    thread_ingest_loop.py
    reconcile_loop.py

  schemas/
    api.py
```

---

## 3. File-by-file mapping from current code

### `main.py`
Current role:
- starts FastAPI
- launches one background worker thread

Production change:
- keep FastAPI bootstrap only
- start three loops instead of one:
  - dispatch loop
  - thread ingest loop
  - reconcile loop
- move route definitions into `api/`

### `planner.py`
Current role:
- creates a single task row from a case request

Production change:
- keep planning concept
- expand into task creation + idempotency + queue metadata
- move prompt-free business planning into `services/planner.py`

### `worker.py`
Current role:
- fetches task
- builds prompt
- calls OpenClaw synchronously
- waits for result
- writes memory
- updates task

Production change:
- split completely
- responsibilities should be moved to:
  - `services/prompt_builder.py`
  - `services/delivery_engine.py`
  - `services/result_collector.py`
  - `services/artifact_verifier.py`
  - `workers/dispatcher_loop.py`

This file should not survive in its current form.

### `dispatcher.py`
Current role:
- direct `/v1/responses` calls
- session extraction
- transcript guessing
- ACP waiting logic

Production change:
- split into:
  - `integrations/openclaw_client.py`
  - `services/session_manager.py`
  - `services/delivery_engine.py`
- remove transcript-path guessing as a primary mechanism
- stop treating `.jsonl` transcript lookup as production result strategy

### `db.py`
Current role:
- contains engine and task helper SQL

Production change:
- keep engine/bootstrap in `repositories/db.py`
- split data access into repository modules
- add repositories for worker sessions, deliveries, thread events, artifacts

### `memory_client.py`
Current role:
- simple memory service wrapper

Production change:
- keep concept, move to `services/memory_service.py`
- memory writing should happen after task completion and only from normalized results

---

## 4. New production components to add

### A. `services/session_manager.py`
Responsibilities:

- ensure worker session exists for `(project, env, agent_type)`
- create new ACP session via OpenClaw when absent
- persist `session_key`
- resolve and persist Discord `thread_id`
- detect degraded sessions

Key methods:

- `ensure_worker_session(project_id, env, agent_type)`
- `create_worker_session(...)`
- `mark_session_degraded(...)`
- `replace_session(...)`

### B. `services/delivery_engine.py`
Responsibilities:

- build final task prompt from planner output
- send task into worker session with `sessions_send`
- create delivery record
- set task state to `dispatched/running`

Key methods:

- `dispatch_task(task_id)`
- `retry_delivery(task_id)`

### C. `services/thread_collector.py`
Responsibilities:

- read Discord thread messages by thread id
- normalize messages into `thread_events`
- maintain message cursor per worker session

Key methods:

- `collect_for_session(worker_session_id)`
- `collect_since_last_message(...)`

### D. `services/result_collector.py`
Responsibilities:

- parse thread events for structured result block
- map result to task completion/failure
- store canonical result text

Key methods:

- `ingest_thread_events(task_id)`
- `extract_structured_result(message_text)`

### E. `services/artifact_verifier.py`
Responsibilities:

- verify expected output files
- verify `task-results/<task_id>.json`
- optionally verify git diff and changed file list

Key methods:

- `verify_task(task_id)`
- `load_result_file(task_id)`

### F. `services/reconcile_service.py`
Responsibilities:

- inspect stale tasks and sessions
- re-run thread collection
- reconcile artifact-only completions
- close stuck deliveries

---

## 5. Database migration plan

Current schema is task-oriented only. Production schema should add at least:

### `worker_sessions`
Columns:
- id
- project_id
- env
- agent_type
- openclaw_session_key
- discord_thread_id
- discord_channel_id
- discord_guild_id
- status
- last_activity_at
- last_seen_message_id
- created_at
- updated_at

### `task_deliveries`
Columns:
- id
- task_id
- worker_session_id
- delivery_seq
- prompt_text
- prompt_hash
- openclaw_run_id
- delivery_status
- sent_at
- acked_at
- created_at

### `thread_events`
Columns:
- id
- worker_session_id
- discord_message_id
- author_id
- role
- content
- raw_json
- created_at

### `task_artifacts`
Columns:
- id
- task_id
- kind
- path
- content
- metadata
- created_at

### `session_health_events`
Columns:
- id
- worker_session_id
- old_status
- new_status
- reason
- created_at

---

## 6. Prompt contract changes needed

Current prompt in `worker.py` is too free-form for production.

Replace it with a prompt builder that always includes:

- explicit working directory
- exact task id
- exact expected artifact path(s)
- exact result file path
- structured result output contract

Example production prompt template:

```text
Work only inside:
/root/.openclaw/workspace/ai-factory

Task ID: <task_id>

Goal:
<goal>

Requirements:
- Make changes only inside the working directory.
- Run relevant verification if available.
- Write final JSON result to:
  /root/.openclaw/workspace/ai-factory/task-results/<task_id>.json
- Also print the same JSON inside:
  BEGIN_TASK_RESULT ... END_TASK_RESULT
```

---

## 7. OpenClaw integration changes

### What to stop doing

Current `dispatcher.py` does:

- wait on `/v1/responses/{id}`
- inspect Codex session store directly
- try transcript-path heuristics

This should no longer be the primary path.

### What to do instead

#### Session Manager
- use ACP session spawn to provision worker

#### Delivery Engine
- use `sessions_send` for task delivery

#### Thread Collector
- use Discord thread reads for result recovery

#### Artifact Verifier
- read workspace result files to confirm completion

Direct local Codex session JSON scraping should only remain as an optional diagnostic tool.

---

## 8. Runtime process model

Current startup starts one loop only.

Production startup should run:

### `dispatcher_loop`
- claims queued tasks
- ensures worker session
- dispatches task

### `thread_ingest_loop`
- scans active worker sessions
- pulls new thread messages
- stores thread events
- triggers result extraction

### `reconcile_loop`
- repairs stale tasks and session inconsistencies

This can be done initially in one process with three daemon threads, then split later if needed.

---

## 9. Suggested migration phases

### Phase 1 — durable control plane
Goal:
- add DB tables
- persist worker sessions and thread bindings
- stop using one-shot assumptions

Deliverables:
- `worker_sessions`
- `task_deliveries`
- `session_manager.py`
- `delivery_engine.py`

### Phase 2 — durable result plane
Goal:
- collect Discord thread messages
- parse structured result block
- verify workspace artifacts

Deliverables:
- `thread_events`
- `task_artifacts`
- `thread_collector.py`
- `result_collector.py`
- `artifact_verifier.py`

### Phase 3 — recovery and operations
Goal:
- make system resilient under restart and partial failure

Deliverables:
- `reconcile_service.py`
- `session_health_events`
- metrics/logging improvements
- session replacement policy

---

## 10. Immediate refactor priorities for this repo

If work starts now, these are the highest-value first moves:

### Priority 1
Create the new DB tables and session registry.

Without this, you do not have a production control plane.

### Priority 2
Introduce `session_manager.py` and stop treating every task like a self-contained synchronous run.

### Priority 3
Implement `thread_collector.py` and `thread_events`.

Without thread event persistence, you still have no reliable result recovery.

### Priority 4
Change prompt contract to require structured results + result file.

### Priority 5
Add reconciler.

---

## 11. What should remain from the current prototype

Useful parts worth keeping conceptually:

- task creation flow from `planner.py`
- memory integration from `memory_client.py`
- DB helper patterns from `db.py`
- prompt idea that constrains working directory

What should not remain as-is:

- synchronous `run_openclaw_and_wait()` orchestration flow
- transcript file guessing for production result capture
- single-loop `worker.py` as the whole controller

---

## 12. Final repo-specific recommendation

For `ai-factory`, the controller should evolve into:

- **DB-backed task control plane**
- **OpenClaw session delivery plane**
- **Discord thread event ingestion plane**
- **artifact verification plane**
- **repair/reconciliation plane**

That is the production-ready path for this repository.
