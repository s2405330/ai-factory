# Legacy prototype worker retained for historical reference only.

import os
import re
import time
from pathlib import Path

from app.dispatcher import extract_text, run_openclaw_and_wait
from app.legacy.db import add_event, fetch_ready_task, update_task_status
from app.memory_client import search_memory, write_experience, write_memory

WORKER_ID = os.getenv("HOSTNAME", "controller-worker")
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL_SECONDS", "5"))
TEAM_ID = os.getenv("TEAM_ID", "default-team")
WORKSPACE_ROOT = Path("/root/.openclaw/workspace")
FILE_TARGET_RE = re.compile(r"create\s+([\w./-]+)\s+(?:with|containing)", re.IGNORECASE)


def infer_expected_artifact(task: dict) -> str | None:
    desc = task.get("description") or ""
    match = FILE_TARGET_RE.search(desc)
    if not match:
        return None
    rel = match.group(1).strip().strip("`\"")
    return str((WORKSPACE_ROOT / rel).resolve())


def build_prompt(task: dict) -> str:
    repo_cmd = ""
    if task.get("repo_subdir"):
        repo_cmd = f"cd {task['repo_subdir']}\n"

    memory_items = search_memory(
        namespaces=[f"team/{TEAM_ID}", f"agent/{task['owner_role']}"] ,
        query=task["description"],
        limit=4,
    )
    memory_block = ""
    if memory_items:
        lines = []
        for item in memory_items:
            ns = item.get("namespace", "unknown")
            content = (item.get("content") or "")[:400]
            lines.append(f"[{ns}] {content}")
        memory_block = "\nRelevant memory:\n" + "\n".join(lines) + "\n"

    return f"""
Work in the default OpenClaw workspace.
{repo_cmd}
Goal: {task['description']}
{memory_block}
Requirements:
- Modify files in place.
- Run tests if available.
- Return:
 1) what changed
 2) commands run
 3) unified diff if possible
""".strip()


def loop_forever():
    while True:
        task = fetch_ready_task(WORKER_ID)
        if not task:
            time.sleep(POLL_INTERVAL)
            continue

        try:
            add_event(task["id"], "task_started", {"worker_id": WORKER_ID})

            response = run_openclaw_and_wait(task["case_id"], task["owner_role"], build_prompt(task))
            response_status = response.get("status", "unknown")
            result_text = extract_text(response)

            add_event(
                task["id"],
                "openclaw_response",
                {
                    "response_id": response.get("id"),
                    "status": response_status,
                    "acp_session_key": response.get("acp_session_key"),
                    "acp_state": (response.get("acp_session") or {}).get("acp", {}).get("state"),
                },
            )

            if response_status != "completed":
                raise RuntimeError(f"OpenClaw response ended with status={response_status}: {result_text}")

            acp_state = (response.get("acp_session") or {}).get("acp", {}).get("state")
            if response.get("acp_session_key") and acp_state != "idle":
                raise RuntimeError(f"ACP session did not settle cleanly: state={acp_state}, result={result_text}")

            if response.get("acp_session_key") and not response.get("agent_final_text"):
                raise RuntimeError(
                    f"ACP session settled but no final transcript text was captured: {response.get('agent_transcript_path')}"
                )

            expected_artifact = infer_expected_artifact(task)
            if expected_artifact and not Path(expected_artifact).exists():
                raise RuntimeError(f"Expected artifact missing: {expected_artifact}")

            write_memory(
                f"project/{task['case_id']}",
                result_text,
                {"task_id": task["id"], "role": task["owner_role"]},
            )
            write_memory(
                f"team/{TEAM_ID}",
                result_text,
                {"task_id": task["id"], "role": task["owner_role"]},
            )
            write_memory(
                f"agent/{task['owner_role']}",
                result_text,
                {"task_id": task["id"], "role": task["owner_role"]},
            )

            write_experience(
                scope=f"team/{TEAM_ID}",
                symptom=task["description"],
                root_cause="",
                fix=result_text,
                verification="OpenClaw execution completed",
                tags=[task["owner_role"], "autonomous-coding"],
            )

            update_task_status(task["id"], "done")
            add_event(task["id"], "task_completed", {"ok": True})

        except Exception as e:
            update_task_status(task["id"], "failed", last_error=str(e))
            add_event(task["id"], "task_failed", {"exception": str(e)})

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    loop_forever()
