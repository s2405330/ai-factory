import json
from pathlib import Path

from app.services.scope_decision_effects import build_scope_warning_record

WORKSPACE_ROOT = Path("/root/.openclaw/workspace")
PROJECT_ROOT = WORKSPACE_ROOT / "ai-factory"


def _replace_task_id_placeholder(value, task_id: int):
    if isinstance(value, str):
        return value.replace("<task_id>", str(task_id))
    if isinstance(value, list):
        return [_replace_task_id_placeholder(item, task_id) for item in value]
    if isinstance(value, dict):
        return {
            key: _replace_task_id_placeholder(item, task_id)
            for key, item in value.items()
        }
    return value


def _render_json_block(value) -> str:
    return json.dumps(value, indent=2, sort_keys=True)



def _render_live_apply_split_block(
    execution_spec: dict | None,
    execution_handoff: dict | None,
    apply_followup: dict | None,
) -> str:
    for payload in (execution_spec, execution_handoff, apply_followup):
        live_apply_split = payload.get("live_apply_split") if isinstance(payload, dict) else None
        if isinstance(live_apply_split, dict):
            return f"""

Live apply separation:
{_render_json_block(live_apply_split)}
""".rstrip()
    return ""



def _render_scope_warning_block(
    execution_spec: dict | None,
    execution_handoff: dict | None,
    apply_followup: dict | None,
) -> str:
    execution_effects = execution_spec.get("scope_decision_effects") if isinstance(execution_spec, dict) else None
    if execution_effects is None and isinstance(execution_handoff, dict):
        execution_effects = execution_handoff.get("scope_decision_effects")
    apply_effects = apply_followup.get("scope_decision_effects") if isinstance(apply_followup, dict) else None

    warnings = []
    for source, source_label, effects in [
        ("execution", "Execution boundary", execution_effects),
        ("apply_followup", "Apply follow-up", apply_effects),
    ]:
        record = build_scope_warning_record(source=source, source_label=source_label, effects=effects)
        if record:
            warnings.append(record)

    if not warnings:
        return ""

    lines = ["", "Non-blocking scope decision warnings:"]
    for warning in warnings:
        lines.append(f"- {warning['source_label']}: {warning['summary']}")
        for decision in warning.get("top_decisions") or []:
            label = decision.get("title") or decision.get("decision_key") or "unnamed decision"
            directive = decision.get("directive") or decision.get("hint")
            if directive:
                lines.append(f"  - {label}: {directive}")
    return "\n".join(lines)



def build_task_prompt(task: dict) -> str:
    repo_subdir = task.get("repo_subdir") or "ai-factory"
    workdir = WORKSPACE_ROOT / repo_subdir
    task_id = task["id"]
    result_file = PROJECT_ROOT / "task-results" / f"{task_id}.json"
    acceptance_criteria = task.get("acceptance_criteria") or {}
    collaboration_plan = task.get("collaboration_plan") or {}
    execution_spec = _replace_task_id_placeholder(acceptance_criteria.get("execution_spec"), task_id)
    execution_handoff = _replace_task_id_placeholder(collaboration_plan.get("execution_handoff"), task_id)
    apply_followup = _replace_task_id_placeholder(
        acceptance_criteria.get("apply_followup") or collaboration_plan.get("apply_followup"),
        task_id,
    )

    spec_block = ""
    if execution_spec:
        spec_block = f"""

Frozen execution spec:
{_render_json_block(execution_spec)}
""".rstrip()

    intake_block = ""
    if execution_handoff:
        intake_block = f"""

Task intake contract:
{_render_json_block(execution_handoff)}
""".rstrip()

    apply_block = ""
    if apply_followup:
        apply_block = f"""

Apply follow-up contract:
{_render_json_block(apply_followup)}
""".rstrip()

    live_apply_split_block = _render_live_apply_split_block(execution_spec, execution_handoff, apply_followup)
    scope_warning_block = _render_scope_warning_block(execution_spec, execution_handoff, apply_followup)

    return f"""
Work only inside:
{workdir}

Task ID: {task_id}

Goal:
{task['description']}
{scope_warning_block}
{spec_block}
{intake_block}
{apply_block}
{live_apply_split_block}

Requirements:
- Make changes only inside the working directory.
- Do not modify files outside {workdir}.
- Run relevant verification if available.
- If the task changes controller runtime code, do not rebuild/restart the controller, Docker Compose stack, or OpenClaw as part of the task unless the task explicitly requires a live restart/apply step.
- For controller self-modification tasks, prefer code changes + result file completion first; live rebuild/apply should be treated as a separate follow-up step unless explicitly requested.
- At the end, output a structured result block exactly like this:
BEGIN_TASK_RESULT
{{
  "task_id": "{task_id}",
  "status": "success|failed",
  "summary": "...",
  "changed_files": ["..."],
  "artifacts": ["..."]
}}
END_TASK_RESULT
- Also write the same JSON to:
{result_file}
- The result file is required for task completion.
- Ensure `task_id` exactly matches `{task_id}`.
""".strip()
