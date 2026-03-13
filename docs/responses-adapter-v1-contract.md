# ResponsesAdapter v1 Contract

## Purpose

Define the production-v1 contract for the current `ResponsesAdapter` path.

Current runtime path:

```text
controller
  -> /v1/responses
  -> OpenClaw main agent
  -> internal runtime/tool orchestration
  -> workspace artifacts + task result file
```

This contract is the stable boundary for v1 until a direct sessions API exists.

---

## Required task input fields

Each task dispatched through `ResponsesAdapter` must have:

- `task_id`
- `case_id`
- `description`
- `repo_subdir`
- `owner_role`

---

## Required execution constraints

The runtime prompt must require:

1. work only inside the declared workspace path
2. no changes outside the project root
3. output a structured final result block
4. write the same JSON to `task-results/<task_id>.json`

---

## Required result file

Path:

```text
/root/.openclaw/workspace/ai-factory/task-results/<task_id>.json
```

Required JSON shape:

```json
{
  "task_id": "<task_id>",
  "status": "success|failed",
  "summary": "...",
  "changed_files": ["..."],
  "artifacts": ["..."]
}
```

### Rules

- `task_id` must match the controller task id
- `status` must be `success` or `failed`
- `summary` must be non-empty
- `changed_files` must be an array
- `artifacts` must be an array

---

## Required message block

The runtime should also return the same result in-band as:

```text
BEGIN_TASK_RESULT
{...json...}
END_TASK_RESULT
```

The file result is the primary truth for v1 completion.
The in-band block is a secondary recovery signal.

---

## Completion policy

A v1 task is `done` only if:

- result file exists
- result file JSON parses
- `task_id` matches expected task
- `status == success`

A v1 task is `failed` if:

- runtime call ends non-completed, or
- result file exists with `status == failed`, or
- result file is missing after timeout

---

## Artifact policy

If `artifacts` contains file paths, controller should persist them in `task_artifacts`.

If `changed_files` contains modified files, controller should persist them as metadata for audit.

---

## Why this is the v1 truth boundary

For the current ResponsesAdapter path, direct durable run events are not guaranteed.
So the v1 trustworthy completion boundary is:

- controller task row
- result json file
- optional artifact verification

That is the current production-safe contract.
