import json
import os
from pathlib import Path

from app.integrations.openclaw_client import read_thread
from app.repositories.events import add_event
from app.repositories.tasks import complete_task, update_task_status
from app.repositories.worker_sessions import record_thread_event, update_thread_cursor

PROJECT_ROOT = Path("/root/.openclaw/workspace/ai-factory")
TASK_RESULTS_DIR = PROJECT_ROOT / "task-results"
BOT_USER_ID = os.getenv("OPENCLAW_DISCORD_BOT_USER_ID")


def _extract_result_block(content: str) -> dict | None:
    if "BEGIN_TASK_RESULT" not in content or "END_TASK_RESULT" not in content:
        return None
    payload = content.split("BEGIN_TASK_RESULT", 1)[1].split("END_TASK_RESULT", 1)[0].strip()
    try:
        return json.loads(payload)
    except json.JSONDecodeError:
        return None


def _load_result_file(task_id: int) -> dict | None:
    path = TASK_RESULTS_DIR / f"{task_id}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError:
        return None


def collect_thread_events(worker_session: dict):
    data = read_thread(worker_session["discord_thread_id"], limit=20)
    messages = (data or {}).get("messages") or []

    for msg in reversed(messages):
        record_thread_event(
            worker_session_id=worker_session["id"],
            discord_message_id=msg["id"],
            author_id=(msg.get("author") or {}).get("id", "unknown"),
            role="assistant" if (msg.get("author") or {}).get("bot") else "user",
            content=msg.get("content", ""),
            raw_json=msg,
        )
        update_thread_cursor(worker_session["id"], msg["id"])
    return messages


def collect_task_result(task: dict, worker_session: dict) -> bool:
    messages = collect_thread_events(worker_session)

    result = _load_result_file(task["id"])
    if result is None:
        for msg in messages:
            if BOT_USER_ID and (msg.get("author") or {}).get("id") != BOT_USER_ID:
                continue
            result = _extract_result_block(msg.get("content", ""))
            if result:
                break

    if result is None:
        return False

    status = result.get("status")
    summary = result.get("summary") or json.dumps(result)
    if status == "success":
        complete_task(task["id"], summary)
        add_event(task["id"], "task_completed", {"result": result})
        return True

    update_task_status(task["id"], "failed", last_error=summary)
    add_event(task["id"], "task_failed", {"result": result})
    return True
