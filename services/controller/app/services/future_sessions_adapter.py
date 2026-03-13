from __future__ import annotations

from app.services.runtime_adapter import DispatchResult


class FutureSessionsAdapter:
    """
    Placeholder for a future direct Gateway orchestration adapter.

    Intended target capabilities:
    - create/reuse worker session
    - send follow-up to persistent session
    - read thread/run events directly
    - stop/cancel/reconcile sessions

    This adapter is intentionally not implemented until OpenClaw exposes a
    stable external HTTP orchestration surface for sessions/messages.
    """

    def dispatch_task(self, task: dict) -> DispatchResult:
        raise NotImplementedError("FutureSessionsAdapter requires a stable public sessions API")
