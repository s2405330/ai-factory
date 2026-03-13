from app.integrations.openclaw_client import send_to_session
from app.repositories.deliveries import create_delivery
from app.repositories.events import add_event
from app.repositories.tasks import mark_running
from app.services.prompt_builder import build_task_prompt
from app.services.session_manager import ensure_worker_session


def dispatch_task(task: dict) -> dict:
    worker_session = ensure_worker_session()
    prompt = build_task_prompt(task)
    result = send_to_session(worker_session["openclaw_session_key"], prompt)
    create_delivery(
        task_id=task["id"],
        worker_session_id=worker_session["id"],
        prompt_text=prompt,
        openclaw_run_id=result.get("runId"),
    )
    mark_running(task["id"])
    add_event(
        task["id"],
        "task_dispatched",
        {
            "session_key": worker_session["openclaw_session_key"],
            "thread_id": worker_session["discord_thread_id"],
            "run_id": result.get("runId"),
        },
    )
    return {"worker_session": worker_session, "delivery": result}
