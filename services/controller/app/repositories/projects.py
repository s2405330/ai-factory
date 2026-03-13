import json

from sqlalchemy import text

from app.repositories.db import get_conn


def add_project_event(project_id: int, event_type: str, payload: dict | None = None):
    with get_conn() as conn:
        conn.execute(
            text("""
                insert into project_events(project_id, event_type, payload)
                values (:project_id, :event_type, cast(:payload as jsonb))
            """),
            {
                "project_id": project_id,
                "event_type": event_type,
                "payload": json.dumps(payload or {}),
            },
        )


def ensure_project_event_bootstrap(project_id: int):
    with get_conn() as conn:
        existing = conn.execute(
            text("select 1 from project_events where project_id = :project_id limit 1"),
            {"project_id": project_id},
        ).scalar()
        if existing:
            return
        row = conn.execute(
            text("select project_key, title, status from projects where id = :project_id"),
            {"project_id": project_id},
        ).mappings().first()
    if row:
        add_project_event(
            project_id,
            "project_event_stream_bootstrapped",
            {
                "project_key": row["project_key"],
                "title": row["title"],
                "status": row["status"],
            },
        )


def list_project_events(project_id: int, limit: int = 50) -> list[dict]:
    ensure_project_event_bootstrap(project_id)
    with get_conn() as conn:
        rows = conn.execute(
            text("""
                select id, project_id, event_type, payload, created_at
                from project_events
                where project_id = :project_id
                order by id desc
                limit :limit
            """),
            {"project_id": project_id, "limit": limit},
        ).mappings().all()
        return [dict(row) for row in rows]


def list_projects(limit: int = 50) -> list[dict]:
    sql = text("""
        select id, project_key, title, raw_goal, status, created_at, updated_at
        from projects
        order by id desc
        limit :limit
    """)
    with get_conn() as conn:
        rows = conn.execute(sql, {"limit": limit}).mappings().all()
    projects = []
    for row in rows:
        project = dict(row)
        current_status = sync_project_status(project["id"])
        project["status"] = current_status
        project["control_status"] = current_status
        projects.append(project)
    return projects


def compute_project_control_status(project_id: int) -> str:
    sql = text("""
        with task_stats as (
            select
                count(*) filter (where status = 'done') as done_count,
                count(*) filter (where status in ('dispatching', 'running')) as executing_count,
                count(*) filter (where status = 'failed_retryable') as retryable_count,
                count(*) filter (where status = 'failed_permanent') as dead_letter_count,
                count(*) filter (
                    where status in ('ready', 'backlog')
                      and not exists (
                        select 1
                        from task_deps d
                        join tasks t2 on t2.id = d.depends_on
                        where d.task_id = tasks.id
                          and t2.status != 'done'
                      )
                ) as ready_count,
                count(*) filter (
                    where status in ('ready', 'backlog')
                      and exists (
                        select 1
                        from task_deps d
                        join tasks t2 on t2.id = d.depends_on
                        where d.task_id = tasks.id
                          and t2.status != 'done'
                      )
                ) as blocked_count,
                count(*) as total_task_count
            from tasks
            where project_id = :project_id
        ),
        approval_stats as (
            select
                count(*) filter (where status = 'pending' and kind = 'apply') as apply_pending_count,
                count(*) filter (where status = 'pending' and kind != 'apply') as review_pending_count
            from approval_requests
            where project_id = :project_id
        ),
        spec_stats as (
            select count(*) as spec_count from project_specs where project_id = :project_id
        ),
        plan_stats as (
            select count(*) as plan_count from project_plan_versions where project_id = :project_id
        ),
        latest_plan as (
            select id, plan_json
            from project_plan_versions
            where project_id = :project_id
            order by version desc
            limit 1
        ),
        latest_plan_task_stats as (
            select count(*) as latest_plan_task_count
            from tasks
            where project_id = :project_id
              and plan_version_id = (select id from latest_plan)
        ),
        latest_plan_guard as (
            select
                coalesce((plan_json -> 'revision_meta' -> 'materialization_guard' ->> 'requires_confirmation')::boolean, false) as requires_confirmation,
                (
                    nullif(plan_json -> 'revision_meta' -> 'confirmation' ->> 'confirmed_at', '') is not null
                    or nullif(plan_json -> 'revision_meta' -> 'confirmation' ->> 'confirmed_by', '') is not null
                ) as confirmation_recorded
            from latest_plan
        )
        select
            case
                when (select dead_letter_count from task_stats) > 0 then 'dead_letter'
                when (select apply_pending_count from approval_stats) > 0 then 'apply_pending'
                when (select review_pending_count from approval_stats) > 0 then 'review'
                when (select retryable_count from task_stats) > 0 then 'retry_queue'
                when (select executing_count from task_stats) > 0 then 'executing'
                when (select blocked_count from task_stats) > 0 then 'blocked'
                when (select ready_count from task_stats) > 0 then 'ready'
                when coalesce((select requires_confirmation from latest_plan_guard), false)
                  and not coalesce((select confirmation_recorded from latest_plan_guard), false)
                  and coalesce((select latest_plan_task_count from latest_plan_task_stats), 0) = 0
                    then 'revision_pending_confirmation'
                when (select total_task_count from task_stats) > 0 and (select total_task_count from task_stats) = (select done_count from task_stats) then 'done'
                when (select plan_count from plan_stats) > 0 then 'planned'
                when (select spec_count from spec_stats) > 0 then 'clarifying'
                else 'intake'
            end as control_status
    """)
    with get_conn() as conn:
        return conn.execute(sql, {"project_id": project_id}).scalar_one()


