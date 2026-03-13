from __future__ import annotations

from app.services.runtime_adapter import DispatchResult


class FutureACPAdapter:
    """
    Placeholder for a future ACP-native remote adapter.

    This would only make sense once ACP remote transport and run/session control
    semantics are mature enough to act as a controller-facing runtime API.
    """

    def dispatch_task(self, task: dict) -> DispatchResult:
        raise NotImplementedError("FutureACPAdapter is reserved for mature ACP remote control flows")
