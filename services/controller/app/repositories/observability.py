from sqlalchemy import text

from app.repositories.db import get_conn


def fetch_dead_letter(limit: int) -> dict:
    count_sql = text("""
        select count(*)
        from tasks
        where status = 'failed_permanent'
    """)
    tasks_sql = text("""
        select
            id as task_id,
            case_id,
            status,
            attempts,
            max_attempts,
            left(coalesce(last_error, ''), 200) as last_error,
            updated_at
        from tasks
        where status = 'failed_permanent'
        order by updated_at desc, id desc
        limit :limit
    """)
    with get_conn() as conn:
        count = conn.execute(count_sql).scalar_one()
        rows = conn.execute(tasks_sql, {"limit": limit}).mappings().all()
        return {
            "count": count,
            "tasks": [dict(row) for row in rows],
        }


def fetch_operator_summary() -> dict:
    sql = text("""
        select
            (
                select count(*)
                from tasks
                where status = 'done'
            ) as completed_task_count,
            (select count(*) from task_recent_failures) as failure_count,
            (select count(*) from task_recent_repairs) as repair_count,
            (
                select count(*)
                from tasks
                where status = 'failed_retryable'
                  and next_retry_at is not null
            ) as retryable_task_count,
            (
                select count(*)
                from tasks
                where status = 'failed_permanent'
            ) as dead_letter_count,
            (
                select count(*)
                from tasks
                where status = 'dispatching'
            ) as dispatching_task_count,
            (
                select min(updated_at)
                from tasks
                where status = 'dispatching'
            ) as oldest_dispatching_updated_at
    """)
    with get_conn() as conn:
        row = conn.execute(sql).mappings().one()
        return dict(row)


def fetch_task_investigation(task_id: int, event_limit: int, artifact_limit: int) -> dict | None:
    overview_sql = text("""
        select
            task_id,
            case_id,
            status,
            attempts,
            max_attempts,
            next_retry_at,
            lease_owner,
            lease_expires_at,
            last_error,
            created_at,
            updated_at,
            event_count,
            artifact_count,
            latest_event_type,
            latest_event_at
        from task_observability_overview
        where task_id = :task_id
    """)
    events_sql = text("""
        select
            id,
            event_type,
            left(coalesce(payload::text, ''), 200) as detail,
            created_at
        from task_events
        where task_id = :task_id
        order by id desc
        limit :event_limit
    """)
    artifacts_sql = text("""
        select
            id,
            kind,
            path,
            nullif(left(coalesce(content, ''), 200), '') as content_preview,
            nullif(left(coalesce(metadata::text, ''), 200), '') as metadata_preview,
            created_at
        from task_artifacts
        where task_id = :task_id
        order by id desc
        limit :artifact_limit
    """)
    with get_conn() as conn:
        overview = conn.execute(overview_sql, {"task_id": task_id}).mappings().first()
        if not overview:
            return None
        events = conn.execute(
            events_sql,
            {"task_id": task_id, "event_limit": event_limit},
        ).mappings().all()
        artifacts = conn.execute(
            artifacts_sql,
            {"task_id": task_id, "artifact_limit": artifact_limit},
        ).mappings().all()
        return {
            "overview": dict(overview),
            "events": [dict(row) for row in events],
            "artifacts": [dict(row) for row in artifacts],
        }


def fetch_recent_failures(limit: int) -> list[dict]:
    sql = text("""
        select
            task_id,
            case_id,
            status,
            attempts,
            max_attempts,
            next_retry_at,
            last_error,
            updated_at
        from task_recent_failures
        limit :limit
    """)
    with get_conn() as conn:
        rows = conn.execute(sql, {"limit": limit}).mappings().all()
        return [dict(row) for row in rows]


def fetch_recent_repairs(limit: int) -> list[dict]:
    sql = text("""
        select
            task_id,
            repaired_at,
            payload -> 'result' ->> 'status' as status,
            left(coalesce(payload -> 'result' ->> 'summary', ''), 200) as summary
        from task_recent_repairs
        limit :limit
    """)
    with get_conn() as conn:
        rows = conn.execute(sql, {"limit": limit}).mappings().all()
        return [dict(row) for row in rows]


def fetch_retry_queue(limit: int) -> list[dict]:
    sql = text("""
        select
            id as task_id,
            case_id,
            status,
            attempts,
            max_attempts,
            next_retry_at,
            left(coalesce(last_error, ''), 200) as last_error,
            updated_at
        from tasks
        where status = 'failed_retryable'
          and next_retry_at is not null
        order by next_retry_at asc, id asc
        limit :limit
    """)
    with get_conn() as conn:
        rows = conn.execute(sql, {"limit": limit}).mappings().all()
        return [dict(row) for row in rows]
