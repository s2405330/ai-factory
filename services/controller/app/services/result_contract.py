from __future__ import annotations

import json
import time
from pathlib import Path

PROJECT_ROOT = Path("/root/.openclaw/workspace/ai-factory")
TASK_RESULTS_DIR = PROJECT_ROOT / "task-results"


class ResultContractError(RuntimeError):
    pass


def task_result_path(task_id: int) -> Path:
    return TASK_RESULTS_DIR / f"{task_id}.json"


def load_and_validate_task_result(task_id: int, wait_seconds: int = 30, poll_seconds: int = 2) -> dict:
    path = task_result_path(task_id)
    deadline = time.time() + wait_seconds
    while not path.exists() and time.time() < deadline:
        time.sleep(poll_seconds)
    if not path.exists():
        raise ResultContractError(f"result file missing: {path}")

    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise ResultContractError(f"result file is not valid JSON: {path}") from exc

    if str(data.get("task_id")) != str(task_id):
        raise ResultContractError(f"result task_id mismatch: expected {task_id}, got {data.get('task_id')}")

    status = data.get("status")
    if status not in {"success", "failed"}:
        raise ResultContractError(f"invalid result status: {status}")

    if not data.get("summary"):
        raise ResultContractError("result summary is required")

    for key in ("changed_files", "artifacts"):
        if not isinstance(data.get(key, []), list):
            raise ResultContractError(f"result field must be a list: {key}")

    return data
