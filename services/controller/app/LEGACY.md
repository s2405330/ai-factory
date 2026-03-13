# Legacy Module Notes

These files are legacy/prototype artifacts and are **not** the current production-v1 controller path:

- `app/worker.py` (now a stub; legacy implementation moved to `app/legacy/worker.py`)
- `app/db.py` (now a stub; legacy implementation moved to `app/legacy/db.py`)
- `app/dispatcher.py` (current shared helper module; intentionally retained in-place for production-v1)

## Current production-v1 path

The active runtime path is centered on:

- `app/main.py`
- `app/workers/dispatcher_loop.py`
- `app/workers/reconcile_loop.py`
- `app/workers/thread_ingest_loop.py`
- `app/repositories/`
- `app/services/runtime_adapter.py`
- `app/services/responses_adapter.py`

## Why these legacy files still exist

They were part of earlier prototype flows before the controller was refactored toward:

```text
RuntimeAdapter -> ResponsesAdapter -> OpenClaw /v1/responses
```

They are kept temporarily for reference only.

## Operator / developer guidance

- Do not treat the legacy files as the source of truth for current runtime behavior.
- Do not use them as the basis for new production features.
- Prefer updating current worker/repository/service modules instead.

## Future cleanup

Long-term options:

1. delete the legacy files once no longer needed
2. move them under an explicit `legacy/` directory
3. keep only minimal historical notes and remove executable code

Until then, this file is the canonical warning that those modules are not the active controller path.
