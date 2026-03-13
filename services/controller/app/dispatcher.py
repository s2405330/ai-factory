# LEGACY/SHARED DISPATCH SUPPORT MODULE
# This module contains legacy-era dispatch helpers and remains in use only where explicitly referenced.
# It is not the top-level production-v1 controller flow by itself; prefer app/workers/* + current services/repositories when evolving the system.

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Callable

import requests

OPENCLAW_BASE_URL = os.environ["OPENCLAW_BASE_URL"].rstrip("/")
OPENCLAW_GATEWAY_TOKEN = os.environ["OPENCLAW_GATEWAY_TOKEN"]
OPENCLAW_AGENT_ID = os.getenv("OPENCLAW_AGENT_ID", "main")
OPENCLAW_RESULT_WAIT_SECONDS = int(os.getenv("OPENCLAW_RESULT_WAIT_SECONDS", "90"))
OPENCLAW_RESULT_POLL_SECONDS = int(os.getenv("OPENCLAW_RESULT_POLL_SECONDS", "5"))
CODEX_SESSIONS_STORE = Path(
    os.getenv("CODEX_SESSIONS_STORE", "/root/.openclaw/agents/codex/sessions/sessions.json")
)
CODEX_TRANSCRIPTS_DIR = Path(
    os.getenv("CODEX_TRANSCRIPTS_DIR", "/root/.codex/sessions")
)

ROLE_PREFIX = {
    "coder": "Run this in Codex:",
    "reviewer": "Run this in Claude:",
    "debugger": "Run this in Kiro:",
    "tester": "Run this in Codex:",
}

SESSION_KEY_RE = re.compile(r"`(agent:[^`]+)`")
FINAL_RESPONSE_STATUSES = {"completed", "failed", "cancelled", "expired"}
FINAL_ACP_SESSION_STATES = {"idle", "failed", "cancelled", "completed", "stopped"}
logger = logging.getLogger(__name__)

ProgressCallback = Callable[[dict], None]


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {OPENCLAW_GATEWAY_TOKEN}",
        "Content-Type": "application/json",
        "x-openclaw-agent-id": OPENCLAW_AGENT_ID,
    }



def _emit_progress(progress_callback: ProgressCallback | None, payload: dict):
    if progress_callback is None:
        return
    try:
        progress_callback(dict(payload))
    except Exception:
        logger.exception("openclaw: progress callback failed phase=%s", payload.get("phase"))



def _build_adapter_diagnostics(phases: list[dict], overall_elapsed_ms: int, result: dict) -> dict:
    response_id = result.get("id")
    session_key = result.get("acp_session_key")
    return {
        "overall_elapsed_ms": overall_elapsed_ms,
        "phase_count": len(phases),
        "last_phase": phases[-1].get("phase") if phases else None,
        "response_id": response_id,
        "session_key": session_key,
        "final_status": result.get("status"),
        "phases": phases,
    }



def run_openclaw(case_id: str, role: str, prompt: str, progress_callback: ProgressCallback | None = None) -> dict:
    url = f"{OPENCLAW_BASE_URL}/v1/responses"
    payload = {
        "model": f"openclaw:{OPENCLAW_AGENT_ID}",
        "user": case_id,
        "input": f"{ROLE_PREFIX.get(role, '')} {prompt}".strip(),
    }
    started = time.monotonic()
    logger.info("openclaw: responses POST start case_id=%s role=%s", case_id, role)
    _emit_progress(
        progress_callback,
        {
            "phase": "responses_post_started",
            "case_id": case_id,
            "role": role,
            "url": "/v1/responses",
        },
    )
    resp = None
    try:
        resp = requests.post(url, json=payload, headers=_headers(), timeout=900)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        status_code = getattr(resp, "status_code", None)
        logger.warning(
            "openclaw: responses POST failed case_id=%s role=%s status_code=%s elapsed_ms=%s error=%s",
            case_id,
            role,
            status_code,
            elapsed_ms,
            exc,
        )
        _emit_progress(
            progress_callback,
            {
                "phase": "responses_post_failed",
                "case_id": case_id,
                "role": role,
                "elapsed_ms": elapsed_ms,
                "http_status": status_code,
                "error": str(exc),
            },
        )
        raise
    logger.info(
        "openclaw: responses POST end case_id=%s response_id=%s status=%s elapsed_ms=%s",
        case_id,
        data.get("id"),
        data.get("status"),
        elapsed_ms,
    )
    _emit_progress(
        progress_callback,
        {
            "phase": "responses_post_completed",
            "case_id": case_id,
            "role": role,
            "elapsed_ms": elapsed_ms,
            "response_id": data.get("id"),
            "status": data.get("status"),
        },
    )
    return data



def _extract_session_key(resp: dict) -> str | None:
    text = extract_text(resp)
    match = SESSION_KEY_RE.search(text)
    return match.group(1) if match else None



def _load_codex_session_state(session_key: str) -> dict | None:
    if not CODEX_SESSIONS_STORE.exists():
        return None
    data = json.loads(CODEX_SESSIONS_STORE.read_text())
    return data.get(session_key)



