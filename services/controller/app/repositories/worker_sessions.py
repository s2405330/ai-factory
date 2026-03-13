import json

from sqlalchemy import text

from app.repositories.db import get_conn


def get_active_worker_session(project_id: str, env: str, agent_type: str):
    with get_conn() as conn:
        row = conn.execute(
            text("""
                select *
                from worker_sessions
                where project_id = :project_id
                  and env = :env
                  and agent_type = :agent_type
                  and status = 'active'
                order by created_at desc
                limit 1
            """),
            {"project_id": project_id, "env": env, "agent_type": agent_type},
        ).mappings().first()
        return dict(row) if row else None


def create_worker_session(project_id: str, env: str, agent_type: str, openclaw_session_key: str, discord_thread_id: str, discord_channel_id: str, discord_guild_id: str):
    with get_conn() as conn:
        row = conn.execute(
            text("""
                insert into worker_sessions(
                    project_id, env, agent_type,
                    openclaw_session_key, discord_thread_id,
                    discord_channel_id, discord_guild_id,
                    status, last_activity_at
                ) values (
                    :project_id, :env, :agent_type,
                    :openclaw_session_key, :discord_thread_id,
                    :discord_channel_id, :discord_guild_id,
                    'active', now()
                )
                returning *
            """),
            {
                "project_id": project_id,
                "env": env,
                "agent_type": agent_type,
                "openclaw_session_key": openclaw_session_key,
                "discord_thread_id": discord_thread_id,
                "discord_channel_id": discord_channel_id,
                "discord_guild_id": discord_guild_id,
            },
        ).mappings().first()
        return dict(row)


def list_active_worker_sessions():
    with get_conn() as conn:
        rows = conn.execute(
            text("""
                select *
                from worker_sessions
                where status = 'active'
                order by updated_at desc
            """)
        ).mappings().all()
        return [dict(r) for r in rows]


def update_thread_cursor(worker_session_id: int, message_id: str):
    with get_conn() as conn:
        conn.execute(
            text("""
                update worker_sessions
                set last_seen_message_id = :message_id,
                    last_activity_at = now(),
                    updated_at = now()
                where id = :worker_session_id
            """),
            {"worker_session_id": worker_session_id, "message_id": message_id},
        )


def record_thread_event(worker_session_id: int, discord_message_id: str, author_id: str, role: str, content: str, raw_json: dict):
    with get_conn() as conn:
        conn.execute(
            text("""
                insert into thread_events(worker_session_id, discord_message_id, author_id, role, content, raw_json)
                values (:worker_session_id, :discord_message_id, :author_id, :role, :content, cast(:raw_json as jsonb))
                on conflict (discord_message_id) do nothing
            """),
            {
                "worker_session_id": worker_session_id,
                "discord_message_id": discord_message_id,
                "author_id": author_id,
                "role": role,
                "content": content,
                "raw_json": json.dumps(raw_json),
            },
        )
