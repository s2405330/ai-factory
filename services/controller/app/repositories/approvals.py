from sqlalchemy import text

from app.repositories.db import get_conn


def list_approval_requests(project_id: int) -> list[dict]:
    sql = text("""
        select
            id,
            project_id,
            task_id,
            milestone_id,
            kind,
            title,
            detail,
            status,
            requested_by,
            decided_by,
            decision_note,
            created_at,
            updated_at,
            decided_at
        from approval_requests
        where project_id = :project_id
        order by id desc
    """)
    with get_conn() as conn:
        rows = conn.execute(sql, {"project_id": project_id}).mappings().all()
        return [dict(row) for row in rows]


def create_approval_request(
    project_id: int,
    kind: str,
    title: str,
    detail: str | None = None,
    task_id: int | None = None,
    milestone_id: int | None = None,
    requested_by: str | None = "openclaw",
) -> dict:
    sql = text("""
        insert into approval_requests(project_id, task_id, milestone_id, kind, title, detail, requested_by)
        values (:project_id, :task_id, :milestone_id, :kind, :title, :detail, :requested_by)
        returning id, project_id, task_id, milestone_id, kind, title, detail, status,
                  requested_by, decided_by, decision_note, created_at, updated_at, decided_at
    """)
    with get_conn() as conn:
        row = conn.execute(
            sql,
            {
                "project_id": project_id,
                "task_id": task_id,
                "milestone_id": milestone_id,
                "kind": kind,
                "title": title,
                "detail": detail,
                "requested_by": requested_by,
            },
        ).mappings().one()
        return dict(row)


def decide_approval_request(request_id: int, status: str, decided_by: str, decision_note: str | None = None) -> dict | None:
    sql = text("""
        update approval_requests
        set status = :status,
            decided_by = :decided_by,
            decision_note = :decision_note,
            updated_at = now(),
            decided_at = now()
        where id = :request_id
        returning id, project_id, task_id, milestone_id, kind, title, detail, status,
                  requested_by, decided_by, decision_note, created_at, updated_at, decided_at
    """)
    with get_conn() as conn:
        row = conn.execute(
            sql,
            {
                "request_id": request_id,
                "status": status,
                "decided_by": decided_by,
                "decision_note": decision_note,
            },
        ).mappings().first()
        return dict(row) if row else None
