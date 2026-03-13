import json

from sqlalchemy import text

from app.repositories.db import get_conn


CLARIFICATION_ITEM_EVENT_COLUMNS = """
    id,
    clarification_item_id,
    project_id,
    event_type,
    payload,
    created_at
"""


def add_clarification_item_event(
    project_id: int,
    clarification_item_id: int,
    event_type: str,
    payload: dict | None = None,
    conn=None,
) -> dict:
    sql = text(
        f"""
        insert into clarification_item_events(
            clarification_item_id,
            project_id,
            event_type,
            payload
        )
        values (
            :clarification_item_id,
            :project_id,
            :event_type,
            cast(:payload as jsonb)
        )
        returning {CLARIFICATION_ITEM_EVENT_COLUMNS}
        """
    )
    params = {
        "clarification_item_id": clarification_item_id,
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


def list_clarification_item_events(project_id: int, clarification_item_id: int, limit: int = 50) -> list[dict]:
    sql = text(
        f"""
        select {CLARIFICATION_ITEM_EVENT_COLUMNS}
        from clarification_item_events
        where project_id = :project_id
          and clarification_item_id = :clarification_item_id
        order by id desc
        limit :limit
        """
    )
    with get_conn() as conn:
        rows = conn.execute(
            sql,
            {
                "project_id": project_id,
                "clarification_item_id": clarification_item_id,
                "limit": limit,
            },
        ).mappings().all()
        return [dict(row) for row in rows]
