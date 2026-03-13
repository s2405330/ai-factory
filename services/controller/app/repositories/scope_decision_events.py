import json

from sqlalchemy import text

from app.repositories.db import get_conn


SCOPE_DECISION_EVENT_COLUMNS = """
    id,
    scope_decision_id,
    project_id,
    event_type,
    payload,
    created_at
"""


def add_scope_decision_event(
    project_id: int,
    scope_decision_id: int,
    event_type: str,
    payload: dict | None = None,
    conn=None,
) -> dict:
    sql = text(
        f"""
        insert into scope_decision_events(
            scope_decision_id,
            project_id,
            event_type,
            payload
        )
        values (
            :scope_decision_id,
            :project_id,
            :event_type,
            cast(:payload as jsonb)
        )
        returning {SCOPE_DECISION_EVENT_COLUMNS}
        """
    )
    params = {
        "scope_decision_id": scope_decision_id,
        "project_id": project_id,
        "event_type": event_type,
        "payload": json.dumps(payload or {}),
    }
    if conn is not None:
        row = conn.execute(sql, params).mappings().one()
        return dict(row)
    with get_conn() as local_conn:
        row = local_conn.execute(sql, params).mappings().one()
        return dict(row)


def list_scope_decision_events(project_id: int, scope_decision_id: int, limit: int = 50) -> list[dict]:
    sql = text(
        f"""
        select {SCOPE_DECISION_EVENT_COLUMNS}
        from scope_decision_events
        where project_id = :project_id
          and scope_decision_id = :scope_decision_id
        order by id desc
        limit :limit
        """
    )
    with get_conn() as conn:
        rows = conn.execute(
            sql,
            {
                "project_id": project_id,
                "scope_decision_id": scope_decision_id,
                "limit": limit,
            },
        ).mappings().all()
        return [dict(row) for row in rows]