def sync_project_status(project_id: int) -> str:
    control_status = compute_project_control_status(project_id)
    previous_status = None
    with get_conn() as conn:
        previous_status = conn.execute(
            text("select status from projects where id = :project_id"),
            {"project_id": project_id},
        ).scalar()
        conn.execute(
            text("update projects set status = :status, updated_at = now() where id = :project_id"),
            {"project_id": project_id, "status": control_status},
        )
    if previous_status is not None and previous_status != control_status:
        add_project_event(
            project_id,
            "project_status_changed",
            {"from": previous_status, "to": control_status},
        )
    return control_status


def create_project(project_key: str, title: str, raw_goal: str) -> dict:
    sql = text("""
        insert into projects(project_key, title, raw_goal)
        values (:project_key, :title, :raw_goal)
        returning id, project_key, title, raw_goal, status, created_at, updated_at
    """)
    with get_conn() as conn:
        row = conn.execute(
            sql,
            {
                "project_key": project_key,
                "title": title,
                "raw_goal": raw_goal,
            },
        ).mappings().one()
        result = dict(row)
    add_project_event(result["id"], "project_created", {"project_key": project_key, "title": title})
    return result


def get_project(project_id: int) -> dict | None:
    current_status = sync_project_status(project_id)
    ensure_project_event_bootstrap(project_id)
    project_sql = text("""
        select id, project_key, title, raw_goal, status, created_at, updated_at
        from projects
        where id = :project_id
    """)
    latest_spec_sql = text("""
        select id, project_id, version, status, summary, spec_json, created_at, updated_at
        from project_specs
        where project_id = :project_id
        order by version desc
        limit 1
    """)
    latest_plan_sql = text("""
        select id, project_id, spec_id, version, status, summary, plan_json, created_at, updated_at
        from project_plan_versions
        where project_id = :project_id
        order by version desc
        limit 1
    """)
    latest_plan_milestones_sql = text("""
        select id, project_id, plan_version_id, title, description, status, sort_order, created_at, updated_at
        from milestones
        where project_id = :project_id
          and plan_version_id = :plan_version_id
        order by sort_order asc, id asc
    """)
    milestone_count_sql = text("select count(*) from milestones where project_id = :project_id")
    with get_conn() as conn:
        project = conn.execute(project_sql, {"project_id": project_id}).mappings().first()
        if not project:
            return None
        latest_spec = conn.execute(latest_spec_sql, {"project_id": project_id}).mappings().first()
        latest_plan = conn.execute(latest_plan_sql, {"project_id": project_id}).mappings().first()
        if latest_plan:
            milestones = conn.execute(
                latest_plan_milestones_sql,
                {"project_id": project_id, "plan_version_id": latest_plan["id"]},
            ).mappings().all()
        else:
            milestones = []
        milestone_count = conn.execute(milestone_count_sql, {"project_id": project_id}).scalar_one()
        project_dict = dict(project)
        project_dict["status"] = current_status
        project_dict["control_status"] = current_status
        return {
            "project": project_dict,
            "latest_spec": dict(latest_spec) if latest_spec else None,
            "latest_plan": dict(latest_plan) if latest_plan else None,
            "milestones": [dict(row) for row in milestones],
            "all_milestones_count": milestone_count,
        }


