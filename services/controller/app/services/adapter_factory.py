import os

from app.services.responses_adapter import ResponsesAdapter


def get_runtime_adapter():
    name = os.getenv("RUNTIME_ADAPTER", "responses").strip().lower()
    if name == "responses":
        return ResponsesAdapter()
    raise RuntimeError(f"Unsupported RUNTIME_ADAPTER={name}")
