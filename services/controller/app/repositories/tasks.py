import json

from sqlalchemy import text

from app.config import DISPATCH_LEASE_SECONDS
from app.repositories.db import get_conn


def fetch_ready_task(worker_id: str):
    sql = text("""
        with candidate as (
            select id
            from tasks
            where status in ('ready', 'backlog', 'failed_retryable')
            and (next_retry_at is null or next_retry_at <= now())
            and (lease_expires_at is null or lease_expires_at < now())
            and not exists (
                select 1
                from task_deps d
                join tasks t2 on t2.id = d.depends_on
                where d.task_id = tasks.id
                and t2.status != 'done'
            )
            and not exists (
                select 1
                from approval_requests a
                where a.task_id = tasks.id
                  and a.status = 'pending'
            )
            order by priority desc, created_at asc
            limit 1
            for update skip locked
        )
        update tasks
        set status = 'dispatching',
            lease_owner = :worker_id,
            lease_expires_at = now() + make_interval(secs => :dispatch_lease_seconds),
            updated_at = now(),
            attempts = attempts + 1,
            next_retry_at = null
        where id in (select id from candidate)
        returning *;
    """)
    with get_conn() as conn:
        row = conn.execute(
            sql,
            {
                "worker_id": worker_id,
                "dispatch_lease_seconds": DISPATCH_LEASE_SECONDS,
            },
        ).mappings().first()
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


def fail_task_with_retry(task_id: int, last_error: str, retry_delay_seconds: int = 30):
    with get_conn() as conn:
        row = conn.execute(
            text("select attempts, max_attempts from tasks where id = :task_id"),
            {"task_id": task_id},
        ).mappings().first()
        if not row:
            return {
                "status": "failed_permanent",
                "attempts": None,
                "max_attempts": None,
                "next_retry_at": None,
            }
        status = "failed_retryable" if row["attempts"] < row["max_attempts"] else "failed_permanent"
        updated = conn.execute(
            text("""
                update tasks
                set status = :status,
                    last_error = :last_error,
                    lease_owner = null,
                    lease_expires_at = null,
                    updated_at = now(),
                    next_retry_at = case
                        when :status = 'failed_retryable' then now() + make_interval(secs => :retry_delay_seconds)
                        else null
                    end
                where id = :task_id
                returning status, attempts, max_attempts, next_retry_at
            """),
            {
                "task_id": task_id,
                "status": status,
                "last_error": last_error,
                "retry_delay_seconds": retry_delay_seconds,
            },
        ).mappings().one()
        return dict(updated)


def mark_running(task_id: int):
    with get_conn() as conn:
        conn.execute(
            text("""
                update tasks
                set status = 'running', updated_at = now()
                where id = :task_id
            """),
            {"task_id": task_id},
        )


def complete_task(task_id: int, result_text: str, result_payload: dict | None = None):
    with get_conn() as conn:
        conn.execute(
            text("""
                update tasks
                set status = 'done',
                    last_error = null,
                    updated_at = now()
                where id = :task_id
            """),
            {"task_id": task_id},
        )
        conn.execute(
            text("""
                insert into task_artifacts(task_id, kind, content, metadata)
                values (:task_id, 'result_text', :content, cast(:metadata as jsonb))
            """),
            {"task_id": task_id, "content": result_text, "metadata": json.dumps(result_payload or {})},
        )
        if result_payload:
            for changed in result_payload.get("changed_files", []):
                conn.execute(
                    text("""
                        insert into task_artifacts(task_id, kind, path, metadata)
                        values (:task_id, 'changed_file', :path, cast(:metadata as jsonb))
                    """),
                    {"task_id": task_id, "path": changed, "metadata": json.dumps({})},
                )
            for artifact in result_payload.get("artifacts", []):
                conn.execute(
                    text("""
                        insert into task_artifacts(task_id, kind, path, metadata)
                        values (:task_id, 'artifact', :path, cast(:metadata as jsonb))
                    """),
                    {"task_id": task_id, "path": artifact, "metadata": json.dumps({})},
                )


def create_task_dependency(task_id: int, depends_on: int):
    with get_conn() as conn:
        conn.execute(
            text("""
                insert into task_deps(task_id, depends_on)
                values (:task_id, :depends_on)
                on conflict do nothing
            """),
            {"task_id": task_id, "depends_on": depends_on},
        )


def set_task_board_lane(task_id: int, board_lane: str | None):
    with get_conn() as conn:
        conn.execute(
            text("""
                update tasks
                set board_lane = :board_lane,
                    updated_at = now()
                where id = :task_id
            """),
            {"task_id": task_id, "board_lane": board_lane},
        )


def create_task(
    case_id: str,
    title: str,
    description: str,
    owner_role: str,
    repo_subdir: str | None,
    acceptance_criteria: dict,
    priority: int = 0,
    project_id: int | None = None,
    milestone_id: int | None = None,
    plan_version_id: int | None = None,
    orchestrator_agent: str | None = None,
    executor_agent: str | None = None,
    reviewer_agent: str | None = None,
    tester_agent: str | None = None,
    collaboration_plan: dict | None = None,
    board_lane: str | None = None,
):
    with get_conn() as conn:
        row = conn.execute(
            text("""
                insert into tasks(
                    case_id, title, description, owner_role, repo_subdir,
                    acceptance_criteria, priority, status,
                    project_id, milestone_id, plan_version_id,
                    orchestrator_agent, executor_agent, reviewer_agent, tester_agent,
                    collaboration_plan, board_lane
                ) values (
                    :case_id, :title, :description, :owner_role, :repo_subdir,
                    cast(:acceptance_criteria as jsonb), :priority, 'ready',
                    :project_id, :milestone_id, :plan_version_id,
                    :orchestrator_agent, :executor_agent, :reviewer_agent, :tester_agent,
                    cast(:collaboration_plan as jsonb), :board_lane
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
                "project_id": project_id,
                "milestone_id": milestone_id,
                "plan_version_id": plan_version_id,
                "orchestrator_agent": orchestrator_agent,
                "executor_agent": executor_agent,
                "reviewer_agent": reviewer_agent,
                "tester_agent": tester_agent,
                "collaboration_plan": json.dumps(collaboration_plan or {}),
                "board_lane": board_lane,
            },
        ).scalar_one()
        return row
