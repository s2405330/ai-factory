from sqlalchemy import text

from app.repositories.db import get_conn


def create_delivery(task_id: int, worker_session_id: int, prompt_text: str, openclaw_run_id: str | None = None):
    with get_conn() as conn:
        seq = conn.execute(
            text("select coalesce(max(delivery_seq), 0) + 1 from task_deliveries where task_id = :task_id"),
            {"task_id": task_id},
        ).scalar_one()
        row = conn.execute(
            text("""
                insert into task_deliveries(
                    task_id, worker_session_id, delivery_seq,
                    prompt_text, prompt_hash, openclaw_run_id,
                    delivery_status, sent_at
                ) values (
                    :task_id, :worker_session_id, :delivery_seq,
                    :prompt_text, md5(:prompt_text), :openclaw_run_id,
                    'sent', now()
                )
                returning *
            """),
            {
                "task_id": task_id,
                "worker_session_id": worker_session_id,
                "delivery_seq": seq,
                "prompt_text": prompt_text,
                "openclaw_run_id": openclaw_run_id,
            },
        ).mappings().first()
        return dict(row)