def list_plan_milestones(project_id: int, plan_version_id: int) -> list[dict]:
    sql = text("""
        select id, project_id, plan_version_id, title, description, status, sort_order, created_at, updated_at
        from milestones
        where project_id = :project_id
          and plan_version_id = :plan_version_id
        order by sort_order asc, id asc
    """)
    with get_conn() as conn:
        rows = conn.execute(
            sql,
            {
                "project_id": project_id,
                "plan_version_id": plan_version_id,
            },
        ).mappings().all()
        return [dict(row) for row in rows]


def ensure_plan_milestones(project_id: int, plan_version_id: int, milestone_specs: list | None) -> list[dict]:
    milestone_specs = milestone_specs or []
    existing = list_plan_milestones(project_id, plan_version_id)
    if len(existing) >= len(milestone_specs):
        return existing

    insert_sql = text("""
        insert into milestones(project_id, plan_version_id, title, description, status, sort_order)
        values (:project_id, :plan_version_id, :title, :description, :status, :sort_order)
        returning id, project_id, plan_version_id, title, description, status, sort_order, created_at, updated_at
    """)

    with get_conn() as conn:
        for idx, milestone_spec in enumerate(milestone_specs[len(existing):], start=len(existing) + 1):
            if isinstance(milestone_spec, dict):
                title = milestone_spec.get("title") or f"Milestone {idx}"
                description = milestone_spec.get("description")
                status = milestone_spec.get("status") or "planned"
            else:
                title = str(milestone_spec)
                description = None
                status = "planned"

            row = conn.execute(
                insert_sql,
                {
                    "project_id": project_id,
                    "plan_version_id": plan_version_id,
                    "title": title,
                    "description": description,
                    "status": status,
                    "sort_order": idx,
                },
            ).mappings().one()
            existing.append(dict(row))

    return existing


def list_project_specs(project_id: int) -> list[dict]:
    sql = text("""
        select id, project_id, version, status, summary, spec_json, created_at, updated_at
        from project_specs
        where project_id = :project_id
        order by version desc
    """)
    with get_conn() as conn:
        rows = conn.execute(sql, {"project_id": project_id}).mappings().all()
        return [dict(row) for row in rows]


def create_project_spec(project_id: int, status: str, summary: str | None, spec_json: dict) -> dict:
    version_sql = text("select coalesce(max(version), 0) + 1 from project_specs where project_id = :project_id")
    insert_sql = text("""
        insert into project_specs(project_id, version, status, summary, spec_json)
        values (:project_id, :version, :status, :summary, cast(:spec_json as jsonb))
        returning id, project_id, version, status, summary, spec_json, created_at, updated_at
    """)
    with get_conn() as conn:
        version = conn.execute(version_sql, {"project_id": project_id}).scalar_one()
        row = conn.execute(
            insert_sql,
            {
                "project_id": project_id,
                "version": version,
                "status": status,
                "summary": summary,
                "spec_json": json.dumps(spec_json),
            },
        ).mappings().one()
        result = dict(row)
    add_project_event(project_id, "project_spec_created", {"spec_id": result["id"], "version": result["version"], "status": status})
    return result


def list_project_plans(project_id: int) -> list[dict]:
    sql = text("""
        select id, project_id, spec_id, version, status, summary, plan_json, created_at, updated_at
        from project_plan_versions
        where project_id = :project_id
        order by version desc
    """)
    with get_conn() as conn:
        rows = conn.execute(sql, {"project_id": project_id}).mappings().all()
        return [dict(row) for row in rows]


