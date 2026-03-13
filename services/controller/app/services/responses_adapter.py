from __future__ import annotations

import logging
import os
import time

from app.dispatcher import run_openclaw_and_wait
from app.repositories.events import add_event
from app.services.prompt_builder import build_task_prompt
from app.services.runtime_adapter import DispatchResult

TEAM_ID = os.getenv("TEAM_ID", "default-team")
logger = logging.getLogger(__name__)


class ResponsesAdapter:
    """
    Current production fallback adapter.

    It does not assume Gateway exposes /v1/sessions/* HTTP endpoints.
    Instead it uses /v1/responses and asks the main OpenClaw agent to
    internally orchestrate ACP / sessions / thread-bound workers when needed.
    """

    def dispatch_task(self, task: dict) -> DispatchResult:
        prompt = self._build_orchestration_prompt(task)
        started = time.monotonic()

        def emit_progress(payload: dict):
            try:
                add_event(
                    task["id"],
                    "dispatch_adapter_progress",
                    {
                        "transport": "responses",
                        "attempt": task.get("attempts"),
                        **payload,
                    },
                )
            except Exception:
                logger.exception(
                    "dispatch: failed to persist adapter progress task=%s phase=%s",
                    task.get("id"),
                    payload.get("phase"),
                )

        try:
            response = run_openclaw_and_wait(
                task["case_id"],
                task["owner_role"],
                prompt,
                progress_callback=emit_progress,
            )
        except Exception as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            try:
                add_event(
                    task["id"],
                    "dispatch_adapter_error",
                    {
                        "transport": "responses",
                        "attempt": task.get("attempts"),
                        "duration_ms": duration_ms,
                        "error": str(exc),
                    },
                )
            except Exception:
                logger.exception("dispatch: failed to persist adapter error for task=%s", task.get("id"))
            raise

        return DispatchResult(
            transport="responses",
            external_id=response.get("id"),
            status=response.get("status", "unknown"),
            raw=response,
        )

    def _build_orchestration_prompt(self, task: dict) -> str:
        work_prompt = build_task_prompt(task)
        return f"""
You are the OpenClaw runtime orchestrator for ai-factory.

Goal:
Use currently available OpenClaw capabilities to complete this task, even if direct external HTTP session APIs are unavailable.

Preferred execution strategy:
1. If a reusable ACP session/thread-bound Codex worker already exists for ai-factory, reuse it.
2. Otherwise create one using your internal session/tool capabilities.
3. Execute the work under /root/.openclaw/workspace/ai-factory.
4. Return a concrete completion summary.
5. If possible, write the final structured result file requested below.

Task payload:
{work_prompt}
""".strip()
