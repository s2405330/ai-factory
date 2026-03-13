import logging
import os
import time

from app.config import DISPATCH_LEASE_SECONDS
from app.dispatcher import extract_text
from app.repositories.events import add_event
from app.repositories.tasks import complete_task, fail_task_with_retry, fetch_ready_task
from app.services.adapter_factory import get_runtime_adapter
from app.services.result_contract import ResultContractError, load_and_validate_task_result
from app.services.scope_decision_effects import evaluate_scope_decision_effects
from app.services.scope_decisions import summarize_active_scope_decisions

WORKER_ID = os.getenv("HOSTNAME", "controller-dispatcher")
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL_SECONDS", "5"))
logger = logging.getLogger(__name__)


def _classify_failure(exc: Exception) -> str:
    if isinstance(exc, ResultContractError):
        return "result_contract"
    return "runtime_error"


def _task_scope_decision_context(task: dict) -> dict:
    acceptance_criteria = task.get("acceptance_criteria") or {}
    collaboration_plan = task.get("collaboration_plan") or {}
    execution_spec = acceptance_criteria.get("execution_spec") or {}
    return dict(
        execution_spec.get("scope_decision_context")
        or collaboration_plan.get("scope_decision_context")
        or {}
    )



def _emit_scope_decision_preflight(task: dict):
    try:
        active_scope_decisions = None
        if task.get("project_id") is not None:
            active_scope_decisions = summarize_active_scope_decisions(task["project_id"], limit=10)
        scope_decision_effects = evaluate_scope_decision_effects(
            phase="execute",
            materialization_scope_context=_task_scope_decision_context(task),
            active_scope_decisions=active_scope_decisions,
        )
        if scope_decision_effects:
            add_event(
                task["id"],
                "scope_decision_preflight_evaluated",
                {
                    "phase": "execute",
                    "scope_decision_effects": scope_decision_effects,
                },
            )
    except Exception:
        logger.exception("dispatch: scope decision preflight evaluation failed for task %s", task.get("id"))



def loop_forever():
    adapter = get_runtime_adapter()
    while True:
        task = fetch_ready_task(WORKER_ID)
        if not task:
            time.sleep(POLL_INTERVAL)
            continue

        try:
            dispatch_started_at = time.monotonic()
            logger.info("dispatch: picked task id=%s case_id=%s attempt=%s", task["id"], task["case_id"], task.get("attempts"))
            add_event(
                task["id"],
                "dispatch_started",
                {
                    "attempt": task.get("attempts"),
                    "worker_id": WORKER_ID,
                    "lease_owner": task.get("lease_owner"),
                    "lease_expires_at": str(task.get("lease_expires_at")) if task.get("lease_expires_at") else None,
                    "dispatch_lease_seconds": DISPATCH_LEASE_SECONDS,
                },
            )
            _emit_scope_decision_preflight(task)
            result = adapter.dispatch_task(task)
            dispatch_duration_ms = int((time.monotonic() - dispatch_started_at) * 1000)
            logger.info(
                "dispatch: adapter=%s task=%s external_id=%s status=%s duration_ms=%s",
                result.transport,
                task["id"],
                result.external_id,
                result.status,
                dispatch_duration_ms,
            )
            adapter_diagnostics = result.raw.get("adapter_diagnostics") or {}
            add_event(
                task["id"],
                "task_dispatched",
                {
                    "transport": result.transport,
                    "external_id": result.external_id,
                    "status": result.status,
                    "duration_ms": dispatch_duration_ms,
                    "adapter_phase_count": adapter_diagnostics.get("phase_count"),
                    "adapter_overall_elapsed_ms": adapter_diagnostics.get("overall_elapsed_ms"),
                    "adapter_last_phase": adapter_diagnostics.get("last_phase"),
                },
            )
            if result.status != "completed":
                raise RuntimeError(f"runtime dispatch ended with status={result.status}")

            payload = load_and_validate_task_result(task["id"])
            if payload.get("status") != "success":
                raise ResultContractError(payload.get("summary") or "task reported failed")

            complete_task(task["id"], extract_text(result.raw), result_payload=payload)
            add_event(task["id"], "task_completed", {"transport": result.transport, "result": payload})
            logger.info("dispatch: task %s completed with result contract", task["id"])
        except Exception as exc:
            failure_kind = _classify_failure(exc)
            dispatch_duration_ms = int((time.monotonic() - dispatch_started_at) * 1000) if 'dispatch_started_at' in locals() else None
            logger.exception("dispatch: task %s failed kind=%s duration_ms=%s", task["id"], failure_kind, dispatch_duration_ms)
            retry_info = fail_task_with_retry(task["id"], str(exc))
            logger.info(
                "dispatch: task %s failure_kind=%s final_status=%s attempts=%s/%s next_retry_at=%s duration_ms=%s",
                task["id"],
                failure_kind,
                retry_info.get("status"),
                retry_info.get("attempts"),
                retry_info.get("max_attempts"),
                retry_info.get("next_retry_at"),
                dispatch_duration_ms,
            )
            add_event(
                task["id"],
                "dispatch_failed",
                {
                    "exception": str(exc),
                    "failure_kind": failure_kind,
                    "final_status": retry_info.get("status"),
                    "attempts": retry_info.get("attempts"),
                    "max_attempts": retry_info.get("max_attempts"),
                    "next_retry_at": str(retry_info.get("next_retry_at")) if retry_info.get("next_retry_at") else None,
                    "duration_ms": dispatch_duration_ms,
                },
            )

        time.sleep(POLL_INTERVAL)