def create_project_plan(project_id: int, spec_id: int | None, status: str, summary: str | None, plan_json: dict) -> dict:
    version_sql = text("select coalesce(max(version), 0) + 1 from project_plan_versions where project_id = :project_id")
    insert_sql = text("""
        insert into project_plan_versions(project_id, spec_id, version, status, summary, plan_json)
        values (:project_id, :spec_id, :version, :status, :summary, cast(:plan_json as jsonb))
        returning id, project_id, spec_id, version, status, summary, plan_json, created_at, updated_at
    """)
    with get_conn() as conn:
        version = conn.execute(version_sql, {"project_id": project_id}).scalar_one()
        row = conn.execute(
            insert_sql,
            {
                "project_id": project_id,
                "spec_id": spec_id,
                "version": version,
                "status": status,
                "summary": summary,
                "plan_json": json.dumps(plan_json),
            },
        ).mappings().one()
        result = dict(row)
    add_project_event(project_id, "project_plan_created", {"plan_id": result["id"], "version": result["version"], "status": status})
    return result



def update_project_plan_json(plan_id: int, plan_json: dict) -> dict | None:
    sql = text("""
        update project_plan_versions
        set plan_json = cast(:plan_json as jsonb), updated_at = now()
        where id = :plan_id
        returning id, project_id, spec_id, version, status, summary, plan_json, created_at, updated_at
    """)
    with get_conn() as conn:
        row = conn.execute(
            sql,
            {
                "plan_id": plan_id,
                "plan_json": json.dumps(plan_json),
            },
        ).mappings().first()
        return dict(row) if row else None


def create_milestone(
    project_id: int,
    title: str,
    description: str | None,
    status: str = "planned",
    sort_order: int = 0,
    plan_version_id: int | None = None,
) -> dict:
    sql = text("""
        insert into milestones(project_id, plan_version_id, title, description, status, sort_order)
        values (:project_id, :plan_version_id, :title, :description, :status, :sort_order)
        returning id, project_id, plan_version_id, title, description, status, sort_order, created_at, updated_at
    """)
    with get_conn() as conn:
        row = conn.execute(
            sql,
            {
                "project_id": project_id,
                "plan_version_id": plan_version_id,
                "title": title,
                "description": description,
                "status": status,
                "sort_order": sort_order,
            },
        ).mappings().one()
        result = dict(row)
    add_project_event(project_id, "milestone_created", {"milestone_id": result["id"], "title": title, "plan_version_id": plan_version_id})
    return result


def list_project_role_profiles(project_id: int) -> list[dict]:
    sql = text("""
        select
            id,
            project_id,
            role_key,
            display_name,
            default_agent,
            responsibility,
            config,
            created_at,
            updated_at
        from project_role_profiles
        where project_id = :project_id
        order by
            case role_key
                when 'orchestrator' then 1
                when 'executor' then 2
                when 'reviewer' then 3
                when 'tester' then 4
                else 100
            end,
            role_key asc
    """)
    with get_conn() as conn:
        rows = conn.execute(sql, {"project_id": project_id}).mappings().all()
        return [dict(row) for row in rows]


def upsert_project_role_profile(
    project_id: int,
    role_key: str,
    display_name: str,
    default_agent: str | None = None,
    responsibility: str | None = None,
    config: dict | None = None,
) -> dict:
    sql = text("""
        insert into project_role_profiles(
            project_id,
            role_key,
            display_name,
            default_agent,
            responsibility,
            config
        )
        values (
            :project_id,
            :role_key,
            :display_name,
            :default_agent,
            :responsibility,
            cast(:config as jsonb)
        )
        on conflict (project_id, role_key)
        do update set
            display_name = excluded.display_name,
            default_agent = excluded.default_agent,
            responsibility = excluded.responsibility,
            config = excluded.config,
            updated_at = now()
        returning
            id,
            project_id,
            role_key,
            display_name,
            default_agent,
            responsibility,
            config,
            created_at,
            updated_at
    """)
    with get_conn() as conn:
        row = conn.execute(
            sql,
            {
                "project_id": project_id,
                "role_key": role_key,
                "display_name": display_name,
                "default_agent": default_agent,
                "responsibility": responsibility,
                "config": json.dumps(config or {}),
            },
        ).mappings().one()
        return dict(row)


