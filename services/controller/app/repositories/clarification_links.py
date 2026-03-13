import json

from sqlalchemy import text

from app.repositories.db import get_conn


CLARIFICATION_LINK_COLUMNS = """
    id,
    clarification_item_id,
    project_id,
    target_type,
    target_id,
    link_type,
    metadata_json,
    created_at
"""


def list_clarification_links(project_id: int, clarification_item_id: int, limit: int = 100) -> list[dict]:
    sql = text(
        f"""
        select {CLARIFICATION_LINK_COLUMNS}
        from clarification_links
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


def create_clarification_link(
    project_id: int,
    clarification_item_id: int,
    target_type: str,
    target_id: str,
    link_type: str,
    metadata_json: dict | None = None,
    conn=None,
) -> dict:
    sql = text(
        f"""
        insert into clarification_links(
            clarification_item_id,
            project_id,
            target_type,
            target_id,
            link_type,
            metadata_json
        )
        values (
            :clarification_item_id,
            :project_id,
            :target_type,
            :target_id,
            :link_type,
            cast(:metadata_json as jsonb)
        )
        returning {CLARIFICATION_LINK_COLUMNS}
        """
    )
    params = {
        "clarification_item_id": clarification_item_id,
        "project_id": project_id,
        "target_type": target_type,
        "target_id": target_id,
        "link_type": link_type,
        "metadata_json": json.dumps(metadata_json or {}),
    }
    if conn is not None:
        row = conn.execute(sql, params).mappings().one()
        return dict(row)
    with get_conn() as local_conn:
        row = local_conn.execute(sql, params).mappings().one()
        return dict(row)


def delete_clarification_link(project_id: int, clarification_item_id: int, link_id: int, conn=None) -> dict | None:
    sql = text(
        f"""
        delete from clarification_links
        where project_id = :project_id
          and clarification_item_id = :clarification_item_id
          and id = :link_id
        returning {CLARIFICATION_LINK_COLUMNS}
        """
    )
    params = {
        "project_id": project_id,
        "clarification_item_id": clarification_item_id,
        "link_id": link_id,
    }
    if conn is not None:
        row = conn.execute(sql, params).mappings().first()
        return dict(row) if row else None
    with get_conn() as local_conn:
        row = local_conn.execute(sql, params).mappings().first()
        return dict(row) if row else None
