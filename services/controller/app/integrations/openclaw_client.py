import os

import requests

OPENCLAW_BASE_URL = os.environ["OPENCLAW_BASE_URL"].rstrip("/")
OPENCLAW_GATEWAY_TOKEN = os.environ["OPENCLAW_GATEWAY_TOKEN"]
OPENCLAW_AGENT_ID = os.getenv("OPENCLAW_AGENT_ID", "main")
OPENCLAW_ACP_AGENT_ID = os.getenv("OPENCLAW_ACP_AGENT_ID", "codex")
OPENCLAW_DISCORD_GUILD_ID = os.environ.get("OPENCLAW_DISCORD_GUILD_ID")
OPENCLAW_DISCORD_CHANNEL_ID = os.environ.get("OPENCLAW_DISCORD_CHANNEL_ID")


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {OPENCLAW_GATEWAY_TOKEN}",
        "Content-Type": "application/json",
        "x-openclaw-agent-id": OPENCLAW_AGENT_ID,
    }


def spawn_discord_acp_session(task: str) -> dict:
    payload = {
        "runtime": "acp",
        "agentId": OPENCLAW_ACP_AGENT_ID,
        "thread": True,
        "mode": "session",
        "cleanup": "keep",
        "task": task,
    }
    resp = requests.post(f"{OPENCLAW_BASE_URL}/v1/sessions/spawn", json=payload, headers=_headers(), timeout=120)
    resp.raise_for_status()
    return resp.json()


def send_to_session(session_key: str, message: str) -> dict:
    payload = {
        "sessionKey": session_key,
        "message": message,
        "timeoutSeconds": 120,
    }
    resp = requests.post(f"{OPENCLAW_BASE_URL}/v1/sessions/send", json=payload, headers=_headers(), timeout=180)
    resp.raise_for_status()
    return resp.json()


def list_threads(limit: int = 50) -> dict:
    if not OPENCLAW_DISCORD_GUILD_ID or not OPENCLAW_DISCORD_CHANNEL_ID:
        raise RuntimeError("OPENCLAW_DISCORD_GUILD_ID and OPENCLAW_DISCORD_CHANNEL_ID must be configured")
    payload = {
        "action": "thread-list",
        "channel": "discord",
        "guildId": OPENCLAW_DISCORD_GUILD_ID,
        "channelId": OPENCLAW_DISCORD_CHANNEL_ID,
        "limit": limit,
    }
    resp = requests.post(f"{OPENCLAW_BASE_URL}/v1/message", json=payload, headers=_headers(), timeout=60)
    resp.raise_for_status()
    return resp.json()


def read_thread(thread_id: str, limit: int = 20) -> dict:
    payload = {
        "action": "read",
        "channel": "discord",
        "target": thread_id,
        "limit": limit,
    }
    resp = requests.post(f"{OPENCLAW_BASE_URL}/v1/message", json=payload, headers=_headers(), timeout=60)
    resp.raise_for_status()
    return resp.json()
