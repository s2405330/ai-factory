# Legacy prototype DB helpers retained for historical reference only.

import json
import os
from contextlib import contextmanager

from sqlalchemy import create_engine, text

DATABASE_URL = os.environ["DATABASE_URL"]
engine = create_engine(DATABASE_URL, pool_pre_ping=True)


@contextmanager
def get_conn():
    with engine.begin() as conn:
        yield conn


def fetch_ready_task(worker_id: str):
    sql = text("""
        with candidate as (
            select id
            from tasks
            where status in ('ready', 'backlog')
            and (lease_expires_at is null or lease_expires_at < now())
            and not exists (
                select 1
                from task_deps d
                join tasks t2 on t2.id = d.depends_on
                where d.task_id = tasks.id
                and t2.status != 'done'
            )
            order by priority desc, created_at asc
            limit 1
            for update skip locked
        )
        update tasks
        set status = 'in_progress',
            lease_owner = :worker_id,
            lease_expires_at = now() + interval '10 minutes',
            updated_at = now()
        where id in (select id from candidate)
        returning *;
    """)
    with get_conn() as conn:
        row = conn.execute(sql, {"worker_id": worker_id}).mappings().first()
        return dict(row) if row else None


def update_task_status(task_id: int, status: str, last_error: str | None = None):
    with get_conn() as conn:
        conn.execute(
            text("""
                update tasks
                set status = :status,
                    last_error = :last_error,
                    lease_owner = null,
                    lease_expires_at = null,
                    updated_at = now()
                where id = :task_id
            """),
            {"task_id": task_id, "status": status, "last_error": last_error},
        )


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


def create_task(
    case_id: str,
    title: str,
    description: str,
    owner_role: str,
    repo_subdir: str | None,
    acceptance_criteria: dict,
    priority: int = 0,
):
    with get_conn() as conn:
        row = conn.execute(
            text("""
                insert into tasks(
                    case_id, title, description, owner_role, repo_subdir,
                    acceptance_criteria, priority, status
                ) values (
                    :case_id, :title, :description, :owner_role, :repo_subdir,
                    cast(:acceptance_criteria as jsonb), :priority, 'ready'
                )
                returning id
            """),
            {
                "case_id": case_id,
                "title": title,
                "description": description,
                "owner_role": owner_role,
                "repo_subdir": repo_subdir,
                "acceptance_criteria": json.dumps(acceptance_criteria),
                "priority": priority,
            },
        ).scalar_one()
        return row
