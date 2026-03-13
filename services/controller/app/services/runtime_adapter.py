from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass
class DispatchResult:
    transport: str
    external_id: str | None
    status: str
    raw: dict


class RuntimeAdapter(Protocol):
    def dispatch_task(self, task: dict) -> DispatchResult:
        ...
