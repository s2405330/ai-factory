import json

from sqlalchemy import text

from app.repositories.db import get_conn


SCOPE_DECISION_COLUMNS = """
    id,
    project_id,
    decision_key,
    source_clarification_item_id,
    title,
    summary,
    decision_type,
    status,
    applies_to_phase,
    payload_json,
    created_by,
    created_at,
    applied_at
"""


def list_scope_decisions(project_id: int, limit: int = 100) -> list[dict]:
    sql = text(
        f"""
        select {SCOPE_DECISION_COLUMNS}
        from scope_decisions
        where project_id = :project_id
        order by
          case status
            when 'proposed' then 1
            when 'accepted' then 2
            when 'applied' then 3
            when 'superseded' then 4
            else 100
          end,
          created_at desc,
          id desc
        limit :limit
        """
    )
    with get_conn() as conn:
        rows = conn.execute(
            sql,
            {
                "project_id": project_id,
                "limit": limit,
            },
        ).mappings().all()
        return [dict(row) for row in rows]


def list_active_scope_decisions(project_id: int, limit: int = 100) -> list[dict]:
    sql = text(
        f"""
        select {SCOPE_DECISION_COLUMNS}
        from scope_decisions
        where project_id = :project_id
          and status in ('accepted', 'applied')
        order by
          case status
            when 'applied' then 1
            when 'accepted' then 2
            else 100
          end,
          coalesce(applied_at, created_at) desc,
          id desc
        limit :limit
        """
    )
    with get_conn() as conn:
        rows = conn.execute(
            sql,
            {
                "project_id": project_id,
                "limit": limit,
            },
        ).mappings().all()
        return [dict(row) for row in rows]


def get_scope_decision(project_id: int, decision_id: int, for_update: bool = False, conn=None) -> dict | None:
    sql = text(
        f"""
        select {SCOPE_DECISION_COLUMNS}
        from scope_decisions
        where project_id = :project_id
          and id = :decision_id
        {"for update" if for_update else ""}
        """
    )
    params = {
        "project_id": project_id,
        "decision_id": decision_id,
    }
    if conn is not None:
        row = conn.execute(sql, params).mappings().first()
        return dict(row) if row else None
    with get_conn() as local_conn:
        row = local_conn.execute(sql, params).mappings().first()
        return dict(row) if row else None


def create_scope_decision(
    project_id: int,
    decision_key: str,
    source_clarification_item_id: int | None,
    title: str,
    summary: str | None,
    decision_type: str,
    status: str,
    applies_to_phase: str | None,
    payload_json: dict | None,
    created_by: str,
    conn=None,
) -> dict:
    sql = text(
        f"""
        insert into scope_decisions(
            project_id,
            decision_key,
            source_clarification_item_id,
            title,
            summary,
            decision_type,
            status,
            applies_to_phase,
            payload_json,
            created_by,
            applied_at
        )
        values (
            :project_id,
            :decision_key,
            :source_clarification_item_id,
            :title,
            :summary,
            :decision_type,
            :status,
            :applies_to_phase,
            cast(:payload_json as jsonb),
            :created_by,
            case when :status = 'applied' then now() else null end
        )
        returning {SCOPE_DECISION_COLUMNS}
        """
    )
    params = {
        "project_id": project_id,
        "decision_key": decision_key,
        "source_clarification_item_id": source_clarification_item_id,
        "title": title,
        "summary": summary,
        "decision_type": decision_type,
        "status": status,
        "applies_to_phase": applies_to_phase,
        "payload_json": json.dumps(payload_json or {}),
        "created_by": created_by,
    }
    if conn is not None:
        row = conn.execute(sql, params).mappings().one()
        return dict(row)
    with get_conn() as local_conn:
        row = local_conn.execute(sql, params).mappings().one()
        return dict(row)


def update_scope_decision(project_id: int, decision_id: int, updates: dict, conn=None) -> dict | None:
    if not updates:
        return get_scope_decision(project_id, decision_id, conn=conn)

    assignments = []
    for field in updates.keys():
        if field == "payload_json":
            assignments.append("payload_json = cast(:payload_json as jsonb)")
        else:
            assignments.append(f"{field} = :{field}")
    sql = text(
        f"""
        update scope_decisions
        set {", ".join(assignments)}
        where project_id = :project_id
          and id = :decision_id
        returning {SCOPE_DECISION_COLUMNS}
        """
    )
    params = {
        "project_id": project_id,
        "decision_id": decision_id,
        **updates,
    }
    if conn is not None:
        row = conn.execute(sql, params).mappings().first()
        return dict(row) if row else None
    with get_conn() as local_conn:
        row = local_conn.execute(sql, params).mappings().first()
        return dict(row) if row else None
