import json

from sqlalchemy import text

from app.repositories.db import get_conn


CLARIFICATION_ITEM_COLUMNS = """
    id,
    project_id,
    item_key,
    kind,
    prompt,
    rationale,
    required,
    status,
    priority,
    owner_type,
    owner_id,
    source_type,
    source_id,
    required_by_phase,
    resolution_type,
    resolution_summary,
    answer_text,
    answered_by,
    answered_at,
    metadata_json,
    created_at,
    updated_at
"""


def list_clarification_items(
    project_id: int,
    status: str | None = None,
    required_by_phase: str | None = None,
    limit: int = 100,
) -> list[dict]:
    sql = text(
        f"""
        select {CLARIFICATION_ITEM_COLUMNS}
        from clarification_questions
        where project_id = :project_id
          and (:status is null or status = :status)
          and (:required_by_phase is null or required_by_phase = :required_by_phase)
        order by
          case status
            when 'open' then 1
            when 'in_progress' then 2
            when 'answered' then 3
            when 'accepted' then 4
            when 'rejected' then 5
            when 'obsolete' then 6
            else 100
          end,
          priority desc,
          id desc
        limit :limit
        """
    )
    with get_conn() as conn:
        rows = conn.execute(
            sql,
            {
                "project_id": project_id,
                "status": status,
                "required_by_phase": required_by_phase,
                "limit": limit,
            },
        ).mappings().all()
        return [dict(row) for row in rows]


def get_clarification_item(project_id: int, item_id: int, for_update: bool = False, conn=None) -> dict | None:
    sql = text(
        f"""
        select {CLARIFICATION_ITEM_COLUMNS}
        from clarification_questions
        where project_id = :project_id
          and id = :item_id
        {"for update" if for_update else ""}
        """
    )
    if conn is not None:
        row = conn.execute(sql, {"project_id": project_id, "item_id": item_id}).mappings().first()
        return dict(row) if row else None
    with get_conn() as local_conn:
        row = local_conn.execute(sql, {"project_id": project_id, "item_id": item_id}).mappings().first()
        return dict(row) if row else None


def create_clarification_item(
    project_id: int,
    item_key: str,
    kind: str,
    prompt: str,
    rationale: str | None,
    required: bool,
    status: str,
    priority: int,
    owner_type: str | None,
    owner_id: str | None,
    source_type: str | None,
    source_id: str | None,
    required_by_phase: str | None,
    resolution_type: str | None,
    resolution_summary: str | None,
    answer_text: str | None,
    answered_by: str | None,
    metadata_json: dict | None,
    conn=None,
) -> dict:
    sql = text(
        f"""
        insert into clarification_questions(
            project_id,
            item_key,
            kind,
            prompt,
            rationale,
            required,
            status,
            priority,
            owner_type,
            owner_id,
            source_type,
            source_id,
            required_by_phase,
            resolution_type,
            resolution_summary,
            answer_text,
            answered_by,
            answered_at,
            metadata_json
        )
        values (
            :project_id,
            :item_key,
            :kind,
            :prompt,
            :rationale,
            :required,
            :status,
            :priority,
            :owner_type,
            :owner_id,
            :source_type,
            :source_id,
            :required_by_phase,
            :resolution_type,
            :resolution_summary,
            :answer_text,
            :answered_by,
            case when :answer_text is null then null else now() end,
            cast(:metadata_json as jsonb)
        )
        returning {CLARIFICATION_ITEM_COLUMNS}
        """
    )
    params = {
        "project_id": project_id,
        "item_key": item_key,
        "kind": kind,
        "prompt": prompt,
        "rationale": rationale,
        "required": required,
        "status": status,
        "priority": priority,
        "owner_type": owner_type,
        "owner_id": owner_id,
        "source_type": source_type,
        "source_id": source_id,
        "required_by_phase": required_by_phase,
        "resolution_type": resolution_type,
        "resolution_summary": resolution_summary,
        "answer_text": answer_text,
        "answered_by": answered_by,
        "metadata_json": json.dumps(metadata_json or {}),
    }
    if conn is not None:
        row = conn.execute(sql, params).mappings().one()
        return dict(row)
    with get_conn() as local_conn:
        row = local_conn.execute(sql, params).mappings().one()
        return dict(row)


def update_clarification_item(project_id: int, item_id: int, updates: dict, conn=None) -> dict | None:
    if not updates:
        return get_clarification_item(project_id, item_id, conn=conn)

    assignments = []
    for field in updates.keys():
        if field == "metadata_json":
            assignments.append("metadata_json = cast(:metadata_json as jsonb)")
        else:
            assignments.append(f"{field} = :{field}")
    sql = text(
        f"""
        update clarification_questions
        set {", ".join(assignments)},
            updated_at = now()
        where project_id = :project_id
          and id = :item_id
        returning {CLARIFICATION_ITEM_COLUMNS}
        """
    )
    params = {
        "project_id": project_id,
        "item_id": item_id,
        **updates,
    }
    if conn is not None:
        row = conn.execute(sql, params).mappings().first()
        return dict(row) if row else None
    with get_conn() as local_conn:
        row = local_conn.execute(sql, params).mappings().first()
        return dict(row) if row else None
