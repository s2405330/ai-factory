import os
import time

from app.integrations.openclaw_client import list_threads, spawn_discord_acp_session
from app.repositories.worker_sessions import create_worker_session, get_active_worker_session

PROJECT_ID = os.getenv("PROJECT_ID", "ai-factory")
ENVIRONMENT = os.getenv("ENVIRONMENT", "prod")
AGENT_TYPE = os.getenv("AGENT_TYPE", "codex")
OPENCLAW_DISCORD_CHANNEL_ID = os.environ.get("OPENCLAW_DISCORD_CHANNEL_ID", "")
OPENCLAW_DISCORD_GUILD_ID = os.environ.get("OPENCLAW_DISCORD_GUILD_ID", "")


def _find_thread_for_session(session_key: str, retries: int = 12, sleep_seconds: int = 5) -> str | None:
    display_name = f"g-agent-codex-acp-{session_key.split(':')[-1]}"
    for _ in range(retries):
        data = list_threads(limit=50)
        threads = ((data or {}).get("threads") or {}).get("threads") or []
        for thread in threads:
            if thread.get("id") and (thread.get("name") == "🤖 codex" or display_name in (thread.get("name") or "")):
                if thread.get("parent_id") == OPENCLAW_DISCORD_CHANNEL_ID:
                    return thread["id"]
        time.sleep(sleep_seconds)
    return None


def ensure_worker_session() -> dict:
    existing = get_active_worker_session(PROJECT_ID, ENVIRONMENT, AGENT_TYPE)
    if existing:
        return existing

    spawn = spawn_discord_acp_session(
        "Work in the default OpenClaw workspace. Stay ready for follow-up tasks under /root/.openclaw/workspace/ai-factory and report results in the Discord thread."
    )
    session_key = spawn["childSessionKey"]
    thread_id = _find_thread_for_session(session_key)
    if not thread_id:
        raise RuntimeError(f"Failed to resolve Discord thread for session {session_key}")

    return create_worker_session(
        project_id=PROJECT_ID,
        env=ENVIRONMENT,
        agent_type=AGENT_TYPE,
        openclaw_session_key=session_key,
        discord_thread_id=thread_id,
        discord_channel_id=OPENCLAW_DISCORD_CHANNEL_ID,
        discord_guild_id=OPENCLAW_DISCORD_GUILD_ID,
    )
