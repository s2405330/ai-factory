import logging
import os
import time

from sqlalchemy import text

from app.repositories.db import get_conn
from app.repositories.events import add_event
from app.repositories.tasks import complete_task, fail_task_with_retry
from app.repositories.worker_sessions import get_active_worker_session
from app.services.result_collector import collect_task_result
from app.services.result_contract import ResultContractError, load_and_validate_task_result
from app.services.session_manager import AGENT_TYPE, ENVIRONMENT, PROJECT_ID

POLL_INTERVAL = int(os.getenv("RECONCILE_INTERVAL_SECONDS", "10"))
logger = logging.getLogger(__name__)


def _load_open_tasks():
    with get_conn() as conn:
        rows = conn.execute(
            text("""
                select *
                from tasks
                where status in ('running', 'dispatched', 'waiting_result')
                order by updated_at asc
            """)
        ).mappings().all()
        return [dict(r) for r in rows]


def _load_recent_failed_tasks():
    with get_conn() as conn:
        rows = conn.execute(
            text("""
                select *
                from tasks
                where status in ('failed', 'failed_retryable', 'failed_permanent')
                  and updated_at > now() - interval '30 minutes'
                order by updated_at desc
            """)
        ).mappings().all()
        return [dict(r) for r in rows]


def _load_stale_dispatching_tasks():
    with get_conn() as conn:
        rows = conn.execute(
            text("""
                select *
                from tasks
                where status = 'dispatching'
                  and lease_expires_at is not null
                  and lease_expires_at < now()
                order by lease_expires_at asc
            """)
        ).mappings().all()
        return [dict(r) for r in rows]


def _repair_from_result_file(task: dict):
    try:
        payload = load_and_validate_task_result(task["id"], wait_seconds=1, poll_seconds=1)
    except ResultContractError as exc:
        logger.info("reconcile: task %s has no repairable result yet: %s", task["id"], exc)
        return False
    if payload.get("status") != "success":
        logger.info("reconcile: task %s result exists but status=%s", task["id"], payload.get("status"))
        return False
    complete_task(task["id"], payload.get("summary", ""), result_payload=payload)
    add_event(task["id"], "task_repaired_from_result_file", {"result": payload})
    logger.info("reconcile: task %s repaired from result file", task["id"])
    return True


def loop_forever():
    while True:
        try:
            worker_session = get_active_worker_session(PROJECT_ID, ENVIRONMENT, AGENT_TYPE)
            open_tasks = _load_open_tasks() if worker_session else []
            failed_tasks = _load_recent_failed_tasks()
            stale_dispatching_tasks = _load_stale_dispatching_tasks()
            logger.info(
                "reconcile: worker_session=%s open_tasks=%s failed_tasks=%s stale_dispatching=%s",
                bool(worker_session),
                len(open_tasks),
                len(failed_tasks),
                len(stale_dispatching_tasks),
            )
            if worker_session:
                for task in open_tasks:
                    collect_task_result(task, worker_session)
            for task in stale_dispatching_tasks:
                retry_info = fail_task_with_retry(task["id"], "dispatch timed out while task remained in dispatching after lease expiry")
                add_event(
                    task["id"],
                    "dispatch_timeout_recovered",
                    {
                        "final_status": retry_info.get("status"),
                        "attempts": retry_info.get("attempts"),
                        "max_attempts": retry_info.get("max_attempts"),
                        "next_retry_at": str(retry_info.get("next_retry_at")) if retry_info.get("next_retry_at") else None,
                        "lease_owner": task.get("lease_owner"),
                        "lease_expires_at": str(task.get("lease_expires_at")) if task.get("lease_expires_at") else None,
                    },
                )
                logger.warning(
                    "reconcile: task %s recovered from stale dispatching final_status=%s attempts=%s/%s next_retry_at=%s",
                    task["id"],
                    retry_info.get("status"),
                    retry_info.get("attempts"),
                    retry_info.get("max_attempts"),
                    retry_info.get("next_retry_at"),
                )
            for task in failed_tasks:
                repaired = _repair_from_result_file(task)
                if not repaired:
                    logger.info("reconcile: task %s skipped repair this iteration status=%s", task["id"], task.get("status"))
        except Exception:
            logger.exception("reconcile loop iteration failed")
        time.sleep(POLL_INTERVAL)