def create_task_role_assignment(
    task_id: int,
    role_key: str,
    agent_name: str | None,
    assignment_source: str = "planner",
    status: str = "planned",
    metadata: dict | None = None,
) -> dict:
    sql = text("""
        insert into task_role_assignments(
            task_id,
            role_key,
            agent_name,
            assignment_source,
            status,
            metadata
        )
        values (
            :task_id,
            :role_key,
            :agent_name,
            :assignment_source,
            :status,
            cast(:metadata as jsonb)
        )
        returning
            id,
            task_id,
            role_key,
            agent_name,
            assignment_source,
            status,
            metadata,
            created_at,
            updated_at
    """)
    with get_conn() as conn:
        row = conn.execute(
            sql,
            {
                "task_id": task_id,
                "role_key": role_key,
                "agent_name": agent_name,
                "assignment_source": assignment_source,
                "status": status,
                "metadata": json.dumps(metadata or {}),
            },
        ).mappings().one()
        return dict(row)


def list_task_role_assignments(task_id: int) -> list[dict]:
    sql = text("""
        select
            id,
            task_id,
            role_key,
            agent_name,
            assignment_source,
            status,
            metadata,
            created_at,
            updated_at
        from task_role_assignments
        where task_id = :task_id
        order by id asc
    """)
    with get_conn() as conn:
        rows = conn.execute(sql, {"task_id": task_id}).mappings().all()
        return [dict(row) for row in rows]


def list_project_tasks(project_id: int) -> list[dict]:
    sql = text("""
        select
            t.id as task_id,
            t.case_id,
            t.title,
            t.description,
            t.status,
            t.priority,
            t.owner_role,
            t.orchestrator_agent,
            t.executor_agent,
            t.reviewer_agent,
            t.tester_agent,
            t.milestone_id,
            m.title as milestone_title,
            t.plan_version_id,
            t.board_lane,
            t.acceptance_criteria,
            t.collaboration_plan,
            (
                select count(*)
                from task_deps d
                join tasks t2 on t2.id = d.depends_on
                where d.task_id = t.id
                  and t2.status != 'done'
            ) as open_dependency_count,
            t.updated_at,
            t.created_at
        from tasks t
        left join milestones m on m.id = t.milestone_id
        where t.project_id = :project_id
        order by coalesce(m.sort_order, 999999) asc, t.priority desc, t.created_at asc
    """)
    with get_conn() as conn:
        rows = conn.execute(sql, {"project_id": project_id}).mappings().all()
        return [dict(row) for row in rows]


def list_plan_tasks(project_id: int, plan_version_id: int) -> list[dict]:
    sql = text("""
        select
            t.id as task_id,
            t.case_id,
            t.title,
            t.description,
            t.status,
            t.priority,
            t.owner_role,
            t.orchestrator_agent,
            t.executor_agent,
            t.reviewer_agent,
            t.tester_agent,
            t.milestone_id,
            m.title as milestone_title,
            t.plan_version_id,
            t.board_lane,
            t.acceptance_criteria,
            t.collaboration_plan,
            (
                select count(*)
                from task_deps d
                join tasks t2 on t2.id = d.depends_on
                where d.task_id = t.id
                  and t2.status != 'done'
            ) as open_dependency_count,
            t.updated_at,
            t.created_at
        from tasks t
        left join milestones m on m.id = t.milestone_id
        where t.project_id = :project_id
          and t.plan_version_id = :plan_version_id
        order by coalesce(m.sort_order, 999999) asc, t.priority desc, t.created_at asc
    """)
    with get_conn() as conn:
        rows = conn.execute(sql, {"project_id": project_id, "plan_version_id": plan_version_id}).mappings().all()
        return [dict(row) for row in rows]