def _get_codex_transcript_path(session_data: dict | None) -> Path | None:
    if not session_data:
        return None
    acp = session_data.get("acp") or {}
    transcript_path = acp.get("transcriptPath") or acp.get("transcript_path")
    if transcript_path:
        return Path(transcript_path)

    last_activity_ms = acp.get("lastActivityAt")
    if not last_activity_ms or not CODEX_TRANSCRIPTS_DIR.exists():
        return None

    candidates = sorted(CODEX_TRANSCRIPTS_DIR.rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in candidates[:20]:
        delta = abs(path.stat().st_mtime * 1000 - last_activity_ms)
        if delta <= 10 * 60 * 1000:
            return path
    return None



def _extract_final_text_from_transcript(transcript_path: Path | None) -> str | None:
    if transcript_path is None or not transcript_path.exists():
        return None

    last_text = None
    for line in transcript_path.read_text().splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue

        if item.get("type") == "event_msg" and (item.get("payload") or {}).get("type") == "task_complete":
            return (item.get("payload") or {}).get("last_agent_message")

        payload = item.get("payload") or {}
        if payload.get("type") == "message" and payload.get("role") == "assistant":
            content = payload.get("content") or []
            texts = [part.get("text") for part in content if isinstance(part, dict) and part.get("type") == "output_text" and part.get("text")]
            if texts:
                last_text = "\n".join(texts)

    return last_text



def wait_for_response_completion(
    response_id: str,
    timeout_seconds: int | None = None,
    progress_callback: ProgressCallback | None = None,
) -> dict:
    timeout_seconds = timeout_seconds or OPENCLAW_RESULT_WAIT_SECONDS
    deadline = time.time() + timeout_seconds
    url = f"{OPENCLAW_BASE_URL}/v1/responses/{response_id}"

    logger.info("openclaw: wait_for_response_completion start response_id=%s timeout_seconds=%s", response_id, timeout_seconds)
    started = time.monotonic()
    _emit_progress(
        progress_callback,
        {
            "phase": "responses_wait_started",
            "response_id": response_id,
            "timeout_seconds": timeout_seconds,
            "poll_interval_seconds": OPENCLAW_RESULT_POLL_SECONDS,
        },
    )
    last_resp = None
    while time.time() < deadline:
        resp = requests.get(url, headers=_headers(), timeout=60)
        resp.raise_for_status()
        last_resp = resp.json()
        if last_resp.get("status") in FINAL_RESPONSE_STATUSES:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            logger.info(
                "openclaw: wait_for_response_completion end response_id=%s status=%s elapsed_ms=%s",
                response_id,
                last_resp.get("status"),
                elapsed_ms,
            )
            _emit_progress(
                progress_callback,
                {
                    "phase": "responses_wait_completed",
                    "response_id": response_id,
                    "status": last_resp.get("status"),
                    "elapsed_ms": elapsed_ms,
                    "timeout_seconds": timeout_seconds,
                },
            )
            return last_resp
        time.sleep(OPENCLAW_RESULT_POLL_SECONDS)

    elapsed_ms = int((time.monotonic() - started) * 1000)
    if last_resp is not None:
        logger.warning(
            "openclaw: wait_for_response_completion timeout response_id=%s last_status=%s elapsed_ms=%s",
            response_id,
            last_resp.get("status"),
            elapsed_ms,
        )
        _emit_progress(
            progress_callback,
            {
                "phase": "responses_wait_timeout",
                "response_id": response_id,
                "last_status": last_resp.get("status"),
                "elapsed_ms": elapsed_ms,
                "timeout_seconds": timeout_seconds,
            },
        )
        return last_resp
    _emit_progress(
        progress_callback,
        {
            "phase": "responses_wait_timeout",
            "response_id": response_id,
            "last_status": None,
            "elapsed_ms": elapsed_ms,
            "timeout_seconds": timeout_seconds,
        },
    )
    raise TimeoutError(f"Timed out waiting for response {response_id}")



def wait_for_acp_session(
    session_key: str,
    timeout_seconds: int | None = None,
    progress_callback: ProgressCallback | None = None,
) -> dict | None:
    timeout_seconds = timeout_seconds or OPENCLAW_RESULT_WAIT_SECONDS
    deadline = time.time() + timeout_seconds
    last_state = None
    started = time.monotonic()
    logger.info("openclaw: wait_for_acp_session start session_key=%s timeout_seconds=%s", session_key, timeout_seconds)
    _emit_progress(
        progress_callback,
        {
            "phase": "acp_wait_started",
            "session_key": session_key,
            "timeout_seconds": timeout_seconds,
            "poll_interval_seconds": OPENCLAW_RESULT_POLL_SECONDS,
        },
    )

    while time.time() < deadline:
        session_data = _load_codex_session_state(session_key)
        if session_data is not None:
            last_state = session_data
            acp_state = session_data.get("acp", {}).get("state")
            if acp_state in FINAL_ACP_SESSION_STATES:
                elapsed_ms = int((time.monotonic() - started) * 1000)
                logger.info(
                    "openclaw: wait_for_acp_session end session_key=%s acp_state=%s elapsed_ms=%s",
                    session_key,
                    acp_state,
                    elapsed_ms,
                )
                _emit_progress(
                    progress_callback,
                    {
                        "phase": "acp_wait_completed",
                        "session_key": session_key,
                        "acp_state": acp_state,
                        "elapsed_ms": elapsed_ms,
                        "timeout_seconds": timeout_seconds,
                    },
                )
                return session_data
        time.sleep(OPENCLAW_RESULT_POLL_SECONDS)

    elapsed_ms = int((time.monotonic() - started) * 1000)
    last_acp_state = (last_state or {}).get("acp", {}).get("state") if last_state else None
    logger.warning(
        "openclaw: wait_for_acp_session timeout session_key=%s elapsed_ms=%s",
        session_key,
        elapsed_ms,
    )
    _emit_progress(
        progress_callback,
        {
            "phase": "acp_wait_timeout",
            "session_key": session_key,
            "last_acp_state": last_acp_state,
            "elapsed_ms": elapsed_ms,
            "timeout_seconds": timeout_seconds,
        },
    )
    return last_state



def run_openclaw_and_wait(case_id: str, role: str, prompt: str, progress_callback: ProgressCallback | None = None) -> dict:
    overall_started = time.monotonic()
    phases: list[dict] = []

    def emit(payload: dict):
        snapshot = dict(payload)
        phases.append(snapshot)
        _emit_progress(progress_callback, snapshot)

    initial = run_openclaw(case_id, role, prompt, progress_callback=emit)
    response_id = initial.get("id")
    if not response_id:
        result = dict(initial)
        emit(
            {
                "phase": "adapter_completed",
                "case_id": case_id,
                "response_id": None,
                "status": result.get("status"),
                "overall_elapsed_ms": int((time.monotonic() - overall_started) * 1000),
            }
        )
        result["adapter_diagnostics"] = _build_adapter_diagnostics(
            phases,
            int((time.monotonic() - overall_started) * 1000),
            result,
        )
        logger.info(
            "openclaw: run_openclaw_and_wait no_response_id case_id=%s elapsed_ms=%s",
            case_id,
            result["adapter_diagnostics"]["overall_elapsed_ms"],
        )
        return result

    final_response = initial
    if initial.get("status") not in FINAL_RESPONSE_STATUSES:
        final_response = wait_for_response_completion(
            response_id,
            progress_callback=emit,
        )

    session_key = _extract_session_key(final_response)
    if not session_key:
        result = dict(final_response)
        emit(
            {
                "phase": "adapter_completed",
                "case_id": case_id,
                "response_id": response_id,
                "status": result.get("status"),
                "overall_elapsed_ms": int((time.monotonic() - overall_started) * 1000),
            }
        )
        result["adapter_diagnostics"] = _build_adapter_diagnostics(
            phases,
            int((time.monotonic() - overall_started) * 1000),
            result,
        )
        logger.info(
            "openclaw: run_openclaw_and_wait done_without_session case_id=%s response_id=%s status=%s elapsed_ms=%s",
            case_id,
            response_id,
            result.get("status"),
            result["adapter_diagnostics"]["overall_elapsed_ms"],
        )
        return result

    acp_session = wait_for_acp_session(session_key, progress_callback=emit)
    transcript_path = _get_codex_transcript_path(acp_session)
    agent_final_text = _extract_final_text_from_transcript(transcript_path)

    result = dict(final_response)
    result["acp_session_key"] = session_key
    result["acp_session"] = acp_session
    result["agent_final_text"] = agent_final_text
    result["agent_transcript_path"] = str(transcript_path) if transcript_path else None
    emit(
        {
            "phase": "adapter_completed",
            "case_id": case_id,
            "response_id": response_id,
            "session_key": session_key,
            "status": result.get("status"),
            "overall_elapsed_ms": int((time.monotonic() - overall_started) * 1000),
            "transcript_found": bool(transcript_path),
        }
    )
    result["adapter_diagnostics"] = _build_adapter_diagnostics(
        phases,
        int((time.monotonic() - overall_started) * 1000),
        result,
    )
    logger.info(
        "openclaw: run_openclaw_and_wait done_with_session case_id=%s response_id=%s session_key=%s status=%s elapsed_ms=%s transcript=%s",
        case_id,
        response_id,
        session_key,
        result.get("status"),
        result["adapter_diagnostics"]["overall_elapsed_ms"],
        bool(transcript_path),
    )
    return result



def extract_text(resp: dict) -> str:
    if resp.get("agent_final_text"):
        return resp["agent_final_text"]
    output = resp.get("output", [])
    chunks = []
    for item in output:
        for content in item.get("content", []):
            text = content.get("text")
            if text:
                chunks.append(text)
    return "\n".join(chunks) if chunks else str(resp)
