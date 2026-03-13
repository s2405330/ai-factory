import json

from sqlalchemy import text

from app.repositories.db import get_conn


def add_event(task_id: int, event_type: str, payload: dict):
    with get_conn() as conn:
        conn.execute(
            text("""
                insert into task_events(task_id, event_type, payload)
                values (:task_id, :event_type, cast(:payload as jsonb))
            """),
            {
                "task_id": task_id,
                "event_type": event_type,
                "payload": json.dumps(payload),
            },
        )
