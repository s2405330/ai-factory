import threading
import uuid
from copy import deepcopy
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Query

from app.config import DISPATCH_LEASE_SECONDS, setup_logging
from pydantic import BaseModel, Field

from app.planner import create_case
from app.repositories.approvals import (
    create_approval_request,
    decide_approval_request,
    list_approval_requests,
)
from app.repositories.observability import (
    fetch_dead_letter,
    fetch_operator_summary,
    fetch_retry_queue,
    fetch_recent_failures,
    fetch_recent_repairs,
    fetch_task_investigation,
)
from app.repositories.projects import (
    create_task_role_assignment,
    add_project_event,
    compute_project_control_status,
    create_milestone,
    create_project,
    create_project_plan,
    create_project_spec,
    ensure_plan_milestones,
    get_project,
    list_plan_tasks,
    list_project_events,
    list_project_plans,
    list_project_role_profiles,
    list_project_specs,
    list_project_tasks,
    list_plan_milestones,
    list_task_role_assignments,
    list_projects,
    sync_project_status,
    update_project_plan_json,
    upsert_project_role_profile,
)
from app.repositories.tasks import create_task, create_task_dependency, set_task_board_lane
from app.services.clarification_items import (
    answer_clarification_item_service,
    create_clarification_item_service,
    create_clarification_link_service,
    delete_clarification_link_service,
    get_clarification_item_service,
    list_clarification_item_events_service,
    list_clarification_items_service,
    list_clarification_links_service,
    patch_clarification_item_service,
)
from app.services.scope_decisions import (
    create_scope_decision_service,
    get_scope_decision_service,
    list_scope_decision_events_service,
    list_scope_decisions_service,
    patch_scope_decision_service,
    summarize_active_scope_decisions,
)
from app.services.scope_decision_effects import build_scope_warning_record, evaluate_scope_decision_effects
from app.services.project_planner import (
    build_clarify_draft,
    build_clarify_revision,
    build_materialization_guard,
    build_plan_draft,
    build_plan_revision,
    generate_clarification_questions,
    summarize_clarification_loop,
    summarize_clarify_revision,
    summarize_plan_revision,
)
from app.workers.dispatcher_loop import loop_forever as dispatcher_loop
from app.workers.reconcile_loop import loop_forever as reconcile_loop
from app.workers.thread_ingest_loop import loop_forever as thread_ingest_loop

app = FastAPI()

ROLE_SEQUENCE = ("orchestrator", "executor", "reviewer", "tester")
ROLE_DETAILS = {
    "orchestrator": {
        "display_name": "Orchestrator",
        "responsibility": "Clarifies scope, drafts plans, and coordinates milestone execution.",
    },
    "executor": {
        "display_name": "Executor",
        "responsibility": "Implements the coding-heavy milestone work.",
    },
    "reviewer": {
        "display_name": "Reviewer",
        "responsibility": "Reviews milestone outputs before sign-off.",
    },
    "tester": {
        "display_name": "Tester",
        "responsibility": "Verifies milestone behavior and records apply/verify outcomes.",
    },
}
APPLY_FOLLOWUP_RUNBOOK_PATH = "docs/controller-apply-runbook.md"
TASK_VERIFICATION_ARTIFACT_TEMPLATE = "task-results/<task_id>-verification.txt"
EXECUTION_TASK_CLASS_PROFILES = {
    "spec-freeze/doc-alignment": {
        "change_surface": [
            "Planner/template wording that freezes or aligns the Phase 1 execution contract.",
            "Docs and task-result artifacts that explain or verify the frozen planning-layer boundary.",
        ],
        "success_criteria": [
            "The frozen execution contract stays explicit and aligned across the planning-layer code/docs touched by this milestone.",
            "The work does not widen Phase 1 scope beyond the frozen planning-layer boundary.",
        ],
        "verification_expectations": [
            "Use source inspection or targeted static checks to prove the frozen execution contract remained aligned.",
            f"Record the verification note at {TASK_VERIFICATION_ARTIFACT_TEMPLATE} when a note is produced.",
        ],
        "live_apply_posture": "Do not rebuild/restart/apply during this task; live apply remains a separate follow-up unless explicitly requested.",
    },
    "planning-layer implementation": {
        "change_surface": [
            "Project/spec/plan/milestone schema or persistence.",
            "Planning-layer API/model/repository behavior.",
            "Planner/template logic that improves clarify/plan drafts or milestone materialization without changing the execution kernel contract.",
        ],
        "success_criteria": [
            "The planning-layer behavior for this milestone is implemented without changing the execution-kernel contract.",
            "Repository evidence and result artifacts stay inside the frozen Phase 1 change surface.",
        ],
        "verification_expectations": [
            "Use source inspection or targeted static checks before claiming completion.",
            f"Record the verification note at {TASK_VERIFICATION_ARTIFACT_TEMPLATE} when a note is produced.",
        ],
        "live_apply_posture": "Prefer code/doc changes plus result-file completion first; live apply stays deferred to a separate follow-up unless explicitly requested.",
    },
}


def _normalize_role_map(primary: dict | None, fallback: dict | None = None) -> dict[str, str]:
    role_map: dict[str, str] = {}
    fallback = fallback or {}
    primary = primary or {}

    for role_key in ROLE_SEQUENCE:
        agent_name = primary.get(role_key, fallback.get(role_key))
        if agent_name is None and role_key == "orchestrator":
            agent_name = "openclaw"
        if agent_name is None and role_key == "executor":
            agent_name = "codex"
        if agent_name:
            role_map[role_key] = agent_name
    return role_map


def _normalize_role_profiles(raw_profiles: list | None, role_map: dict[str, str]) -> list[dict]:
    profiles: dict[str, dict] = {}

    for role_key in ROLE_SEQUENCE:
        default_agent = role_map.get(role_key)
        if role_key in {"orchestrator", "executor"} or default_agent:
            details = ROLE_DETAILS.get(role_key, {})
            profiles[role_key] = {
                "role_key": role_key,
                "display_name": details.get("display_name", role_key.replace("_", " ").title()),
                "default_agent": default_agent,
                "responsibility": details.get("responsibility"),
                "config": {},
            }

    for raw_profile in raw_profiles or []:
        if not isinstance(raw_profile, dict):
            continue
        role_key = raw_profile.get("role_key")
        if not role_key:
            continue

        profile = profiles.get(
            role_key,
            {
                "role_key": role_key,
                "display_name": role_key.replace("_", " ").title(),
                "default_agent": role_map.get(role_key),
                "responsibility": None,
                "config": {},
            },
        )

        if raw_profile.get("display_name") is not None:
            profile["display_name"] = raw_profile["display_name"]
        if raw_profile.get("default_agent") is not None:
            profile["default_agent"] = raw_profile["default_agent"]
        elif profile.get("default_agent") is None:
            profile["default_agent"] = role_map.get(role_key)
        if raw_profile.get("responsibility") is not None:
            profile["responsibility"] = raw_profile["responsibility"]
        if isinstance(raw_profile.get("config"), dict):
            profile["config"] = raw_profile["config"]

        profiles[role_key] = profile

    ordered_keys = list(ROLE_SEQUENCE) + sorted(key for key in profiles if key not in ROLE_SEQUENCE)
    return [profiles[key] for key in ordered_keys if key in profiles]


def _is_apply_followup_step(milestone_title: str | None, board_lane: str | None, requires_approval: bool) -> bool:
    if board_lane == "apply_pending" or requires_approval:
        return True
    return "apply" in (milestone_title or "").lower()


def _build_live_apply_split_contract(task_class: str, verification_artifact: str) -> dict | None:
    if task_class == "planning-layer implementation":
        return {
            "mode": "separate_followup",
            "applies_to": "controller_runtime_changes",
            "code_completion_phase": {
                "owned_by_this_task": True,
                "completion_rule": "Repository changes, verification evidence, and task result completion without requiring a live rebuild/restart.",
                "verification_artifact": verification_artifact,
            },
            "live_apply_phase": {
                "owned_by_this_task": False,
                "task_class": "apply follow-up",
                "approval_kind": "apply",
                "runbook_path": APPLY_FOLLOWUP_RUNBOOK_PATH,
                "default_policy": "Handle live rebuild/restart/apply later as a separate operator-controlled step when runtime changes need to go live.",
            },
        }
    if task_class == "apply follow-up":
        return {
            "mode": "separate_followup",
            "applies_to": "controller_runtime_changes",
            "code_completion_phase": {
                "owned_by_this_task": False,
                "completion_rule": "Implementation/code completion should already be recorded before this apply step starts.",
            },
            "live_apply_phase": {
                "owned_by_this_task": True,
                "task_class": "apply follow-up",
                "approval_kind": "apply",
                "runbook_path": APPLY_FOLLOWUP_RUNBOOK_PATH,
                "verification_artifact": verification_artifact,
                "completion_rule": "Run the approved live apply/rebuild/restart step and record the exact post-apply verification performed.",
            },
        }
    return None



def _build_apply_followup_contract(
    *,
    project_key: str | None = None,
    milestone_title: str | None = None,
    task_id: int | None = None,
) -> dict:
    verification_artifact = f"task-results/{task_id}-verification.txt" if task_id is not None else "task-results/<task_id>-verification.txt"
    label_parts = [part for part in [project_key, milestone_title] if part]
    deliverable_target = " / ".join(label_parts) if label_parts else "the apply milestone"
    return {
        "deliverable": f"Execute the separately approved live apply/rebuild/deployment follow-up for {deliverable_target}.",
        "task_class": "apply follow-up",
        "change_surface": "Live apply/rebuild/deployment plus post-change verification only; do not expand planning-layer scope during this step.",
        "verification_artifact": verification_artifact,
        "live_apply_posture": "Explicit separate controlled step after implementation completion.",
        "live_apply_split": _build_live_apply_split_contract("apply follow-up", verification_artifact),
        "runbook_path": APPLY_FOLLOWUP_RUNBOOK_PATH,
        "completion_requirements": [
            "Record the exact live apply/rebuild/deployment command that ran, or state that live apply stayed deferred.",
            "Record the exact post-apply verification checks that actually ran.",
            "Keep the verification note at the stated task-results path.",
        ],
    }


def _scope_confirmation_required(effects: dict | None) -> bool:
    return bool(isinstance(effects, dict) and effects.get("enforcement_level") == "confirmation_required")



def _scope_confirmation_detail(effects: dict | None) -> str | None:
    if not _scope_confirmation_required(effects):
        return None

    decision_notes = []
    for decision in list(effects.get("matching_decisions") or [])[:2]:
        label = decision.get("title") or decision.get("decision_key") or decision.get("decision_type") or "scope decision"
        directive = decision.get("directive") or decision.get("summary") or decision.get("hint")
        if directive and directive != label:
            decision_notes.append(f"{label}: {directive}")
        else:
            decision_notes.append(label)

    detail = "Explicit confirmation is required before this apply step proceeds"
    summary = effects.get("summary")
    if summary:
        detail += f". {summary}"
    if decision_notes:
        detail += f" Key decisions: {'; '.join(decision_notes)}."
    return detail



def _apply_followup_detail(contract: dict) -> str:
    detail = (
        f"Separate controlled apply follow-up after implementation completion. Use {contract['runbook_path']} and record the exact live apply "
        f"and post-change verification in {contract['verification_artifact']}."
    )
    confirmation_detail = _scope_confirmation_detail((contract or {}).get("scope_decision_effects"))
    if confirmation_detail:
        detail = f"{detail} {confirmation_detail}"
    return detail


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


def _resolve_task_contract_view(task_id: int, acceptance_criteria: dict | None, collaboration_plan: dict | None) -> tuple[dict | None, dict | None, dict | None]:
    acceptance_criteria = acceptance_criteria or {}
    collaboration_plan = collaboration_plan or {}
    execution_spec = _replace_task_id_placeholder(acceptance_criteria.get("execution_spec"), task_id)
    execution_handoff = _replace_task_id_placeholder(collaboration_plan.get("execution_handoff"), task_id)
    apply_followup = _replace_task_id_placeholder(
        acceptance_criteria.get("apply_followup") or collaboration_plan.get("apply_followup"),
        task_id,
    )
    return execution_spec, execution_handoff, apply_followup



def _task_live_apply_split(execution_spec: dict | None, execution_handoff: dict | None, apply_followup: dict | None) -> dict | None:
    for payload in (execution_spec, execution_handoff, apply_followup):
        if isinstance(payload, dict) and isinstance(payload.get("live_apply_split"), dict):
            return deepcopy(payload["live_apply_split"])
    return None



def _project_task_view(task: dict) -> dict:
    task_view = dict(task)
    task_view["acceptance_criteria"] = _replace_task_id_placeholder(
        task_view.get("acceptance_criteria"),
        task_view["task_id"],
    )
    task_view["collaboration_plan"] = _replace_task_id_placeholder(
        task_view.get("collaboration_plan"),
        task_view["task_id"],
    )
    execution_spec, execution_handoff, apply_followup = _resolve_task_contract_view(
        task_view["task_id"],
        task_view.get("acceptance_criteria"),
        task_view.get("collaboration_plan"),
    )
    task_view["execution_spec"] = execution_spec
    task_view["execution_handoff"] = execution_handoff
    task_view["apply_followup"] = apply_followup
    task_view["live_apply_split"] = _task_live_apply_split(execution_spec, execution_handoff, apply_followup)
    task_view["scope_warnings"] = _task_scope_warnings(execution_spec, execution_handoff, apply_followup)
    return task_view


def _task_class_for_milestone(milestone_title: str | None, apply_followup_step: bool) -> str:
    if apply_followup_step:
        return "apply follow-up"
    lowered = (milestone_title or "").lower()
    if "clarify" in lowered or "scope" in lowered or "spec" in lowered:
        return "spec-freeze/doc-alignment"
    return "planning-layer implementation"


def _base_execution_scope(spec_json: dict | None) -> dict:
    spec_json = spec_json or {}
    execution_spec = spec_json.get("execution_spec") or {}
    scope = deepcopy(execution_spec.get("scope") or {})
    if not scope:
        scope = {
            "goal": spec_json.get("clarified_goal") or spec_json.get("raw_goal") or "",
            "in_scope": list(spec_json.get("in_scope") or []),
            "out_of_scope": list(spec_json.get("out_of_scope") or []),
        }
    else:
        scope["in_scope"] = list(scope.get("in_scope") or [])
        scope["out_of_scope"] = list(scope.get("out_of_scope") or [])
    return scope


def _build_task_execution_contract(
    *,
    spec_json: dict | None,
    project_title: str,
    project_key: str,
    milestone_title: str,
    milestone_description: str | None,
    apply_followup_contract: dict | None,
) -> dict:
    task_class = _task_class_for_milestone(milestone_title, apply_followup_contract is not None)
    base_execution_spec = (spec_json or {}).get("execution_spec") or {}
    base_execution_handoff = (spec_json or {}).get("execution_handoff") or {}
    verification_expectations = list(
        (base_execution_spec.get("verification_artifact") or {}).get("expectations") or []
    )

    if apply_followup_contract is not None:
        change_surface = [apply_followup_contract["change_surface"]]
        success_criteria = list(apply_followup_contract.get("completion_requirements") or [])
        verification_expectations.extend(success_criteria)
        live_apply_posture = apply_followup_contract["live_apply_posture"]
        verification_artifact_path = apply_followup_contract["verification_artifact"]
    else:
        profile = EXECUTION_TASK_CLASS_PROFILES[task_class]
        change_surface = list(profile["change_surface"])
        success_criteria = list(profile["success_criteria"])
        verification_expectations.extend(profile["verification_expectations"])
        live_apply_posture = profile["live_apply_posture"]
        verification_artifact_path = TASK_VERIFICATION_ARTIFACT_TEMPLATE

    scope = _base_execution_scope(spec_json)
    milestone_focus = milestone_description or f"Complete the {milestone_title} milestone for project {project_title}."
    if milestone_focus not in scope["in_scope"]:
        scope["in_scope"].append(milestone_focus)

    execution_spec = {
        "scope": scope,
        "constraints": list(base_execution_spec.get("constraints") or list((spec_json or {}).get("constraints") or [])),
        "success_criteria": success_criteria,
        "task_class": task_class,
        "change_surface": change_surface,
        "verification_artifact": {
            "path": verification_artifact_path,
            "path_pattern": verification_artifact_path,
            "expectations": verification_expectations,
        },
        "live_apply_posture": live_apply_posture,
    }
    execution_handoff = {
        "deliverable": f"{project_key} / {milestone_title}: {milestone_focus}",
        "task_class": task_class,
        "change_surface": change_surface,
        "verification_artifact": verification_artifact_path,
        "live_apply_posture": live_apply_posture,
        "revision_triggers": list(base_execution_handoff.get("revision_triggers") or []),
    }
    live_apply_split = None
    if apply_followup_contract is not None:
        live_apply_split = deepcopy(
            apply_followup_contract.get("live_apply_split")
            or _build_live_apply_split_contract(task_class, verification_artifact_path)
        )
    else:
        live_apply_split = _build_live_apply_split_contract(task_class, verification_artifact_path)
    if live_apply_split is not None:
        execution_spec["live_apply_split"] = deepcopy(live_apply_split)
        execution_handoff["live_apply_split"] = deepcopy(live_apply_split)
    return {
        "execution_spec": execution_spec,
        "execution_handoff": execution_handoff,
    }


def _persist_project_role_profiles(project_id: int, role_profiles: list[dict]) -> list[dict]:
    persisted = []
    for profile in role_profiles:
        persisted.append(
            upsert_project_role_profile(
                project_id=project_id,
                role_key=profile["role_key"],
                display_name=profile["display_name"],
                default_agent=profile.get("default_agent"),
                responsibility=profile.get("responsibility"),
                config=profile.get("config") or {},
            )
        )
    return persisted


def _build_plan_role_context(plan_json: dict, fallback_role_map: dict | None = None) -> tuple[dict[str, str], list[dict]]:
    role_map = _normalize_role_map(plan_json.get("roles"), fallback_role_map)
    role_profiles = _normalize_role_profiles(plan_json.get("role_profiles"), role_map)
    return role_map, role_profiles


def _require_project_task(project_id: int, task_id: int) -> dict:
    for task in list_project_tasks(project_id):
        if task["task_id"] == task_id:
            return task
    raise HTTPException(status_code=404, detail=f"task not found for project: {task_id}")



def _require_project_spec(project_id: int, spec_id: int) -> dict:
    for spec in list_project_specs(project_id):
        if spec["id"] == spec_id:
            return spec
    raise HTTPException(status_code=404, detail=f"spec not found for project: {spec_id}")



def _require_project_plan(project_id: int, plan_id: int) -> dict:
    for plan in list_project_plans(project_id):
        if plan["id"] == plan_id:
            return plan
    raise HTTPException(status_code=404, detail=f"plan not found for project: {plan_id}")



def _build_active_scope_decision_summary(project_id: int) -> dict:
    return summarize_active_scope_decisions(project_id, limit=10)



def _active_scope_decisions_note(active_scope_decisions: dict | None) -> str | None:
    active_scope_decisions = active_scope_decisions or {}
    latest_decisions = list(active_scope_decisions.get("latest_decisions") or [])
    if not latest_decisions:
        return None

    fragments = []
    for decision in latest_decisions[:3]:
        label = decision.get("title") or decision.get("decision_key") or "unnamed decision"
        phase = decision.get("applies_to_phase") or "all"
        fragments.append(f"{label} [{phase}, {decision.get('status') or 'accepted'}]")

    remaining = active_scope_decisions.get("count", len(latest_decisions)) - len(fragments)
    suffix = f"; +{remaining} more" if remaining > 0 else ""
    return "Read-only scope decision context: " + "; ".join(fragments) + suffix + ". This does not block materialization."



def _compact_scope_decision_record(decision: dict) -> dict:
    return {
        "decision_key": decision.get("decision_key"),
        "title": decision.get("title"),
        "summary": decision.get("summary"),
        "decision_type": decision.get("decision_type"),
        "status": decision.get("status"),
        "applies_to_phase": decision.get("applies_to_phase"),
        "source_clarification_item_id": decision.get("source_clarification_item_id"),
    }



def _materialization_scope_decision_context(plan_json: dict | None, active_scope_decisions: dict | None) -> dict | None:
    plan_json = plan_json or {}
    active_scope_decisions = active_scope_decisions or {}
    planned_context = plan_json.get("scope_decision_context") or {}
    planner_semantics = plan_json.get("planner_semantics") or {}
    planner_guidance = planned_context.get("planner_guidance") or {}

    active_decisions = list(planned_context.get("active_decisions") or active_scope_decisions.get("latest_decisions") or [])
    summary = planner_semantics.get("scope_decision_summary") or _active_scope_decisions_note(active_scope_decisions)
    decision_types = list(planner_semantics.get("decision_types") or planner_guidance.get("decision_types") or [])

    if not active_decisions and not summary and not decision_types:
        return None

    context = {
        "decision_count": planned_context.get("decision_count", active_scope_decisions.get("count", len(active_decisions))),
        "accepted_count": planned_context.get("accepted_count", active_scope_decisions.get("accepted_count", 0)),
        "applied_count": planned_context.get("applied_count", active_scope_decisions.get("applied_count", 0)),
        "decision_types": decision_types,
        "scope_decision_summary": summary,
        "active_decisions": [_compact_scope_decision_record(decision) for decision in active_decisions[:5]],
        "non_blocking": True,
        "enforcement": "informational_only",
    }

    by_phase = dict(planned_context.get("by_phase") or active_scope_decisions.get("by_phase") or {})
    if by_phase:
        context["by_phase"] = by_phase
    by_type = dict(planned_context.get("by_type") or active_scope_decisions.get("by_type") or {})
    if by_type:
        context["by_type"] = by_type

    return context



def _scope_decision_effects_for_phase(
    project_id: int,
    *,
    phase: str,
    plan: dict | None = None,
    milestone: dict | None = None,
    task: dict | None = None,
    active_scope_decisions: dict | None = None,
) -> dict | None:
    del project_id, milestone, task
    plan_json = (plan or {}).get("plan_json") or {}
    scope_decision_context = _materialization_scope_decision_context(plan_json, active_scope_decisions)
    if not scope_decision_context and not active_scope_decisions:
        return None
    return evaluate_scope_decision_effects(
        phase=phase,
        materialization_scope_context=scope_decision_context,
        planner_semantics=plan_json.get("planner_semantics") or {},
        active_scope_decisions=active_scope_decisions,
    )



def _collect_scope_warning_records(entries: list[tuple[str, str, dict | None]]) -> list[dict]:
    warnings = []
    seen = set()
    for source, source_label, effects in entries:
        record = build_scope_warning_record(source=source, source_label=source_label, effects=effects)
        if not record:
            continue
        dedupe_key = (record.get("source"), tuple(record.get("decision_keys") or []), tuple(record.get("effect_codes") or []))
        if dedupe_key in seen:
            continue
        warnings.append(record)
        seen.add(dedupe_key)
    return warnings



def _task_scope_warnings(execution_spec: dict | None, execution_handoff: dict | None, apply_followup: dict | None) -> list[dict]:
    execution_effects = None
    if isinstance(execution_spec, dict):
        execution_effects = execution_spec.get("scope_decision_effects")
    if execution_effects is None and isinstance(execution_handoff, dict):
        execution_effects = execution_handoff.get("scope_decision_effects")
    apply_effects = apply_followup.get("scope_decision_effects") if isinstance(apply_followup, dict) else None
    return _collect_scope_warning_records(
        [
            ("execution", "Execution boundary", execution_effects),
            ("apply_followup", "Apply follow-up", apply_effects),
        ]
    )



def _build_clarification_state(project_id: int, spec: dict | None) -> dict:
    spec = spec or {}
    spec_json = spec.get("spec_json") or {}
    loop = spec_json.get("clarification_loop") or {}
    questions = loop.get("questions") or []
    open_questions = [q for q in questions if q.get("status") != "answered"]
    answered_questions = [q for q in questions if q.get("status") == "answered"]
    loop_summary = summarize_clarification_loop(spec_json)
    active_scope_decisions = _build_active_scope_decision_summary(project_id)
    return {
        "project_id": project_id,
        "spec_id": spec.get("id"),
        "spec_version": spec.get("version"),
        "status": loop_summary.get("status") or "not_started",
        "scope_frozen": bool(loop_summary.get("scope_frozen", False)),
        "scope_ready_to_freeze": bool(loop_summary.get("scope_ready_to_freeze", False)),
        "question_count": loop_summary.get("question_count", len(questions)),
        "answered_count": loop_summary.get("answered_count", len(answered_questions)),
        "open_question_count": loop_summary.get("open_question_count", len(open_questions)),
        "required_question_count": loop_summary.get("required_question_count", 0),
        "open_required_question_count": loop_summary.get("open_required_question_count", 0),
        "unresolved_risks": loop_summary.get("unresolved_risks") or [],
        "freeze_checklist": loop_summary.get("freeze_checklist") or [],
        "active_scope_decisions": active_scope_decisions,
        "open_questions": open_questions,
        "answered_questions": answered_questions,
    }



def _clone_spec_with_clarification_loop(project: dict, base_spec: dict, loop: dict, summary: str) -> dict:
    spec_json = dict((base_spec or {}).get("spec_json") or {})
    spec_json["clarification_loop"] = loop
    spec_json["clarification_freeze_checklist"] = summarize_clarification_loop({"clarification_loop": loop}).get("freeze_checklist") or []
    spec_json["open_questions"] = [q.get("prompt") for q in loop.get("questions") or [] if q.get("status") != "answered"]
    return create_project_spec(
        project_id=project["id"],
        status="draft" if not loop.get("scope_frozen") else "clarified",
        summary=summary,
        spec_json=spec_json,
    )



def _require_project_approval_request(project_id: int, approval_request_id: int) -> dict:
    for approval in list_approval_requests(project_id):
        if approval["id"] == approval_request_id:
            return approval
    raise HTTPException(status_code=404, detail=f"approval request not found for project: {approval_request_id}")



def _resolve_project_plan(snapshot: dict, project_id: int, plan_id: int | None) -> dict:
    latest_plan = snapshot.get("latest_plan")
    if not latest_plan:
        raise HTTPException(status_code=400, detail=f"project has no plan to materialize: {project_id}")
    if plan_id is None or latest_plan.get("id") == plan_id:
        return latest_plan
    return _require_project_plan(project_id, plan_id)



def _compute_materialization_guard(
    project_id: int,
    plan: dict,
    active_scope_decisions: dict | None = None,
) -> dict:
    plan_json = plan.get("plan_json") or {}
    revision_meta = plan_json.get("revision_meta") or {}
    based_on_plan_id = revision_meta.get("based_on_plan_id")
    base_plan_json = {}
    if based_on_plan_id is not None:
        base_plan_json = (_require_project_plan(project_id, based_on_plan_id) or {}).get("plan_json") or {}
    guard = build_materialization_guard(
        plan_json=plan_json,
        base_plan_json=base_plan_json,
        based_on_plan_id=based_on_plan_id,
    )
    active_scope_decisions = active_scope_decisions or _build_active_scope_decision_summary(project_id)
    confirmation = revision_meta.get("confirmation") or {}
    confirmation_recorded = bool(confirmation.get("confirmed_at") or confirmation.get("confirmed_by"))
    guard["plan_id"] = plan["id"]
    guard["confirmation_recorded"] = confirmation_recorded
    guard["confirmed_by"] = confirmation.get("confirmed_by")
    guard["confirmed_at"] = confirmation.get("confirmed_at")
    guard["confirmation_note"] = confirmation.get("note")
    if confirmation_recorded:
        guard["confirmation_state"] = "confirmed"
        guard["requires_confirmation"] = False
    elif guard.get("is_revision"):
        guard["confirmation_state"] = "pending" if guard.get("requires_confirmation") else "not_required"
    else:
        guard["confirmation_state"] = "not_applicable"
    guard["active_scope_decisions_note"] = _active_scope_decisions_note(active_scope_decisions)
    scope_decision_context = _materialization_scope_decision_context(plan_json, active_scope_decisions)
    if scope_decision_context:
        guard["scope_decision_context"] = scope_decision_context
    scope_decision_effects = _scope_decision_effects_for_phase(
        project_id,
        phase="materialize",
        plan=plan,
        active_scope_decisions=active_scope_decisions,
    )
    if scope_decision_effects:
        guard["scope_decision_effects"] = scope_decision_effects
    scope_warnings = _collect_scope_warning_records(
        [("materialization_guard", "Materialization guard", scope_decision_effects)]
    )
    if scope_warnings:
        guard["scope_warnings"] = scope_warnings
    planner_semantics = plan_json.get("planner_semantics") or {}
    if planner_semantics.get("scope_decision_summary"):
        guard["planner_semantics"] = planner_semantics
    return guard



def _record_plan_revision_confirmation(project_id: int, plan: dict, confirmed_by: str, note: str | None, source: str) -> dict:
    plan_json = dict(plan.get("plan_json") or {})
    revision_meta = dict(plan_json.get("revision_meta") or {})
    revision_meta["confirmation"] = {
        "confirmed_by": confirmed_by,
        "confirmed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "note": note,
        "source": source,
    }
    plan_json["revision_meta"] = revision_meta
    updated_plan = update_project_plan_json(plan["id"], plan_json)
    if not updated_plan:
        raise HTTPException(status_code=404, detail=f"plan not found for update: {plan['id']}")
    add_project_event(
        project_id,
        "plan_revision_impact_confirmed",
        {
            "plan_id": plan["id"],
            "based_on_plan_id": revision_meta.get("based_on_plan_id"),
            "confirmed_by": confirmed_by,
            "note": note,
            "source": source,
        },
    )
    sync_project_status(project_id)
    return updated_plan



def _materialization_guard_note(guard: dict | None, latest_plan_materialized: bool = False) -> str | None:
    if not guard:
        return None

    reasons = guard.get("reasons") or []
    fragments = []
    if "new approval gates introduced" in reasons:
        fragments.append("it introduces new approval gates")
    if "milestone board lanes changed" in reasons:
        fragments.append("it changes milestone board lanes")
    if "milestone role assignments changed" in reasons:
        fragments.append("it changes milestone role assignments")
    if not fragments:
        fragments.append("it changes execution-affecting plan details")

    if guard.get("confirmation_recorded"):
        confirmer = guard.get("confirmed_by") or "someone"
        if latest_plan_materialized:
            return "Latest plan was revised with execution-affecting changes, confirmed by " + confirmer + ", and has already been materialized: " + ", ".join(fragments) + "."
        return "Latest plan revision impact was confirmed by " + confirmer + " and is ready to materialize: " + ", ".join(fragments) + "."

    if not guard.get("requires_confirmation"):
        if guard.get("is_revision"):
            return "Latest plan is a revision, but its execution impact is low enough to materialize without extra confirmation."
        return None

    if latest_plan_materialized:
        return "Latest plan was revised with execution-affecting changes and has already been materialized: " + ", ".join(fragments) + "."
    return "Latest plan requires explicit materialization confirmation because " + ", ".join(fragments) + "."



def _make_autopilot_blocker(
    code: str,
    *,
    severity: str = "warning",
    message: str,
    suggested_resolution: dict | None = None,
    resolution_action: str | None = None,
    resolution_payload: dict | None = None,
    resolution_label: str | None = None,
    resolvable_by_action: bool = False,
) -> dict:
    blocker = {
        "code": code,
        "severity": severity,
        "message": message,
        "resolvable_by_action": resolvable_by_action,
    }
    if suggested_resolution is not None:
        blocker["suggested_resolution"] = suggested_resolution
    if resolution_action is not None:
        blocker["resolution_action"] = resolution_action
    if resolution_payload is not None:
        blocker["resolution_payload"] = resolution_payload
    if resolution_label is not None:
        blocker["resolution_label"] = resolution_label
    return blocker



def _automation_profile(
    reason_code: str | None,
    *,
    requires_human_input: bool = False,
    uncertainty_level: str | None = None,
    controller_payload: dict | None = None,
    reason_context: dict | None = None,
) -> dict:
    blockers: list[dict] = []
    automation_mode = "manual_only"
    eligible_for_autopilot = False
    human_gate_required = False
    controller_payload = controller_payload or {}
    reason_context = reason_context or {}

    if reason_code in {"project_has_no_spec", "project_has_spec_but_no_plan", "latest_plan_ready_to_materialize", "clarification_questions_missing"} and not requires_human_input:
        automation_mode = "autopilot_eligible"
        eligible_for_autopilot = True
    elif reason_code == "clarification_questions_open":
        automation_mode = "human_input_required"
        human_gate_required = True
        blockers.append(
            _make_autopilot_blocker(
                "clarification_answers_required",
                severity="high",
                message="Required clarification questions still need human answers before planning can continue.",
                resolution_action=controller_payload.get("action"),
                resolution_payload={"spec_id": reason_context.get("latest_spec_id"), "question_id": reason_context.get("question_id")},
                resolution_label="Answer clarification question",
                resolvable_by_action=bool(controller_payload.get("action")),
            )
        )
    elif reason_code == "clarification_scope_ready_to_freeze":
        automation_mode = "human_confirmation_required"
        human_gate_required = True
        blockers.append(
            _make_autopilot_blocker(
                "clarification_freeze_required",
                severity="medium",
                message="Clarification answers are complete, but a human should freeze scope before planning proceeds.",
                resolution_action=controller_payload.get("action"),
                resolution_payload={"spec_id": reason_context.get("latest_spec_id")},
                resolution_label="Freeze clarification scope",
                resolvable_by_action=bool(controller_payload.get("action")),
            )
        )
    elif reason_code == "latest_revision_needs_confirmation":
        automation_mode = "human_confirmation_required"
        human_gate_required = True
        blockers.append(
            _make_autopilot_blocker(
                "revision_confirmation_required",
                severity="high",
                message="A human needs to confirm the latest revision impact before automation can continue.",
                suggested_resolution={"action": controller_payload.get("action"), "plan_id": reason_context.get("plan_id")},
                resolution_action=controller_payload.get("action"),
                resolution_payload={"plan_id": reason_context.get("plan_id")},
                resolution_label="Confirm latest revision impact",
                resolvable_by_action=bool(controller_payload.get("action")),
            )
        )
    elif reason_code == "pending_approval_request":
        automation_mode = "human_approval_required"
        human_gate_required = True
        blockers.append(
            _make_autopilot_blocker(
                "approval_decision_required",
                severity="high",
                message="A pending approval request must be decided before automation should continue.",
                suggested_resolution={
                    "action": controller_payload.get("action"),
                    "approval_request_id": reason_context.get("approval_request_id"),
                    "approval_kind": reason_context.get("approval_kind"),
                },
                resolution_action=controller_payload.get("action"),
                resolution_payload={
                    "approval_request_id": reason_context.get("approval_request_id"),
                    "approval_kind": reason_context.get("approval_kind"),
                },
                resolution_label="Decide pending approval",
                resolvable_by_action=bool(controller_payload.get("action")),
            )
        )
    elif reason_code in {"spec_revision_available", "plan_revision_available"}:
        automation_mode = "manual_revision_branch"
        human_gate_required = True
        blockers.append(
            _make_autopilot_blocker(
                "revision_input_required",
                severity="medium",
                message="Revision branches need human-provided overrides before they can be safely automated.",
                suggested_resolution={"action": controller_payload.get("action")},
                resolution_action=controller_payload.get("action"),
                resolution_payload={},
                resolution_label="Open revision flow",
                resolvable_by_action=bool(controller_payload.get("action")),
            )
        )
    elif requires_human_input:
        automation_mode = "human_gate_required"
        human_gate_required = True
        blockers.append(
            _make_autopilot_blocker(
                "human_input_required",
                severity="medium",
                message="This action needs additional human input before automation should continue.",
            )
        )
    elif uncertainty_level in {"medium", "high"}:
        automation_mode = "policy_gated"
        blockers.append(
            _make_autopilot_blocker(
                "elevated_uncertainty",
                severity="medium" if uncertainty_level == "medium" else "high",
                message="This action sits behind elevated uncertainty and should be policy-gated.",
            )
        )

    blocker_codes = {blocker["code"] for blocker in blockers}
    if uncertainty_level == "high" and "high_uncertainty" not in blocker_codes:
        blockers.append(
            _make_autopilot_blocker(
                "high_uncertainty",
                severity="high",
                message="Prediction confidence is low enough that autopilot should stop or require review.",
            )
        )
    elif uncertainty_level == "medium" and not eligible_for_autopilot and "medium_uncertainty" not in blocker_codes:
        blockers.append(
            _make_autopilot_blocker(
                "medium_uncertainty",
                severity="medium",
                message="Prediction confidence is only medium, so this action should stay policy-gated.",
            )
        )

    return {
        "automation_mode": automation_mode,
        "eligible_for_autopilot": eligible_for_autopilot,
        "human_gate_required": human_gate_required,
        "autopilot_blockers": blockers,
    }



def _attach_controller_action(project_id: int, action: dict, controller_payload: dict) -> dict:
    result = dict(action)
    result.update(
        _automation_profile(
            result.get("reason_code"),
            requires_human_input=bool(result.get("requires_human_input", False)),
            uncertainty_level=result.get("uncertainty_level"),
            controller_payload=controller_payload,
            reason_context=result.get("reason_context"),
        )
    )
    result["controller_endpoint"] = f"/projects/{project_id}/act"
    result["controller_payload"] = controller_payload
    return result



def _build_pending_operator_actions(
    project_id: int,
    snapshot: dict,
    latest_plan_guard: dict | None,
    latest_plan_materialized: bool,
    approvals: list[dict] | None = None,
) -> list[dict]:
    actions: list[dict] = []
    latest_spec = snapshot.get("latest_spec")
    latest_plan = snapshot.get("latest_plan")
    project = snapshot.get("project") or {}

    if not latest_spec:
        actions.append(
            _attach_controller_action(
                project_id,
                {
                    "kind": "create_clarify_draft",
                    "title": "Create clarify draft",
                    "detail": "Project has no spec yet. Generate a clarify draft before planning.",
                    "reason_code": "project_has_no_spec",
                    "reason_context": {"has_latest_spec": False, "has_latest_plan": bool(latest_plan)},
                    "endpoint": f"/projects/{project_id}/clarify-draft",
                    "payload": {},
                    "priority": 100,
                },
                {"action": "create_clarify_draft"},
            )
        )
    elif not latest_plan:
        latest_spec_json = (latest_spec or {}).get("spec_json") or {}
        clarification_state = summarize_clarification_loop(latest_spec_json)
        clarification_loop = latest_spec_json.get("clarification_loop") or {}
        open_questions = [q for q in (clarification_loop.get("questions") or []) if q.get("status") != "answered"]
        if not clarification_loop.get("questions"):
            actions.append(
                _attach_controller_action(
                    project_id,
                    {
                        "kind": "generate_clarification_questions",
                        "title": "Generate clarification questions",
                        "detail": "Draft clarification questions before freezing scope and planning work.",
                        "reason_code": "clarification_questions_missing",
                        "reason_context": {"latest_spec_id": latest_spec["id"]},
                        "endpoint": f"/projects/{project_id}/clarification-generate",
                        "payload": {"base_spec_id": latest_spec["id"]},
                        "priority": 97,
                    },
                    {"action": "generate_clarification_questions", "spec_id": latest_spec["id"]},
                )
            )
        elif not clarification_state.get("scope_frozen") and open_questions:
            first_question = open_questions[0]
            actions.append(
                _attach_controller_action(
                    project_id,
                    {
                        "kind": "answer_clarification_question",
                        "title": "Answer clarification question",
                        "detail": f"Clarification is still open: {first_question.get('prompt')}",
                        "reason_code": "clarification_questions_open",
                        "reason_context": {"latest_spec_id": latest_spec["id"], "question_id": first_question.get("question_id")},
                        "requires_human_input": True,
                        "uncertainty_level": "medium",
                        "endpoint": f"/projects/{project_id}/clarification-answer",
                        "payload": {"spec_id": latest_spec["id"], "question_id": first_question.get("question_id")},
                        "priority": 96,
                    },
                    {"action": "answer_clarification_question", "spec_id": latest_spec["id"], "question_id": first_question.get("question_id")},
                )
            )
        elif not clarification_state.get("scope_frozen"):
            actions.append(
                _attach_controller_action(
                    project_id,
                    {
                        "kind": "freeze_clarification_scope",
                        "title": "Freeze clarification scope",
                        "detail": "All clarification questions are answered; freeze scope before planning.",
                        "reason_code": "clarification_scope_ready_to_freeze",
                        "reason_context": {"latest_spec_id": latest_spec["id"]},
                        "requires_human_input": True,
                        "uncertainty_level": "medium",
                        "endpoint": f"/projects/{project_id}/clarification-freeze",
                        "payload": {"spec_id": latest_spec["id"]},
                        "priority": 95,
                    },
                    {"action": "freeze_clarification_scope", "spec_id": latest_spec["id"]},
                )
            )
        else:
            actions.append(
                _attach_controller_action(
                    project_id,
                    {
                        "kind": "create_plan_draft",
                        "title": "Create plan draft",
                        "detail": "Project has a frozen spec and no plan yet. Generate a plan draft next.",
                        "reason_code": "project_has_spec_but_no_plan",
                        "reason_context": {"latest_spec_id": latest_spec["id"], "has_latest_plan": False},
                        "endpoint": f"/projects/{project_id}/plan-draft",
                        "payload": {"spec_id": latest_spec["id"]},
                        "priority": 94,
                    },
                    {"action": "create_plan_draft", "spec_id": latest_spec["id"]},
                )
            )
    elif latest_spec:
        actions.append(
            _attach_controller_action(
                project_id,
                {
                    "kind": "create_clarify_revision",
                    "title": "Create clarify revision",
                    "detail": "Draft a new spec version on top of the latest clarify draft when the project scope needs revision.",
                    "reason_code": "spec_revision_available",
                    "reason_context": {"latest_spec_id": latest_spec["id"]},
                    "endpoint": f"/projects/{project_id}/clarify-revision",
                    "payload": {"base_spec_id": latest_spec["id"], "overrides": {}},
                    "priority": 35,
                },
                {"action": "create_clarify_revision", "spec_id": latest_spec["id"], "overrides": {}},
            )
        )

    if latest_plan:
        plan_id = latest_plan["id"]
        actions.append(
            _attach_controller_action(
                project_id,
                {
                    "kind": "create_plan_revision",
                    "title": "Create plan revision",
                    "detail": "Draft a new plan version on top of the latest plan when the project needs a planning-layer revision.",
                    "reason_code": "plan_revision_available",
                    "reason_context": {"latest_plan_id": plan_id},
                    "endpoint": f"/projects/{project_id}/plan-revision",
                    "payload": {"base_plan_id": plan_id, "overrides": {}},
                    "priority": 30,
                },
                {"action": "create_plan_revision", "plan_id": plan_id, "overrides": {}},
            )
        )
        if latest_plan_guard and latest_plan_guard.get("requires_confirmation") and not latest_plan_guard.get("confirmation_recorded") and not latest_plan_materialized:
            actions.append(
                _attach_controller_action(
                    project_id,
                    {
                        "kind": "confirm_plan_revision_impact",
                        "title": "Confirm latest revision impact",
                        "detail": _materialization_guard_note(latest_plan_guard, False),
                        "reason_code": "latest_revision_needs_confirmation",
                        "reason_context": {
                            "plan_id": plan_id,
                            "based_on_plan_id": latest_plan_guard.get("based_on_plan_id") if latest_plan_guard else None,
                            "reasons": (latest_plan_guard or {}).get("reasons") or [],
                        },
                        "endpoint": f"/projects/{project_id}/confirm-plan-revision-impact",
                        "payload": {"plan_id": plan_id, "confirmed_by": "human"},
                        "scope_warnings": _collect_scope_warning_records(
                            [("materialization_guard", "Materialization guard", (latest_plan_guard or {}).get("scope_decision_effects"))]
                        ),
                        "priority": 90,
                    },
                    {"action": "confirm_latest_revision_impact", "plan_id": plan_id, "actor": "human"},
                )
            )
        elif not latest_plan_materialized:
            actions.append(
                _attach_controller_action(
                    project_id,
                    {
                        "kind": "materialize_plan",
                        "title": "Materialize latest plan",
                        "detail": (
                            "Latest revised plan has been confirmed and is ready to materialize."
                            if latest_plan_guard and latest_plan_guard.get("confirmation_recorded")
                            else "Latest plan is ready to materialize into milestone tasks."
                        ),
                        "reason_code": "latest_plan_ready_to_materialize",
                        "reason_context": {
                            "plan_id": plan_id,
                            "is_revision": bool(latest_plan_guard and latest_plan_guard.get("is_revision")),
                            "confirmation_recorded": bool(latest_plan_guard and latest_plan_guard.get("confirmation_recorded")),
                        },
                        "endpoint": f"/projects/{project_id}/materialize-plan",
                        "payload": {"plan_id": plan_id},
                        "scope_warnings": _collect_scope_warning_records(
                            [("materialization_guard", "Materialization guard", (latest_plan_guard or {}).get("scope_decision_effects"))]
                        ),
                        "priority": 80,
                    },
                    {"action": "materialize_latest_plan", "plan_id": plan_id},
                )
            )

    approvals = approvals if approvals is not None else list_approval_requests(project_id)
    for approval in approvals:
        if approval.get("status") != "pending":
            continue
        detail = approval.get("detail") or f"Pending {approval['kind']} approval requires a decision."
        action_payload = {
            "kind": "decide_approval_request",
            "title": f"Decide approval: {approval['title']}",
            "detail": detail,
            "reason_code": "pending_approval_request",
            "reason_context": {
                "approval_request_id": approval["id"],
                "approval_kind": approval["kind"],
                "task_id": approval.get("task_id"),
                "milestone_id": approval.get("milestone_id"),
            },
            "endpoint": f"/approval-requests/{approval['id']}/decision",
            "payload": {"status": "approved", "decided_by": "human"},
            "approval_request_id": approval["id"],
            "approval_kind": approval["kind"],
            "priority": 70 if approval.get("kind") == "apply" else 60,
        }
        if approval.get("kind") == "apply":
            approval_task = None
            if approval.get("task_id"):
                try:
                    approval_task = _require_project_task(project_id, approval["task_id"])
                except HTTPException:
                    approval_task = None
            apply_followup = (approval_task or {}).get("apply_followup") or _build_apply_followup_contract(
                project_key=project.get("project_key"),
                milestone_title=approval.get("title"),
                task_id=approval.get("task_id"),
            )
            action_payload["detail"] = _apply_followup_detail(apply_followup)
            action_payload["apply_followup"] = apply_followup
            action_payload["live_apply_split"] = deepcopy(apply_followup.get("live_apply_split")) if isinstance(apply_followup, dict) else None
            action_payload["scope_warnings"] = _collect_scope_warning_records(
                [("apply_followup", "Apply follow-up", apply_followup.get("scope_decision_effects"))]
            )
        actions.append(
            _attach_controller_action(
                project_id,
                action_payload,
                {"action": "approve_request", "approval_request_id": approval["id"], "actor": "human"},
            )
        )

    return sorted(actions, key=lambda item: item.get("priority", 0), reverse=True)


class CreateCaseRequest(BaseModel):
    goal: str
    repo_subdir: str | None = None


class CreateProjectRequest(BaseModel):
    project_key: str
    title: str
    raw_goal: str


class CreateProjectSpecRequest(BaseModel):
    status: str = "draft"
    summary: str | None = None
    spec_json: dict = {}


class CreateProjectPlanRequest(BaseModel):
    spec_id: int | None = None
    status: str = "draft"
    summary: str | None = None
    plan_json: dict = {}


class CreateProjectRoleProfileRequest(BaseModel):
    role_key: str
    display_name: str
    default_agent: str | None = None
    responsibility: str | None = None
    config: dict = {}


class CreateMilestoneRequest(BaseModel):
    title: str
    description: str | None = None
    status: str = "planned"
    sort_order: int = 0
    plan_version_id: int | None = None


class MaterializePlanRequest(BaseModel):
    plan_id: int | None = None
    repo_subdir: str | None = "ai-factory"
    priority: int = 10
    allow_existing: bool = False
    confirm_revision_impact: bool = False


class ConfirmPlanRevisionImpactRequest(BaseModel):
    plan_id: int | None = None
    confirmed_by: str = "human"
    note: str | None = None


class CreateApprovalRequest(BaseModel):
    kind: str
    title: str
    detail: str | None = None
    task_id: int | None = None
    milestone_id: int | None = None
    requested_by: str | None = "openclaw"


class DecideApprovalRequest(BaseModel):
    status: str
    decided_by: str = "human"
    decision_note: str | None = None


class CreateClarifyDraftRequest(BaseModel):
    summary: str | None = None


class ReviseClarifyDraftRequest(BaseModel):
    summary: str | None = None
    base_spec_id: int | None = None
    overrides: dict = {}


class GenerateClarificationQuestionsRequest(BaseModel):
    summary: str | None = None
    base_spec_id: int | None = None
    replace_existing_open: bool = False


class AnswerClarificationQuestionRequest(BaseModel):
    summary: str | None = None
    spec_id: int | None = None
    question_id: str
    answer: str
    answered_by: str = "human"


class FreezeClarificationRequest(BaseModel):
    summary: str | None = None
    spec_id: int | None = None
    frozen_by: str = "human"
    freeze_note: str | None = None


class CreateClarificationItemRequest(BaseModel):
    item_key: str | None = None
    kind: str = "question"
    prompt: str
    rationale: str | None = None
    required: bool = True
    status: str = "open"
    priority: int = 10
    owner_type: str | None = None
    owner_id: str | None = None
    source_type: str | None = None
    source_id: str | None = None
    required_by_phase: str | None = "plan"
    metadata_json: dict = Field(default_factory=dict)


class PatchClarificationItemRequest(BaseModel):
    kind: str | None = None
    prompt: str | None = None
    rationale: str | None = None
    required: bool | None = None
    status: str | None = None
    priority: int | None = None
    owner_type: str | None = None
    owner_id: str | None = None
    source_type: str | None = None
    source_id: str | None = None
    required_by_phase: str | None = None
    resolution_type: str | None = None
    resolution_summary: str | None = None
    metadata_json: dict | None = None


class DerivedScopeDecisionRequest(BaseModel):
    decision_key: str | None = None
    source_clarification_item_id: int | None = None
    title: str
    summary: str | None = None
    decision_type: str
    status: str = "proposed"
    applies_to_phase: str | None = None
    payload_json: dict = Field(default_factory=dict)


class AnswerClarificationItemRequest(BaseModel):
    answer_text: str
    answered_by: str = "human"
    resolution_type: str = "answered"
    resolution_summary: str | None = None
    metadata_json: dict | None = None
    derived_scope_decisions: list[DerivedScopeDecisionRequest] = Field(default_factory=list)


class CreateClarificationLinkRequest(BaseModel):
    target_type: str
    target_id: str
    link_type: str
    metadata_json: dict = Field(default_factory=dict)


class CreateScopeDecisionRequest(BaseModel):
    decision_key: str | None = None
    source_clarification_item_id: int | None = None
    title: str
    summary: str | None = None
    decision_type: str
    status: str = "proposed"
    applies_to_phase: str | None = None
    payload_json: dict = Field(default_factory=dict)
    created_by: str = "human"


class PatchScopeDecisionRequest(BaseModel):
    summary: str | None = None
    status: str | None = None
    payload_json: dict | None = None


class CreatePlanDraftRequest(BaseModel):
    summary: str | None = None
    spec_id: int | None = None


class RevisePlanDraftRequest(BaseModel):
    summary: str | None = None
    spec_id: int | None = None
    base_plan_id: int | None = None
    overrides: dict = {}


class ProjectActionRequest(BaseModel):
    action: str
    actor: str = "human"
    summary: str | None = None
    note: str | None = None
    spec_id: int | None = None
    plan_id: int | None = None
    approval_request_id: int | None = None
    blocker_code: str | None = None
    question_id: str | None = None
    answer: str | None = None
    overrides: dict = {}
    repo_subdir: str | None = "ai-factory"
    priority: int = 10
    allow_existing: bool = False
    dry_run: bool = False
    max_steps: int = 1
    max_mutating_steps: int | None = None
    allowed_reason_codes: list[str] = Field(default_factory=list)
    blocked_reason_codes: list[str] = Field(default_factory=list)
    allowed_blocker_codes: list[str] = Field(default_factory=list)
    blocked_blocker_codes: list[str] = Field(default_factory=list)
    allowed_automation_modes: list[str] = Field(default_factory=list)
    require_eligible_for_autopilot: bool = False
    block_human_gate_actions: bool = False
    stop_on_reason_codes: list[str] = Field(default_factory=list)
    stop_on_control_statuses: list[str] = Field(default_factory=list)


class AutopilotBlockerRecord(BaseModel):
    code: str
    severity: str
    message: str
    resolvable_by_action: bool = False
    suggested_resolution: dict | None = None
    resolution_action: str | None = None
    resolution_payload: dict | None = None
    resolution_label: str | None = None


class ControlNextResolutionRecord(BaseModel):
    action: str
    payload: dict = Field(default_factory=dict)
    label: str | None = None
    blocker_code: str | None = None


class ScopeWarningRecord(BaseModel):
    source: str
    source_label: str
    phase: str | None = None
    summary: str
    warning_count: int = 0
    effect_codes: list[str] = Field(default_factory=list)
    decision_keys: list[str] = Field(default_factory=list)
    top_decisions: list[dict] = Field(default_factory=list)
    non_blocking: bool = True


class ControlSummaryRecord(BaseModel):
    control_status: str
    current_gate: str | None = None
    automation_mode: str | None = None
    eligible_for_autopilot: bool = False
    human_gate_required: bool = False
    pending_operator_action_count: int = 0
    next_recommended_action: dict | None = None
    top_blocker: AutopilotBlockerRecord | None = None
    autopilot_blockers: list[AutopilotBlockerRecord] = Field(default_factory=list)
    next_resolution: ControlNextResolutionRecord | None = None
    latest_plan_guard_requires_confirmation: bool = False
    latest_plan_guard_confirmation_recorded: bool = False
    latest_plan_guard_note: str | None = None
    active_scope_decisions: dict | None = None
    scope_warnings: list[ScopeWarningRecord] = Field(default_factory=list)


class ControlTransitionRecord(BaseModel):
    transition_kind: str
    transition_focus: str
    transition_note: str
    control_status_changed: bool = False
    control_status_before: str | None = None
    control_status_after: str | None = None
    gate_changed: bool = False
    gate_before: str | None = None
    gate_after: str | None = None
    automation_mode_changed: bool = False
    automation_mode_before: str | None = None
    automation_mode_after: str | None = None
    recommended_action_changed: bool = False
    recommended_action_before: str | None = None
    recommended_action_after: str | None = None
    blocker_count_before: int = 0
    blocker_count_after: int = 0
    blocker_codes_before: list[str] = Field(default_factory=list)
    blocker_codes_after: list[str] = Field(default_factory=list)
    blocker_codes_removed: list[str] = Field(default_factory=list)
    blocker_codes_added: list[str] = Field(default_factory=list)
    human_gate_before: bool = False
    human_gate_after: bool = False
    eligible_for_autopilot_before: bool = False
    eligible_for_autopilot_after: bool = False



def _project_automation_state(recommended_action: dict | None) -> dict:
    if not recommended_action:
        return {
            "automation_mode": "idle",
            "eligible_for_autopilot": False,
            "human_gate_required": False,
            "autopilot_blockers": [
                _make_autopilot_blocker(
                    "no_recommended_action",
                    severity="info",
                    message="There is no current recommended operator action for this project.",
                )
            ],
        }
    return {
        "automation_mode": recommended_action.get("automation_mode") or "manual_only",
        "eligible_for_autopilot": bool(recommended_action.get("eligible_for_autopilot", False)),
        "human_gate_required": bool(recommended_action.get("human_gate_required", False)),
        "autopilot_blockers": list(recommended_action.get("autopilot_blockers") or []),
    }



def _infer_current_gate(control_status: str | None, automation_mode: str | None, blockers: list[dict], latest_plan_guard: dict | None) -> str | None:
    blocker_codes = {blocker.get("code") for blocker in blockers or []}
    if automation_mode == "human_confirmation_required" or "revision_confirmation_required" in blocker_codes:
        return "revision_confirmation"
    if automation_mode == "human_approval_required" or "approval_decision_required" in blocker_codes:
        return "approval_decision"
    if automation_mode == "manual_revision_branch" or "revision_input_required" in blocker_codes:
        return "revision_input"
    if latest_plan_guard and latest_plan_guard.get("requires_confirmation"):
        return "materialization_confirmation"
    if control_status in {"apply_pending", "review"}:
        return "approval"
    if control_status == "revision_pending_confirmation":
        return "revision_confirmation"
    return None



def _build_control_summary(
    *,
    control_status: str,
    latest_plan_guard: dict | None,
    latest_plan_guard_note: str | None,
    active_scope_decisions: dict | None,
    pending_operator_actions: list[dict],
    recommended_operator_action: dict | None,
    automation_mode: str | None,
    eligible_for_autopilot: bool,
    human_gate_required: bool,
    autopilot_blockers: list[dict],
) -> dict:
    blockers = list(autopilot_blockers or [])
    top_blocker = blockers[0] if blockers else None
    current_gate = _infer_current_gate(control_status, automation_mode, blockers, latest_plan_guard)
    next_resolution = None
    for blocker in blockers:
        if blocker.get("resolvable_by_action") and blocker.get("resolution_action"):
            next_resolution = {
                "action": blocker.get("resolution_action"),
                "payload": blocker.get("resolution_payload") or {},
                "label": blocker.get("resolution_label"),
                "blocker_code": blocker.get("code"),
            }
            break
    recommended_apply_followup = (recommended_operator_action or {}).get("apply_followup") or {}
    scope_warnings = _collect_scope_warning_records(
        [
            (
                "materialization_guard",
                "Materialization guard",
                (latest_plan_guard or {}).get("scope_decision_effects") if latest_plan_guard else None,
            ),
            (
                "recommended_apply_followup",
                "Recommended apply follow-up",
                recommended_apply_followup.get("scope_decision_effects") if isinstance(recommended_apply_followup, dict) else None,
            ),
        ]
    )
    return {
        "control_status": control_status,
        "current_gate": current_gate,
        "automation_mode": automation_mode,
        "eligible_for_autopilot": eligible_for_autopilot,
        "human_gate_required": human_gate_required,
        "pending_operator_action_count": len(pending_operator_actions or []),
        "next_recommended_action": _project_action_descriptor(recommended_operator_action),
        "top_blocker": top_blocker,
        "autopilot_blockers": blockers,
        "next_resolution": next_resolution,
        "latest_plan_guard_requires_confirmation": bool(latest_plan_guard and latest_plan_guard.get("requires_confirmation")),
        "latest_plan_guard_confirmation_recorded": bool(latest_plan_guard and latest_plan_guard.get("confirmation_recorded")),
        "latest_plan_guard_note": latest_plan_guard_note,
        "active_scope_decisions": active_scope_decisions,
        "scope_warnings": scope_warnings,
    }



def _gate_label(gate: str | None) -> str:
    labels = {
        None: "no active gate",
        "revision_confirmation": "revision confirmation gate",
        "approval_decision": "approval decision gate",
        "revision_input": "revision input gate",
        "materialization_confirmation": "materialization confirmation gate",
        "approval": "approval gate",
    }
    return labels.get(gate, gate or "no active gate")



def _build_control_transition(before_summary: dict | None, after_summary: dict | None) -> dict | None:
    if before_summary is None and after_summary is None:
        return None
    before_summary = before_summary or {}
    after_summary = after_summary or {}
    before_action = (before_summary.get("next_recommended_action") or {}).get("kind")
    after_action = (after_summary.get("next_recommended_action") or {}).get("kind")
    before_gate = before_summary.get("current_gate")
    after_gate = after_summary.get("current_gate")
    before_mode = before_summary.get("automation_mode")
    after_mode = after_summary.get("automation_mode")
    before_status = before_summary.get("control_status")
    after_status = after_summary.get("control_status")
    before_blockers = list(before_summary.get("autopilot_blockers") or [])
    after_blockers = list(after_summary.get("autopilot_blockers") or [])
    before_blocker_codes = [b.get("code") for b in before_blockers if b.get("code")]
    after_blocker_codes = [b.get("code") for b in after_blockers if b.get("code")]
    removed_blocker_codes = [code for code in before_blocker_codes if code not in set(after_blocker_codes)]
    added_blocker_codes = [code for code in after_blocker_codes if code not in set(before_blocker_codes)]
    human_gate_before = bool(before_summary.get("human_gate_required", False))
    human_gate_after = bool(after_summary.get("human_gate_required", False))
    eligible_before = bool(before_summary.get("eligible_for_autopilot", False))
    eligible_after = bool(after_summary.get("eligible_for_autopilot", False))

    transition_kind = "state_updated"
    transition_focus = "state"
    transition_note = "Control state changed."
    planning_statuses = {"intake", "clarifying", "planned", "revision_pending_confirmation"}
    execution_statuses = {"ready", "blocked", "executing", "apply_pending", "review", "retry_queue", "dead_letter", "done"}

    if (
        before_status == after_status
        and before_gate == after_gate
        and before_mode == after_mode
        and before_action == after_action
        and before_blocker_codes == after_blocker_codes
        and human_gate_before == human_gate_after
        and eligible_before == eligible_after
    ):
        transition_kind = "noop_preview"
        transition_focus = "preview"
        transition_note = f"Preview only; control state remains {before_status or 'unchanged'} with next action {before_action or 'none'}."
    elif human_gate_before and not human_gate_after:
        transition_kind = "gate_cleared"
        transition_focus = "gate"
        transition_note = f"Cleared {_gate_label(before_gate)}; control is now {after_status or 'unknown'} with next action {after_action or 'none'}."
    elif not human_gate_before and human_gate_after:
        transition_kind = "entered_human_gate"
        transition_focus = "gate"
        transition_note = f"Entered {_gate_label(after_gate)}; automation now waits on {after_action or 'manual action'}."
    elif before_gate != after_gate:
        transition_kind = "gate_shifted"
        transition_focus = "gate"
        transition_note = f"Gate moved from {_gate_label(before_gate)} to {_gate_label(after_gate)}; next action is {after_action or 'none'}."
    elif before_status != after_status and before_status in planning_statuses and after_status in planning_statuses:
        transition_kind = "advanced_to_planning"
        transition_focus = "planning"
        transition_note = f"Planning progressed from {before_status or 'unknown'} to {after_status}; next action is {after_action or 'none'}."
    elif before_status != after_status and after_status in execution_statuses:
        transition_kind = "advanced_to_execution"
        transition_focus = "execution"
        transition_note = f"Execution progressed from {before_status or 'unknown'} to {after_status}; current gate is {_gate_label(after_gate)}."
    elif removed_blocker_codes:
        transition_kind = "blocker_reduced"
        transition_focus = "blocker"
        transition_note = f"Removed automation blockers: {', '.join(removed_blocker_codes)}; next action is {after_action or 'none'}."
    elif added_blocker_codes:
        transition_kind = "blocker_added"
        transition_focus = "blocker"
        transition_note = f"Added automation blockers: {', '.join(added_blocker_codes)}; current gate is {_gate_label(after_gate)}."
    elif before_action != after_action:
        transition_kind = "recommendation_changed"
        transition_focus = "recommendation"
        transition_note = f"Recommended action changed from {before_action or 'none'} to {after_action or 'none'} while control stayed {after_status or 'unchanged'}."
    elif before_mode != after_mode:
        transition_kind = "automation_mode_changed"
        transition_focus = "automation"
        transition_note = f"Automation mode changed from {before_mode or 'unknown'} to {after_mode or 'unknown'}."

    return {
        "transition_kind": transition_kind,
        "transition_focus": transition_focus,
        "transition_note": transition_note,
        "control_status_changed": before_status != after_status,
        "control_status_before": before_status,
        "control_status_after": after_status,
        "gate_changed": before_gate != after_gate,
        "gate_before": before_gate,
        "gate_after": after_gate,
        "automation_mode_changed": before_mode != after_mode,
        "automation_mode_before": before_mode,
        "automation_mode_after": after_mode,
        "recommended_action_changed": before_action != after_action,
        "recommended_action_before": before_action,
        "recommended_action_after": after_action,
        "blocker_count_before": len(before_blockers),
        "blocker_count_after": len(after_blockers),
        "blocker_codes_before": before_blocker_codes,
        "blocker_codes_after": after_blocker_codes,
        "blocker_codes_removed": removed_blocker_codes,
        "blocker_codes_added": added_blocker_codes,
        "human_gate_before": human_gate_before,
        "human_gate_after": human_gate_after,
        "eligible_for_autopilot_before": eligible_before,
        "eligible_for_autopilot_after": eligible_after,
    }



def _project_action_state(project_id: int, snapshot: dict | None = None) -> dict:
    snapshot = snapshot or get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    active_scope_decisions = _build_active_scope_decision_summary(project_id)
    latest_plan = snapshot.get("latest_plan")
    latest_plan_guard = (
        _compute_materialization_guard(project_id, latest_plan, active_scope_decisions=active_scope_decisions)
        if latest_plan
        else None
    )
    latest_plan_materialized = bool(latest_plan and list_plan_tasks(project_id, latest_plan["id"]))
    pending_operator_actions = _build_pending_operator_actions(project_id, snapshot, latest_plan_guard, latest_plan_materialized)
    recommended_operator_action = pending_operator_actions[0] if pending_operator_actions else None
    latest_plan_guard_note = _materialization_guard_note(latest_plan_guard, latest_plan_materialized)
    automation_state = _project_automation_state(recommended_operator_action)
    control_status = snapshot["project"]["control_status"]
    return {
        "control_status": control_status,
        "latest_plan_guard": latest_plan_guard,
        "latest_plan_guard_note": latest_plan_guard_note,
        "active_scope_decisions": active_scope_decisions,
        "pending_operator_actions": pending_operator_actions,
        "recommended_operator_action": recommended_operator_action,
        **automation_state,
        "control_summary": _build_control_summary(
            control_status=control_status,
            latest_plan_guard=latest_plan_guard,
            latest_plan_guard_note=latest_plan_guard_note,
            active_scope_decisions=active_scope_decisions,
            pending_operator_actions=pending_operator_actions,
            recommended_operator_action=recommended_operator_action,
            automation_mode=automation_state.get("automation_mode"),
            eligible_for_autopilot=bool(automation_state.get("eligible_for_autopilot", False)),
            human_gate_required=bool(automation_state.get("human_gate_required", False)),
            autopilot_blockers=list(automation_state.get("autopilot_blockers") or []),
        ),
    }


def _build_transition_driver(requested_req: ProjectActionRequest | None, executed_req: ProjectActionRequest | None, action_result: dict | None) -> dict:
    requested_action = requested_req.action if requested_req else None
    executed_action = executed_req.action if executed_req else None
    actor = requested_req.actor if requested_req else None
    record_kind = (action_result or {}).get("record_kind")

    driver_kind = "direct_action"
    driver_note = f"Actor {actor or 'unknown'} executed {executed_action or requested_action or 'an action'} directly."

    if requested_action in {"run_recommended", "run_next"}:
        if record_kind in {"autopilot_preview", "recommended_action_preview", "recommended_action_policy_blocked"} or (requested_req and requested_req.dry_run):
            driver_kind = "recommended_preview"
            driver_note = f"Actor {actor or 'unknown'} previewed the recommended controller path."
        elif record_kind == "autopilot_run":
            driver_kind = "autopilot"
            driver_note = f"Actor {actor or 'unknown'} advanced the project through bounded autopilot."
        else:
            driver_kind = "recommended_runner"
            driver_note = f"Actor {actor or 'unknown'} executed the current recommended action via {requested_action}."
    elif requested_action in {"resolve_recommended_blocker", "resolve_blocker"}:
        if record_kind == "blocker_resolution_preview" or (requested_req and requested_req.dry_run):
            driver_kind = "blocker_preview"
            driver_note = f"Actor {actor or 'unknown'} previewed resolution for the current recommended blocker."
        else:
            driver_kind = "blocker_resolution"
            driver_note = f"Actor {actor or 'unknown'} resolved the current recommended blocker through its suggested action."
    elif requested_action == "resolve_all_resolvable_blockers":
        if record_kind == "blocker_resolution_autopilot_preview" or (requested_req and requested_req.dry_run):
            driver_kind = "blocker_loop_preview"
            driver_note = f"Actor {actor or 'unknown'} previewed bounded blocker resolution steps."
        else:
            driver_kind = "blocker_resolution_loop"
            driver_note = f"Actor {actor or 'unknown'} advanced the project by resolving a bounded series of blockers."
    elif requested_req and requested_req.dry_run:
        driver_kind = "direct_preview"
        driver_note = f"Actor {actor or 'unknown'} previewed a direct controller action without mutating state."

    return {
        "transition_driver_kind": driver_kind,
        "transition_driver_note": driver_note,
        "requested_action": requested_action,
        "executed_action": executed_action,
        "actor": actor,
    }



def _project_action_result(
    project_id: int,
    action_result: dict,
    before_state: dict | None = None,
    requested_req: ProjectActionRequest | None = None,
    executed_req: ProjectActionRequest | None = None,
) -> dict:
    current_state = _project_action_state(project_id)
    before_control_summary = (before_state or {}).get("control_summary")
    after_control_summary = current_state.get("control_summary")
    control_transition = _build_control_transition(before_control_summary, after_control_summary)
    if control_transition is not None:
        control_transition.update(_build_transition_driver(requested_req, executed_req, action_result))
    return {
        "project_id": project_id,
        "action_result": action_result,
        "before_control_summary": before_control_summary,
        "after_control_summary": after_control_summary,
        "control_transition": control_transition,
        **current_state,
    }


def _project_action_request_payload(req: ProjectActionRequest) -> dict:
    payload = {
        "action": req.action,
        "actor": req.actor,
        "repo_subdir": req.repo_subdir,
        "priority": req.priority,
        "allow_existing": req.allow_existing,
        "dry_run": req.dry_run,
        "max_steps": req.max_steps,
    }
    if req.max_mutating_steps is not None:
        payload["max_mutating_steps"] = req.max_mutating_steps
    if req.summary is not None:
        payload["summary"] = req.summary
    if req.note is not None:
        payload["note"] = req.note
    if req.spec_id is not None:
        payload["spec_id"] = req.spec_id
    if req.plan_id is not None:
        payload["plan_id"] = req.plan_id
    if req.approval_request_id is not None:
        payload["approval_request_id"] = req.approval_request_id
    if req.blocker_code is not None:
        payload["blocker_code"] = req.blocker_code
    if req.question_id is not None:
        payload["question_id"] = req.question_id
    if req.answer is not None:
        payload["answer"] = req.answer
    if req.overrides:
        payload["overrides"] = req.overrides
    if req.allowed_reason_codes:
        payload["allowed_reason_codes"] = req.allowed_reason_codes
    if req.blocked_reason_codes:
        payload["blocked_reason_codes"] = req.blocked_reason_codes
    if req.allowed_blocker_codes:
        payload["allowed_blocker_codes"] = req.allowed_blocker_codes
    if req.blocked_blocker_codes:
        payload["blocked_blocker_codes"] = req.blocked_blocker_codes
    if req.allowed_automation_modes:
        payload["allowed_automation_modes"] = req.allowed_automation_modes
    if req.require_eligible_for_autopilot:
        payload["require_eligible_for_autopilot"] = req.require_eligible_for_autopilot
    if req.block_human_gate_actions:
        payload["block_human_gate_actions"] = req.block_human_gate_actions
    if req.stop_on_reason_codes:
        payload["stop_on_reason_codes"] = req.stop_on_reason_codes
    if req.stop_on_control_statuses:
        payload["stop_on_control_statuses"] = req.stop_on_control_statuses
    return payload


def _project_action_descriptor(action: dict | None) -> dict | None:
    if not action:
        return None
    descriptor = {
        "kind": action.get("kind"),
        "title": action.get("title"),
        "priority": action.get("priority"),
    }
    if action.get("detail") is not None:
        descriptor["detail"] = action["detail"]
    if action.get("reason_code") is not None:
        descriptor["reason_code"] = action["reason_code"]
    if action.get("reason_context") is not None:
        descriptor["reason_context"] = action["reason_context"]
    if action.get("automation_mode") is not None:
        descriptor["automation_mode"] = action["automation_mode"]
    if action.get("eligible_for_autopilot") is not None:
        descriptor["eligible_for_autopilot"] = action["eligible_for_autopilot"]
    if action.get("human_gate_required") is not None:
        descriptor["human_gate_required"] = action["human_gate_required"]
    if action.get("autopilot_blockers") is not None:
        descriptor["autopilot_blockers"] = action["autopilot_blockers"]
    if action.get("controller_payload") is not None:
        descriptor["controller_payload"] = action["controller_payload"]
    if action.get("approval_request_id") is not None:
        descriptor["approval_request_id"] = action["approval_request_id"]
    if action.get("approval_kind") is not None:
        descriptor["approval_kind"] = action["approval_kind"]
    if action.get("apply_followup") is not None:
        descriptor["apply_followup"] = action["apply_followup"]
    if action.get("live_apply_split") is not None:
        descriptor["live_apply_split"] = action["live_apply_split"]
    if action.get("scope_warnings"):
        descriptor["scope_warnings"] = action["scope_warnings"]
    return descriptor


def _is_mutating_project_action(action_name: str) -> bool:
    return action_name in {
        "create_clarify_draft",
        "create_plan_draft",
        "create_clarify_revision",
        "revise_clarify_draft",
        "create_plan_revision",
        "revise_plan_draft",
        "confirm_latest_revision_impact",
        "confirm_plan_revision_impact",
        "materialize_plan",
        "materialize_latest_plan",
        "decide_approval_request",
        "approve_request",
        "reject_request",
    }



def _build_autopilot_summary(
    requested_req: ProjectActionRequest,
    steps: list[dict],
    started_control_status: str | None,
    ending_control_status: str | None,
    termination_reason: str,
) -> dict:
    return {
        "max_steps": requested_req.max_steps,
        "max_mutating_steps": requested_req.max_mutating_steps,
        "executed_step_count": len(steps),
        "mutating_step_count": sum(1 for step in steps if step.get("mutating")),
        "started_control_status": started_control_status,
        "ending_control_status": ending_control_status,
        "executed_reason_codes": [step.get("reason_code") for step in steps if step.get("reason_code")],
        "stop_on_reason_codes": requested_req.stop_on_reason_codes,
        "stop_on_control_statuses": requested_req.stop_on_control_statuses,
        "allowed_automation_modes": requested_req.allowed_automation_modes,
        "require_eligible_for_autopilot": requested_req.require_eligible_for_autopilot,
        "block_human_gate_actions": requested_req.block_human_gate_actions,
        "termination_reason": termination_reason,
    }



def _project_action_result_summary(executed_req: ProjectActionRequest, action_result: dict | None) -> dict:
    action_result = action_result or {}
    if action_result.get("record_kind") in {
        "recommended_action_preview",
        "recommended_action_policy_blocked",
        "blocker_resolution_preview",
        "blocker_resolution_autopilot_preview",
        "blocker_resolution_autopilot_run",
        "autopilot_preview",
        "autopilot_run",
    }:
        return action_result
    if executed_req.action in {"create_clarify_draft", "create_clarify_revision", "revise_clarify_draft"}:
        return {
            "record_kind": "project_spec",
            "spec_id": action_result.get("id"),
            "version": action_result.get("version"),
            "status": action_result.get("status"),
        }
    if executed_req.action in {"create_plan_draft", "create_plan_revision", "revise_plan_draft", "confirm_latest_revision_impact", "confirm_plan_revision_impact"}:
        return {
            "record_kind": "project_plan",
            "plan_id": action_result.get("id"),
            "version": action_result.get("version"),
            "status": action_result.get("status"),
        }
    if executed_req.action in {"materialize_plan", "materialize_latest_plan"}:
        return {
            "record_kind": "materialized_plan",
            "plan_id": action_result.get("plan_id"),
            "created_milestone_count": len(action_result.get("created_milestones") or []),
            "created_task_count": len(action_result.get("created_tasks") or []),
            "created_task_ids": [task.get("task_id") for task in action_result.get("created_tasks") or []],
        }
    if executed_req.action in {"decide_approval_request", "approve_request", "reject_request"}:
        return {
            "record_kind": "approval_request",
            "approval_request_id": action_result.get("id"),
            "status": action_result.get("status"),
            "task_id": action_result.get("task_id"),
            "milestone_id": action_result.get("milestone_id"),
        }
    return {"record_kind": "unknown"}



def _project_action_target_refs(executed_req: ProjectActionRequest, action_result: dict) -> dict:
    refs: dict = {}
    if executed_req.action in {"create_clarify_draft", "create_clarify_revision", "revise_clarify_draft"} and isinstance(action_result, dict):
        refs["spec_id"] = action_result.get("id")
    elif executed_req.action in {"create_plan_draft", "create_plan_revision", "revise_plan_draft", "confirm_latest_revision_impact", "confirm_plan_revision_impact"} and isinstance(action_result, dict):
        refs["plan_id"] = action_result.get("id")
    elif executed_req.action in {"materialize_plan", "materialize_latest_plan"} and isinstance(action_result, dict):
        refs["plan_id"] = action_result.get("plan_id")
    elif executed_req.action in {"decide_approval_request", "approve_request", "reject_request"} and isinstance(action_result, dict):
        refs["approval_request_id"] = action_result.get("id")
    return refs



def _blocker_resolution_policy_summary(blocker: dict, req: ProjectActionRequest) -> dict:
    code = blocker.get("code")
    allowed = list(req.allowed_blocker_codes or [])
    blocked = list(req.blocked_blocker_codes or [])
    violations: list[dict] = []

    if blocked and code in blocked:
        violations.append({"type": "blocked_blocker_code", "blocker_code": code})
    if allowed and code not in allowed:
        violations.append({"type": "not_in_allowed_blocker_codes", "blocker_code": code, "allowed_blocker_codes": allowed})

    return {
        "blocker_code": code,
        "allowed_blocker_codes": allowed,
        "blocked_blocker_codes": blocked,
        "permitted": not violations,
        "violations": violations,
    }



def _build_blocker_resolution_summary(
    req: ProjectActionRequest,
    steps: list[dict],
    termination_reason: str,
    current_snapshot: dict | None = None,
) -> dict:
    remaining_action = None
    remaining_blockers = []
    remaining_human_gates = 0
    remaining_control_status = None
    if current_snapshot:
        project_state = _project_action_state(current_snapshot["project"]["id"], current_snapshot) if current_snapshot.get("project", {}).get("id") else None
        if project_state:
            remaining_action = project_state.get("recommended_operator_action")
            remaining_blockers = list(project_state.get("autopilot_blockers") or [])
            remaining_human_gates = 1 if project_state.get("human_gate_required") else 0
            remaining_control_status = project_state.get("control_status")

    return {
        "max_steps": req.max_steps,
        "resolved_blocker_count": len(steps),
        "resolved_blocker_codes": [step.get("blocker", {}).get("code") for step in steps if step.get("blocker")],
        "remaining_blockers": remaining_blockers,
        "remaining_human_gates": remaining_human_gates,
        "remaining_control_status": remaining_control_status,
        "blocker_resolution_mode": (
            "policy_gated" if req.allowed_blocker_codes or req.blocked_blocker_codes else "best_effort"
        ),
        "allowed_blocker_codes": req.allowed_blocker_codes,
        "blocked_blocker_codes": req.blocked_blocker_codes,
        "termination_reason": termination_reason,
        "next_recommended_action": _project_action_descriptor(remaining_action),
    }



def _resolve_recommended_blocker_request(
    project_id: int,
    snapshot: dict,
    req: ProjectActionRequest,
) -> tuple[ProjectActionRequest, dict, dict, dict]:
    state = _project_action_state(project_id, snapshot)
    recommended = state.get("recommended_operator_action")
    if not recommended:
        raise HTTPException(status_code=409, detail={"message": "no recommended operator action available", "project_id": project_id})

    blockers = list(recommended.get("autopilot_blockers") or [])
    if req.blocker_code is not None:
        blockers = [blocker for blocker in blockers if blocker.get("code") == req.blocker_code]
        if not blockers:
            raise HTTPException(
                status_code=404,
                detail={
                    "message": "requested blocker not found on recommended action",
                    "project_id": project_id,
                    "blocker_code": req.blocker_code,
                    "recommended_action": _project_action_descriptor(recommended),
                },
            )

    blocker = next((b for b in blockers if b.get("resolvable_by_action") and b.get("resolution_action")), None)
    if blocker is None:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "recommended blocker is not directly resolvable by action",
                "project_id": project_id,
                "recommended_action": _project_action_descriptor(recommended),
                "blockers": blockers,
            },
        )

    blocker_policy = _blocker_resolution_policy_summary(blocker, req)
    if not blocker_policy["permitted"]:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "recommended blocker blocked by policy",
                "project_id": project_id,
                "recommended_action": _project_action_descriptor(recommended),
                "blocker": blocker,
                "blocker_policy": blocker_policy,
            },
        )

    resolution_payload = dict(blocker.get("resolution_payload") or {})
    resolved_req = ProjectActionRequest(
        action=blocker.get("resolution_action"),
        actor=req.actor,
        summary=req.summary,
        note=req.note,
        spec_id=req.spec_id if req.spec_id is not None else resolution_payload.get("spec_id"),
        plan_id=req.plan_id if req.plan_id is not None else resolution_payload.get("plan_id"),
        approval_request_id=(
            req.approval_request_id if req.approval_request_id is not None else resolution_payload.get("approval_request_id")
        ),
        blocker_code=blocker.get("code"),
        overrides=req.overrides or resolution_payload.get("overrides") or {},
        repo_subdir=req.repo_subdir,
        priority=req.priority,
        allow_existing=req.allow_existing,
        dry_run=req.dry_run,
        max_steps=req.max_steps,
        max_mutating_steps=req.max_mutating_steps,
        allowed_reason_codes=req.allowed_reason_codes,
        blocked_reason_codes=req.blocked_reason_codes,
        allowed_blocker_codes=req.allowed_blocker_codes,
        blocked_blocker_codes=req.blocked_blocker_codes,
        allowed_automation_modes=req.allowed_automation_modes,
        require_eligible_for_autopilot=req.require_eligible_for_autopilot,
        block_human_gate_actions=req.block_human_gate_actions,
        stop_on_reason_codes=req.stop_on_reason_codes,
        stop_on_control_statuses=req.stop_on_control_statuses,
    )
    return resolved_req, recommended, blocker, blocker_policy



def _project_action_trace_payload(
    requested_req: ProjectActionRequest,
    executed_req: ProjectActionRequest,
    action_result: dict | None,
    before_state: dict | None = None,
    result_snapshot: dict | None = None,
    error_detail=None,
) -> dict:
    requested_alias = requested_req.action if requested_req.action in {"run_recommended", "run_next"} else None
    payload = {
        "requested_action": requested_req.action,
        "executed_action": executed_req.action,
        "actor": executed_req.actor,
        "request_used_alias": requested_alias is not None,
        "requested_alias": requested_alias,
        "requested_request": _project_action_request_payload(requested_req),
        "executed_request": _project_action_request_payload(executed_req),
        "action_result": _project_action_result_summary(executed_req, action_result),
    }
    payload.update(_project_action_target_refs(executed_req, action_result or {}))

    if before_state is not None:
        payload["control_status_before"] = before_state.get("control_status")
        payload["recommended_action_before"] = _project_action_descriptor(before_state.get("recommended_operator_action"))
        payload["before_control_summary"] = before_state.get("control_summary")
    if result_snapshot is not None:
        payload["resulting_control_status"] = result_snapshot.get("control_status")
        payload["next_recommended_action"] = _project_action_descriptor(result_snapshot.get("recommended_operator_action"))
        payload["pending_operator_action_count_after"] = len(result_snapshot.get("pending_operator_actions") or [])
        payload["after_control_summary"] = result_snapshot.get("after_control_summary") or result_snapshot.get("control_summary")
        payload["control_transition"] = result_snapshot.get("control_transition")
    if error_detail is not None:
        payload["error"] = error_detail
    return payload



def _recommended_action_policy_summary(recommended: dict, req: ProjectActionRequest) -> dict:
    reason_code = recommended.get("reason_code")
    automation_mode = recommended.get("automation_mode")
    eligible_for_autopilot = bool(recommended.get("eligible_for_autopilot", False))
    human_gate_required = bool(recommended.get("human_gate_required", False))
    autopilot_blockers = list(recommended.get("autopilot_blockers") or [])
    allowed = list(req.allowed_reason_codes or [])
    blocked = list(req.blocked_reason_codes or [])
    allowed_automation_modes = list(req.allowed_automation_modes or [])
    violations: list[dict] = []

    if blocked and reason_code in blocked:
        violations.append({"type": "blocked_reason_code", "reason_code": reason_code})
    if allowed and reason_code not in allowed:
        violations.append({"type": "not_in_allowed_reason_codes", "reason_code": reason_code, "allowed_reason_codes": allowed})
    if allowed_automation_modes and automation_mode not in allowed_automation_modes:
        violations.append(
            {
                "type": "not_in_allowed_automation_modes",
                "automation_mode": automation_mode,
                "allowed_automation_modes": allowed_automation_modes,
            }
        )
    if req.require_eligible_for_autopilot and not eligible_for_autopilot:
        violations.append(
            {
                "type": "not_autopilot_eligible",
                "automation_mode": automation_mode,
                "autopilot_blockers": autopilot_blockers,
            }
        )
    if req.block_human_gate_actions and human_gate_required:
        violations.append(
            {
                "type": "human_gate_required",
                "automation_mode": automation_mode,
                "autopilot_blockers": autopilot_blockers,
            }
        )

    return {
        "reason_code": reason_code,
        "automation_mode": automation_mode,
        "eligible_for_autopilot": eligible_for_autopilot,
        "human_gate_required": human_gate_required,
        "autopilot_blockers": autopilot_blockers,
        "allowed_reason_codes": allowed,
        "blocked_reason_codes": blocked,
        "allowed_automation_modes": allowed_automation_modes,
        "require_eligible_for_autopilot": req.require_eligible_for_autopilot,
        "block_human_gate_actions": req.block_human_gate_actions,
        "permitted": not violations,
        "violations": violations,
    }



def _predicted_action_descriptor(kind: str, title: str, reason_code: str, *, detail: str, priority: int, controller_action: str, reason_context: dict | None = None) -> dict:
    controller_payload = {"action": controller_action}
    result = {
        "kind": kind,
        "title": title,
        "detail": detail,
        "priority": priority,
        "reason_code": reason_code,
        "reason_context": reason_context or {},
        "controller_payload": controller_payload,
    }
    result.update(_automation_profile(reason_code, controller_payload=controller_payload, reason_context=result.get("reason_context")))
    return result



def _uncertainty_rank(level: str | None) -> int:
    return {None: 0, "low": 1, "medium": 2, "high": 3}.get(level, 0)



def _predict_recommended_followup(recommended: dict, current_control_status: str | None) -> dict:
    reason_code = recommended.get("reason_code")
    if reason_code == "project_has_no_spec":
        return {
            "predicted_control_status_after": "clarifying",
            "prediction_confidence": "high",
            "prediction_note": "Creating the first clarify draft usually makes plan drafting the next controller action.",
            "requires_human_input": False,
            "uncertainty_level": "low",
            "uncertainty_reason": None,
            "next_recommended_action": _predicted_action_descriptor(
                "create_plan_draft",
                "Create plan draft",
                "project_has_spec_but_no_plan",
                detail="Predicted next step after clarify draft creation.",
                priority=95,
                controller_action="create_plan_draft",
                reason_context={"predicted": True},
            ),
        }
    if reason_code == "project_has_spec_but_no_plan":
        return {
            "predicted_control_status_after": "planned",
            "prediction_confidence": "high",
            "prediction_note": "Once a first plan exists, materialization is usually the next recommended action.",
            "requires_human_input": False,
            "uncertainty_level": "low",
            "uncertainty_reason": None,
            "next_recommended_action": _predicted_action_descriptor(
                "materialize_plan",
                "Materialize latest plan",
                "latest_plan_ready_to_materialize",
                detail="Predicted next step after plan draft creation.",
                priority=80,
                controller_action="materialize_latest_plan",
                reason_context={"predicted": True},
            ),
        }
    if reason_code == "latest_revision_needs_confirmation":
        return {
            "predicted_control_status_after": current_control_status or "planned",
            "prediction_confidence": "medium",
            "prediction_note": "After revision impact confirmation, the latest plan is typically ready to materialize.",
            "requires_human_input": True,
            "uncertainty_level": "medium",
            "uncertainty_reason": "revision_confirmation_required",
            "next_recommended_action": _predicted_action_descriptor(
                "materialize_plan",
                "Materialize latest plan",
                "latest_plan_ready_to_materialize",
                detail="Predicted next step after revision confirmation.",
                priority=80,
                controller_action="materialize_latest_plan",
                reason_context={"predicted": True, "after_confirmation": True},
            ),
        }
    if reason_code == "latest_plan_ready_to_materialize":
        return {
            "predicted_control_status_after": "apply_pending",
            "prediction_confidence": "high",
            "prediction_note": "Materialization normally creates an apply approval gate before live apply proceeds.",
            "requires_human_input": False,
            "uncertainty_level": "low",
            "uncertainty_reason": None,
            "next_recommended_action": _predicted_action_descriptor(
                "decide_approval_request",
                "Decide pending approval",
                "pending_approval_request",
                detail="Predicted next step after plan materialization.",
                priority=70,
                controller_action="approve_request",
                reason_context={"predicted": True, "approval_kind": "apply"},
            ),
        }
    if reason_code == "pending_approval_request":
        return {
            "predicted_control_status_after": "executing",
            "prediction_confidence": "low",
            "prediction_note": "After approval, runtime execution depends on live task/dependency state, so later recommendations are not predicted further.",
            "requires_human_input": True,
            "uncertainty_level": "high",
            "uncertainty_reason": "approval_and_runtime_state_required",
            "next_recommended_action": None,
            "prediction_stop_reason": "runtime_state_becomes_dynamic",
        }
    if reason_code in {"spec_revision_available", "plan_revision_available"}:
        return {
            "predicted_control_status_after": current_control_status,
            "prediction_confidence": "low",
            "prediction_note": "Revision branches depend on human-provided overrides, so dry-run planning stops before guessing follow-up steps.",
            "requires_human_input": True,
            "uncertainty_level": "high",
            "uncertainty_reason": "revision_input_required",
            "next_recommended_action": None,
            "prediction_stop_reason": "revision_input_required",
        }
    return {
        "predicted_control_status_after": current_control_status,
        "prediction_confidence": "low",
        "prediction_note": "No deterministic follow-up prediction is defined for this recommended action yet.",
        "requires_human_input": False,
        "uncertainty_level": "medium",
        "uncertainty_reason": "prediction_not_defined",
        "next_recommended_action": None,
        "prediction_stop_reason": "prediction_not_defined",
    }



def _build_autopilot_dry_run_plan(project_id: int, req: ProjectActionRequest, snapshot: dict) -> dict:
    max_steps = max(1, req.max_steps)
    current_state = _project_action_state(project_id, snapshot)
    current_control_status = current_state.get("control_status")
    preview_steps: list[dict] = []
    mutating_step_count = 0
    termination_reason = "dry_run_preview"
    termination_detail: dict | None = None

    current_recommended = None
    current_resolved_req = None
    current_policy = None

    for step_index in range(1, max_steps + 1):
        if step_index == 1:
            try:
                current_resolved_req, current_recommended, current_policy = _resolve_recommended_project_action_request(project_id, snapshot, req)
            except HTTPException as exc:
                detail = exc.detail
                message = detail.get("message") if isinstance(detail, dict) else None
                termination_reason = "stopped_by_error"
                if message == "no recommended operator action available":
                    termination_reason = "no_recommended_action"
                elif message == "recommended action blocked by policy":
                    termination_reason = "policy_blocked"
                termination_detail = detail
                break
        elif current_recommended is None or current_resolved_req is None or current_policy is None:
            termination_reason = "prediction_exhausted"
            break

        reason_code = current_recommended.get("reason_code")
        if reason_code and reason_code in (req.stop_on_reason_codes or []):
            termination_reason = "stop_on_reason_code"
            termination_detail = {
                "stopped_on_reason_code": reason_code,
                "stopped_before_action": _project_action_descriptor(current_recommended),
            }
            break

        if req.max_mutating_steps is not None and _is_mutating_project_action(current_resolved_req.action) and mutating_step_count >= max(0, req.max_mutating_steps):
            termination_reason = "max_mutating_steps_reached"
            termination_detail = {
                "max_mutating_steps": req.max_mutating_steps,
                "stopped_before_action": _project_action_descriptor(current_recommended),
            }
            break

        prediction = _predict_recommended_followup(current_recommended, current_control_status)
        step = {
            "step": step_index,
            "recommended_action": _project_action_descriptor(current_recommended),
            "policy": current_policy,
            "will_execute_action": current_resolved_req.action,
            "mutating": _is_mutating_project_action(current_resolved_req.action),
            "predicted_control_status_after": prediction.get("predicted_control_status_after"),
            "prediction_confidence": prediction.get("prediction_confidence"),
            "prediction_note": prediction.get("prediction_note"),
            "requires_human_input": bool(prediction.get("requires_human_input", False)),
            "uncertainty_level": prediction.get("uncertainty_level"),
            "uncertainty_reason": prediction.get("uncertainty_reason"),
            "next_recommended_action": _project_action_descriptor(prediction.get("next_recommended_action")),
        }
        preview_steps.append(step)
        if step["mutating"]:
            mutating_step_count += 1
        current_control_status = prediction.get("predicted_control_status_after") or current_control_status

        if current_control_status and current_control_status in (req.stop_on_control_statuses or []):
            termination_reason = "stop_on_control_status"
            termination_detail = {"stopped_on_control_status": current_control_status}
            break

        if prediction.get("prediction_stop_reason"):
            termination_reason = prediction["prediction_stop_reason"]
            termination_detail = {"prediction_note": prediction.get("prediction_note")}
            break

        predicted_next_action = prediction.get("next_recommended_action")
        if not predicted_next_action:
            termination_reason = "prediction_exhausted"
            break

        current_recommended = predicted_next_action
        current_policy = _recommended_action_policy_summary(current_recommended, req)
        if not current_policy.get("permitted"):
            termination_reason = "policy_blocked"
            termination_detail = {
                "recommended_action": _project_action_descriptor(current_recommended),
                "policy": current_policy,
            }
            break
        current_resolved_req = ProjectActionRequest(
            action=((current_recommended.get("controller_payload") or {}).get("action") or current_recommended.get("kind") or "unknown"),
            actor=req.actor,
            repo_subdir=req.repo_subdir,
            priority=req.priority,
            allow_existing=req.allow_existing,
            dry_run=req.dry_run,
            max_steps=req.max_steps,
            max_mutating_steps=req.max_mutating_steps,
            allowed_reason_codes=req.allowed_reason_codes,
            blocked_reason_codes=req.blocked_reason_codes,
            allowed_blocker_codes=req.allowed_blocker_codes,
            blocked_blocker_codes=req.blocked_blocker_codes,
            allowed_automation_modes=req.allowed_automation_modes,
            require_eligible_for_autopilot=req.require_eligible_for_autopilot,
            block_human_gate_actions=req.block_human_gate_actions,
            stop_on_reason_codes=req.stop_on_reason_codes,
            stop_on_control_statuses=req.stop_on_control_statuses,
        )

    highest_uncertainty_level = None
    for step in preview_steps:
        if _uncertainty_rank(step.get("uncertainty_level")) > _uncertainty_rank(highest_uncertainty_level):
            highest_uncertainty_level = step.get("uncertainty_level")

    requires_human_input = any(step.get("requires_human_input") for step in preview_steps)
    autopilot_blockers: list[dict] = []
    for step in preview_steps:
        for blocker in (step.get("recommended_action") or {}).get("autopilot_blockers") or []:
            autopilot_blockers.append(blocker)
    if termination_reason == "policy_blocked":
        autopilot_blockers.append(
            _make_autopilot_blocker(
                "policy_blocked",
                severity="high",
                message="The predicted next action is blocked by the current automation policy.",
            )
        )
    if termination_reason == "stop_on_control_status":
        autopilot_blockers.append(
            _make_autopilot_blocker(
                "control_status_boundary",
                severity="info",
                message="Dry-run planning stopped at a configured control-status boundary.",
            )
        )
    if termination_reason == "stop_on_reason_code":
        autopilot_blockers.append(
            _make_autopilot_blocker(
                "reason_code_boundary",
                severity="info",
                message="Dry-run planning stopped at a configured reason-code boundary.",
            )
        )

    summary = {
        "max_steps": req.max_steps,
        "max_mutating_steps": req.max_mutating_steps,
        "planned_step_count": len(preview_steps),
        "planned_mutating_step_count": mutating_step_count,
        "started_control_status": (snapshot.get("project") or {}).get("control_status"),
        "predicted_ending_control_status": current_control_status,
        "predicted_reason_codes": [step.get("recommended_action", {}).get("reason_code") for step in preview_steps if step.get("recommended_action")],
        "requires_human_input": requires_human_input,
        "highest_uncertainty_level": highest_uncertainty_level,
        "uncertainty_reasons": [step.get("uncertainty_reason") for step in preview_steps if step.get("uncertainty_reason")],
        "automation_mode": (
            "human_gate_required"
            if requires_human_input
            else "policy_gated" if highest_uncertainty_level in {"medium", "high"} else "autopilot_eligible"
        ),
        "eligible_for_autopilot": (not requires_human_input and highest_uncertainty_level != "high"),
        "autopilot_blockers": list({blocker["code"]: blocker for blocker in autopilot_blockers if blocker}.values()),
        "allowed_automation_modes": req.allowed_automation_modes,
        "require_eligible_for_autopilot": req.require_eligible_for_autopilot,
        "block_human_gate_actions": req.block_human_gate_actions,
        "stop_on_reason_codes": req.stop_on_reason_codes,
        "stop_on_control_statuses": req.stop_on_control_statuses,
        "termination_reason": termination_reason,
    }
    return {
        "record_kind": "autopilot_preview",
        "autopilot_summary": summary,
        "preview_steps": preview_steps,
        "termination_reason": termination_reason,
        "termination_detail": termination_detail,
    }



def _resolve_recommended_project_action_request(project_id: int, snapshot: dict, req: ProjectActionRequest) -> tuple[ProjectActionRequest, dict, dict]:
    latest_plan = snapshot.get("latest_plan")
    latest_plan_guard = _compute_materialization_guard(project_id, latest_plan) if latest_plan else None
    latest_plan_materialized = bool(latest_plan and list_plan_tasks(project_id, latest_plan["id"]))
    pending_operator_actions = _build_pending_operator_actions(project_id, snapshot, latest_plan_guard, latest_plan_materialized)
    if not pending_operator_actions:
        raise HTTPException(status_code=409, detail={"message": "no recommended operator action available", "project_id": project_id})

    recommended = pending_operator_actions[0]
    policy = _recommended_action_policy_summary(recommended, req)
    if not policy["permitted"]:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "recommended action blocked by policy",
                "project_id": project_id,
                "recommended_action": _project_action_descriptor(recommended),
                "policy": policy,
            },
        )

    controller_payload = dict(recommended.get("controller_payload") or {})
    action = controller_payload.get("action")
    if not action:
        raise HTTPException(status_code=500, detail={"message": "recommended action is missing controller payload", "project_id": project_id})

    resolved_req = ProjectActionRequest(
        action=action,
        actor=req.actor or controller_payload.get("actor") or "human",
        summary=req.summary,
        note=req.note,
        spec_id=req.spec_id if req.spec_id is not None else controller_payload.get("spec_id"),
        plan_id=req.plan_id if req.plan_id is not None else controller_payload.get("plan_id"),
        approval_request_id=(
            req.approval_request_id if req.approval_request_id is not None else controller_payload.get("approval_request_id")
        ),
        overrides=req.overrides or controller_payload.get("overrides") or {},
        repo_subdir=req.repo_subdir,
        priority=req.priority,
        allow_existing=req.allow_existing,
        dry_run=req.dry_run,
        max_steps=req.max_steps,
        max_mutating_steps=req.max_mutating_steps,
        allowed_reason_codes=req.allowed_reason_codes,
        blocked_reason_codes=req.blocked_reason_codes,
        allowed_blocker_codes=req.allowed_blocker_codes,
        blocked_blocker_codes=req.blocked_blocker_codes,
        allowed_automation_modes=req.allowed_automation_modes,
        require_eligible_for_autopilot=req.require_eligible_for_autopilot,
        block_human_gate_actions=req.block_human_gate_actions,
        stop_on_reason_codes=req.stop_on_reason_codes,
        stop_on_control_statuses=req.stop_on_control_statuses,
    )
    return resolved_req, recommended, policy



def _execute_recommended_autopilot(project_id: int, req: ProjectActionRequest, snapshot: dict | None = None) -> tuple[ProjectActionRequest, dict, str]:
    snapshot = snapshot or get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    if req.dry_run:
        return (
            ProjectActionRequest(action="autopilot_preview", actor=req.actor),
            _build_autopilot_dry_run_plan(project_id, req, snapshot),
            "project_action_previewed",
        )

    max_steps = max(1, req.max_steps)
    max_mutating_steps = req.max_mutating_steps if req.max_mutating_steps is None else max(0, req.max_mutating_steps)
    step_summaries: list[dict] = []
    current_snapshot = snapshot
    started_control_status = (snapshot.get("project") or {}).get("control_status")

    for step_index in range(1, max_steps + 1):
        try:
            resolved_req, recommended, policy = _resolve_recommended_project_action_request(project_id, current_snapshot, req)
        except HTTPException as exc:
            if not step_summaries:
                raise
            detail = exc.detail
            message = detail.get("message") if isinstance(detail, dict) else None
            termination_reason = "stopped_by_error"
            if message == "no recommended operator action available":
                termination_reason = "no_recommended_action"
            elif message == "recommended action blocked by policy":
                termination_reason = "policy_blocked"
            ending_control_status = ((current_snapshot.get("project") or {}).get("control_status"))
            return (
                ProjectActionRequest(action="autopilot_run", actor=req.actor),
                {
                    "record_kind": "autopilot_run",
                    "steps": step_summaries,
                    "autopilot_summary": _build_autopilot_summary(req, step_summaries, started_control_status, ending_control_status, termination_reason),
                    "termination_reason": termination_reason,
                    "termination_detail": detail,
                },
                "project_action_executed",
            )

        reason_code = recommended.get("reason_code")

        if reason_code and reason_code in (req.stop_on_reason_codes or []):
            if not step_summaries:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "message": "recommended action stopped by stop_on_reason_codes",
                        "project_id": project_id,
                        "recommended_action": _project_action_descriptor(recommended),
                        "stop_on_reason_codes": req.stop_on_reason_codes,
                    },
                )
            ending_control_status = ((current_snapshot.get("project") or {}).get("control_status"))
            return (
                ProjectActionRequest(action="autopilot_run", actor=req.actor),
                {
                    "record_kind": "autopilot_run",
                    "steps": step_summaries,
                    "autopilot_summary": _build_autopilot_summary(req, step_summaries, started_control_status, ending_control_status, "stop_on_reason_code"),
                    "termination_reason": "stop_on_reason_code",
                    "stopped_on_reason_code": reason_code,
                    "stopped_before_action": _project_action_descriptor(recommended),
                },
                "project_action_executed",
            )

        if max_mutating_steps is not None and _is_mutating_project_action(resolved_req.action):
            mutating_step_count = sum(1 for step in step_summaries if step.get("mutating"))
            if mutating_step_count >= max_mutating_steps:
                if not step_summaries:
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "message": "recommended action stopped by max_mutating_steps",
                            "project_id": project_id,
                            "max_mutating_steps": max_mutating_steps,
                            "recommended_action": _project_action_descriptor(recommended),
                        },
                    )
                ending_control_status = ((current_snapshot.get("project") or {}).get("control_status"))
                return (
                    ProjectActionRequest(action="autopilot_run", actor=req.actor),
                    {
                        "record_kind": "autopilot_run",
                        "steps": step_summaries,
                        "autopilot_summary": _build_autopilot_summary(req, step_summaries, started_control_status, ending_control_status, "max_mutating_steps_reached"),
                        "termination_reason": "max_mutating_steps_reached",
                        "max_mutating_steps": max_mutating_steps,
                        "stopped_before_action": _project_action_descriptor(recommended),
                    },
                    "project_action_executed",
                )

        step_executed_req, step_action_result, _ = _execute_project_action(project_id, resolved_req, current_snapshot)
        step_summaries.append(
            {
                "step": step_index,
                "executed_action": step_executed_req.action,
                "reason_code": reason_code,
                "mutating": _is_mutating_project_action(step_executed_req.action),
                "recommended_action": _project_action_descriptor(recommended),
                "result": _project_action_result_summary(step_executed_req, step_action_result),
            }
        )
        current_snapshot = get_project(project_id)
        if not current_snapshot:
            raise HTTPException(status_code=404, detail=f"project not found after action execution: {project_id}")

        current_control_status = ((current_snapshot.get("project") or {}).get("control_status"))
        if current_control_status and current_control_status in (req.stop_on_control_statuses or []):
            return (
                ProjectActionRequest(action="autopilot_run", actor=req.actor),
                {
                    "record_kind": "autopilot_run",
                    "steps": step_summaries,
                    "autopilot_summary": _build_autopilot_summary(req, step_summaries, started_control_status, current_control_status, "stop_on_control_status"),
                    "termination_reason": "stop_on_control_status",
                    "stopped_on_control_status": current_control_status,
                },
                "project_action_executed",
            )

    ending_control_status = ((current_snapshot.get("project") or {}).get("control_status"))
    return (
        ProjectActionRequest(action="autopilot_run", actor=req.actor),
        {
            "record_kind": "autopilot_run",
            "steps": step_summaries,
            "autopilot_summary": _build_autopilot_summary(req, step_summaries, started_control_status, ending_control_status, "max_steps_reached"),
            "termination_reason": "max_steps_reached",
        },
        "project_action_executed",
    )



def _execute_resolve_blockers_loop(project_id: int, req: ProjectActionRequest, snapshot: dict | None = None) -> tuple[ProjectActionRequest, dict, str]:
    snapshot = snapshot or get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")

    max_steps = max(1, req.max_steps)
    step_summaries: list[dict] = []
    current_snapshot = snapshot

    if req.dry_run:
        try:
            resolved_req, recommended, blocker, blocker_policy = _resolve_recommended_blocker_request(project_id, current_snapshot, req)
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else None
            if detail and detail.get("message") in {
                "recommended blocker blocked by policy",
                "recommended blocker is not directly resolvable by action",
                "no recommended operator action available",
            }:
                return (
                    ProjectActionRequest(action="blocker_resolution_preview", actor=req.actor),
                    {
                        "record_kind": "blocker_resolution_autopilot_preview",
                        "max_steps": max_steps,
                        "preview_steps": [],
                        "termination_reason": detail.get("message"),
                        "termination_detail": detail,
                        "autopilot_summary": {
                            "max_steps": max_steps,
                            "planned_step_count": 0,
                            "automation_mode": "human_gate_required",
                            "eligible_for_autopilot": False,
                            "autopilot_blockers": detail.get("blockers") or ([detail.get("blocker")] if detail.get("blocker") else []),
                            "allowed_blocker_codes": req.allowed_blocker_codes,
                            "blocked_blocker_codes": req.blocked_blocker_codes,
                            "termination_reason": detail.get("message"),
                        },
                        "blocker_resolution_summary": _build_blocker_resolution_summary(req, [], detail.get("message"), current_snapshot),
                    },
                    "project_action_previewed",
                )
            raise
        preview_steps = [
            {
                "step": 1,
                "recommended_action": _project_action_descriptor(recommended),
                "blocker": blocker,
                "blocker_policy": blocker_policy,
                "will_execute_action": resolved_req.action,
                "resolution_request": _project_action_request_payload(resolved_req),
                "prediction_note": "Further blocker resolution steps depend on live project state after each resolution.",
                "prediction_confidence": "low",
            }
        ]
        return (
            ProjectActionRequest(action="blocker_resolution_preview", actor=req.actor),
            {
                "record_kind": "blocker_resolution_autopilot_preview",
                "max_steps": max_steps,
                "preview_steps": preview_steps,
                "termination_reason": "dry_run_preview",
                "autopilot_summary": {
                    "max_steps": max_steps,
                    "planned_step_count": 1,
                    "automation_mode": "human_gate_required",
                    "eligible_for_autopilot": False,
                    "autopilot_blockers": [blocker],
                    "allowed_blocker_codes": req.allowed_blocker_codes,
                    "blocked_blocker_codes": req.blocked_blocker_codes,
                    "termination_reason": "dry_run_preview",
                },
                "blocker_resolution_summary": _build_blocker_resolution_summary(req, [], "dry_run_preview", current_snapshot),
            },
            "project_action_previewed",
        )

    for step_index in range(1, max_steps + 1):
        try:
            resolved_req, recommended, blocker, blocker_policy = _resolve_recommended_blocker_request(project_id, current_snapshot, req)
        except HTTPException as exc:
            if not step_summaries:
                raise
            detail = exc.detail
            message = detail.get("message") if isinstance(detail, dict) else None
            termination_reason = "stopped_by_error"
            if message == "no recommended operator action available":
                termination_reason = "no_recommended_action"
            elif message == "recommended blocker is not directly resolvable by action":
                termination_reason = "no_resolvable_blocker"
            elif message == "recommended blocker blocked by policy":
                termination_reason = "blocker_policy_blocked"
            return (
                ProjectActionRequest(action="resolve_all_resolvable_blockers", actor=req.actor),
                {
                    "record_kind": "blocker_resolution_autopilot_run",
                    "executed_step_count": len(step_summaries),
                    "steps": step_summaries,
                    "termination_reason": termination_reason,
                    "termination_detail": detail,
                    "blocker_resolution_summary": _build_blocker_resolution_summary(req, step_summaries, termination_reason, current_snapshot),
                },
                "project_action_executed",
            )

        step_executed_req, step_action_result, _ = _execute_project_action(project_id, resolved_req, current_snapshot)
        step_summaries.append(
            {
                "step": step_index,
                "recommended_action": _project_action_descriptor(recommended),
                "blocker": blocker,
                "blocker_policy": blocker_policy,
                "executed_action": step_executed_req.action,
                "result": _project_action_result_summary(step_executed_req, step_action_result),
            }
        )
        current_snapshot = get_project(project_id)
        if not current_snapshot:
            raise HTTPException(status_code=404, detail=f"project not found after blocker resolution: {project_id}")

    return (
        ProjectActionRequest(action="resolve_all_resolvable_blockers", actor=req.actor),
        {
            "record_kind": "blocker_resolution_autopilot_run",
            "executed_step_count": len(step_summaries),
            "steps": step_summaries,
            "termination_reason": "max_steps_reached",
            "blocker_resolution_summary": _build_blocker_resolution_summary(req, step_summaries, "max_steps_reached", current_snapshot),
        },
        "project_action_executed",
    )



def _execute_project_action(project_id: int, req: ProjectActionRequest, snapshot: dict | None = None) -> tuple[ProjectActionRequest, dict, str]:
    snapshot = snapshot or get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")

    if req.action in {"run_recommended", "run_next"}:
        if req.max_steps > 1 or req.stop_on_reason_codes or req.stop_on_control_statuses or req.max_mutating_steps is not None:
            return _execute_recommended_autopilot(project_id, req, snapshot)
        try:
            resolved_req, recommended, policy = _resolve_recommended_project_action_request(project_id, snapshot, req)
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else None
            if req.dry_run and detail:
                message = detail.get("message")
                if message == "no recommended operator action available":
                    return (
                        ProjectActionRequest(action="recommended_action_preview", actor=req.actor),
                        {
                            "record_kind": "recommended_action_preview",
                            "recommended_action": None,
                            "policy": None,
                            "will_execute_action": None,
                            "message": message,
                        },
                        "project_action_previewed",
                    )
                if message == "recommended action blocked by policy":
                    return (
                        ProjectActionRequest(action="recommended_action_preview", actor=req.actor),
                        {
                            "record_kind": "recommended_action_policy_blocked",
                            "recommended_action": detail.get("recommended_action"),
                            "policy": detail.get("policy"),
                            "will_execute_action": None,
                            "message": message,
                        },
                        "project_action_previewed",
                    )
            raise
        if req.dry_run:
            return (
                resolved_req,
                {
                    "record_kind": "recommended_action_preview",
                    "recommended_action": _project_action_descriptor(recommended),
                    "policy": policy,
                    "will_execute_action": resolved_req.action,
                },
                "project_action_previewed",
            )
        return _execute_project_action(project_id, resolved_req, snapshot)

    if req.action == "resolve_all_resolvable_blockers":
        return _execute_resolve_blockers_loop(project_id, req, snapshot)

    if req.action in {"resolve_recommended_blocker", "resolve_blocker"}:
        try:
            resolved_req, recommended, blocker, blocker_policy = _resolve_recommended_blocker_request(project_id, snapshot, req)
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else None
            if req.dry_run and detail and detail.get("message") in {
                "recommended blocker blocked by policy",
                "recommended blocker is not directly resolvable by action",
                "no recommended operator action available",
            }:
                return (
                    ProjectActionRequest(action="blocker_resolution_preview", actor=req.actor),
                    {
                        "record_kind": "blocker_resolution_preview",
                        "recommended_action": detail.get("recommended_action"),
                        "blocker": detail.get("blocker"),
                        "blocker_policy": detail.get("blocker_policy"),
                        "will_execute_action": None,
                        "resolution_request": None,
                        "message": detail.get("message"),
                    },
                    "project_action_previewed",
                )
            raise
        if req.dry_run:
            return (
                resolved_req,
                {
                    "record_kind": "blocker_resolution_preview",
                    "recommended_action": _project_action_descriptor(recommended),
                    "blocker": blocker,
                    "blocker_policy": blocker_policy,
                    "will_execute_action": resolved_req.action,
                    "resolution_request": _project_action_request_payload(resolved_req),
                },
                "project_action_previewed",
            )
        return _execute_project_action(project_id, resolved_req, snapshot)

    if req.action == "create_clarify_draft":
        action_result = create_clarify_draft_api(
            project_id,
            CreateClarifyDraftRequest(summary=req.summary),
        )
    elif req.action == "create_plan_draft":
        action_result = create_plan_draft_api(
            project_id,
            CreatePlanDraftRequest(
                summary=req.summary,
                spec_id=req.spec_id or (snapshot.get("latest_spec") or {}).get("id"),
            ),
        )
    elif req.action in {"create_clarify_revision", "revise_clarify_draft"}:
        base_spec = _require_project_spec(project_id, req.spec_id) if req.spec_id else snapshot.get("latest_spec")
        if not base_spec:
            raise HTTPException(status_code=400, detail=f"project has no spec to revise: {project_id}")
        action_result = revise_clarify_draft_api(
            project_id,
            ReviseClarifyDraftRequest(
                summary=req.summary,
                base_spec_id=base_spec["id"],
                overrides=req.overrides,
            ),
        )
    elif req.action in {"create_plan_revision", "revise_plan_draft"}:
        base_plan = _resolve_project_plan(snapshot, project_id, req.plan_id)
        action_result = revise_plan_draft_api(
            project_id,
            RevisePlanDraftRequest(
                summary=req.summary,
                spec_id=req.spec_id or (snapshot.get("latest_spec") or {}).get("id"),
                base_plan_id=base_plan["id"],
                overrides=req.overrides,
            ),
        )
    elif req.action in {"confirm_latest_revision_impact", "confirm_plan_revision_impact"}:
        plan = _resolve_project_plan(snapshot, project_id, req.plan_id)
        action_result = confirm_plan_revision_impact_api(
            project_id,
            ConfirmPlanRevisionImpactRequest(
                plan_id=plan["id"],
                confirmed_by=req.actor,
                note=req.note,
            ),
        )
    elif req.action in {"materialize_plan", "materialize_latest_plan"}:
        plan = _resolve_project_plan(snapshot, project_id, req.plan_id)
        action_result = materialize_plan_api(
            project_id,
            MaterializePlanRequest(
                plan_id=plan["id"],
                repo_subdir=req.repo_subdir,
                priority=req.priority,
                allow_existing=req.allow_existing,
            ),
        )
    elif req.action in {"decide_approval_request", "approve_request", "reject_request"}:
        approval_request_id = req.approval_request_id
        if approval_request_id is None:
            raise HTTPException(status_code=400, detail="approval_request_id is required for approval actions")
        approval = _require_project_approval_request(project_id, approval_request_id)
        decision_status = "rejected" if req.action == "reject_request" else "approved"
        action_result = decide_approval_request_api(
            approval["id"],
            DecideApprovalRequest(
                status=decision_status,
                decided_by=req.actor,
                decision_note=req.note,
            ),
        )
    else:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "unsupported project action",
                "action": req.action,
                "supported_actions": [
                    "create_clarify_draft",
                    "create_plan_draft",
                    "create_clarify_revision",
                    "revise_clarify_draft",
                    "create_plan_revision",
                    "revise_plan_draft",
                    "confirm_latest_revision_impact",
                    "confirm_plan_revision_impact",
                    "materialize_plan",
                    "materialize_latest_plan",
                    "decide_approval_request",
                    "approve_request",
                    "reject_request",
                    "run_recommended",
                    "run_next",
                    "resolve_recommended_blocker",
                    "resolve_blocker",
                    "resolve_all_resolvable_blockers",
                ],
            },
        )
    return req, action_result, "project_action_executed"


class ClarificationQuestionRecord(BaseModel):
    question_id: str
    category: str | None = None
    prompt: str
    rationale: str | None = None
    required: bool = True
    risk_level: str | None = None
    status: str = "open"
    answer: str | None = None
    answered_by: str | None = None
    answered_at: str | None = None


class ClarificationStateSnapshot(BaseModel):
    project_id: int
    spec_id: int | None = None
    spec_version: int | None = None
    status: str
    scope_frozen: bool = False
    scope_ready_to_freeze: bool = False
    question_count: int = 0
    answered_count: int = 0
    open_question_count: int = 0
    required_question_count: int = 0
    open_required_question_count: int = 0
    unresolved_risks: list[dict] = Field(default_factory=list)
    freeze_checklist: list[dict] = Field(default_factory=list)
    active_scope_decisions: dict | None = None
    open_questions: list[ClarificationQuestionRecord] = Field(default_factory=list)
    answered_questions: list[ClarificationQuestionRecord] = Field(default_factory=list)


class ClarificationItemRecord(BaseModel):
    id: int
    project_id: int
    item_key: str
    kind: str
    prompt: str
    rationale: str | None = None
    required: bool = True
    status: str
    priority: int
    owner_type: str | None = None
    owner_id: str | None = None
    source_type: str | None = None
    source_id: str | None = None
    required_by_phase: str | None = None
    resolution_type: str | None = None
    resolution_summary: str | None = None
    answer_text: str | None = None
    answered_by: str | None = None
    answered_at: datetime | None = None
    metadata_json: dict = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class ClarificationItemEventRecord(BaseModel):
    id: int
    clarification_item_id: int
    project_id: int
    event_type: str
    payload: dict = Field(default_factory=dict)
    created_at: datetime


class ClarificationLinkRecord(BaseModel):
    id: int
    clarification_item_id: int
    project_id: int
    target_type: str
    target_id: str
    link_type: str
    metadata_json: dict = Field(default_factory=dict)
    created_at: datetime


class ScopeDecisionRecord(BaseModel):
    id: int
    project_id: int
    decision_key: str
    source_clarification_item_id: int | None = None
    title: str
    summary: str | None = None
    decision_type: str
    status: str
    applies_to_phase: str | None = None
    payload_json: dict = Field(default_factory=dict)
    created_by: str
    created_at: datetime
    applied_at: datetime | None = None


class ScopeDecisionEventRecord(BaseModel):
    id: int
    scope_decision_id: int
    project_id: int
    event_type: str
    payload: dict = Field(default_factory=dict)
    created_at: datetime


class AnswerClarificationItemRecord(ClarificationItemRecord):
    derived_scope_decisions: list[ScopeDecisionRecord] = Field(default_factory=list)


class ProjectRecord(BaseModel):
    id: int
    project_key: str
    title: str
    raw_goal: str
    status: str
    control_status: str | None = None
    created_at: datetime
    updated_at: datetime


class ProjectSpecRecord(BaseModel):
    id: int
    project_id: int
    version: int
    status: str
    summary: str | None = None
    spec_json: dict
    created_at: datetime
    updated_at: datetime


class ProjectPlanRecord(BaseModel):
    id: int
    project_id: int
    spec_id: int | None = None
    version: int
    status: str
    summary: str | None = None
    plan_json: dict
    created_at: datetime
    updated_at: datetime


class MilestoneRecord(BaseModel):
    id: int
    project_id: int | None = None
    plan_version_id: int | None = None
    title: str
    description: str | None = None
    status: str
    sort_order: int
    created_at: datetime
    updated_at: datetime


class RoleProfileRecord(BaseModel):
    id: int
    project_id: int
    role_key: str
    display_name: str
    default_agent: str | None = None
    responsibility: str | None = None
    config: dict
    created_at: datetime
    updated_at: datetime


class TaskRoleAssignmentRecord(BaseModel):
    id: int
    task_id: int
    role_key: str
    agent_name: str | None = None
    assignment_source: str
    status: str
    metadata: dict
    created_at: datetime
    updated_at: datetime


class ProjectSnapshot(BaseModel):
    project: ProjectRecord
    latest_spec: ProjectSpecRecord | None = None
    latest_plan: ProjectPlanRecord | None = None
    latest_plan_guard: "MaterializationGuardSnapshot | None" = None
    latest_plan_guard_note: str | None = None
    active_scope_decisions: dict | None = None
    pending_operator_actions: list[dict] = Field(default_factory=list)
    recommended_operator_action: dict | None = None
    automation_mode: str | None = None
    eligible_for_autopilot: bool = False
    human_gate_required: bool = False
    autopilot_blockers: list[dict] = Field(default_factory=list)
    control_summary: ControlSummaryRecord | None = None
    milestones: list[MilestoneRecord]
    all_milestones_count: int = 0


class ProjectStatusSnapshot(BaseModel):
    project_id: int
    control_status: str
    latest_plan_guard: "MaterializationGuardSnapshot | None" = None
    latest_plan_guard_note: str | None = None
    active_scope_decisions: dict | None = None
    pending_operator_actions: list[dict] = Field(default_factory=list)
    recommended_operator_action: dict | None = None
    automation_mode: str | None = None
    eligible_for_autopilot: bool = False
    human_gate_required: bool = False
    autopilot_blockers: list[dict] = Field(default_factory=list)
    control_summary: ControlSummaryRecord | None = None


class ProjectEventRecord(BaseModel):
    id: int
    project_id: int
    event_type: str
    payload: dict
    created_at: datetime


class MaterializedTaskRecord(BaseModel):
    task_id: int
    title: str
    description: str
    status: str
    priority: int
    milestone_id: int | None = None
    board_lane: str | None = None
    orchestrator_agent: str | None = None
    executor_agent: str | None = None
    reviewer_agent: str | None = None
    tester_agent: str | None = None
    acceptance_criteria: dict | None = None
    collaboration_plan: dict | None = None
    execution_spec: dict | None = None
    execution_handoff: dict | None = None
    apply_followup: dict | None = None
    live_apply_split: dict | None = None
    scope_warnings: list[ScopeWarningRecord] = Field(default_factory=list)
    role_assignments: list[TaskRoleAssignmentRecord] = Field(default_factory=list)


class MaterializationGuardSnapshot(BaseModel):
    plan_id: int
    is_revision: bool
    based_on_plan_id: int | None = None
    approval_milestones: list[str] = Field(default_factory=list)
    new_approval_milestones: list[str] = Field(default_factory=list)
    lane_changes: list[dict] = Field(default_factory=list)
    role_changes: list[dict] = Field(default_factory=list)
    requires_confirmation: bool = False
    confirmation_recorded: bool = False
    confirmation_state: str | None = None
    confirmed_by: str | None = None
    confirmed_at: str | None = None
    confirmation_note: str | None = None
    reasons: list[str] = Field(default_factory=list)
    revision_summary: dict | None = None
    active_scope_decisions_note: str | None = None
    scope_decision_context: dict | None = None
    scope_decision_effects: dict | None = None
    scope_warnings: list[ScopeWarningRecord] = Field(default_factory=list)
    planner_semantics: dict | None = None


class MaterializePlanResponse(BaseModel):
    project_id: int
    plan_id: int
    materialization_guard: MaterializationGuardSnapshot
    created_milestones: list[MilestoneRecord]
    created_tasks: list[MaterializedTaskRecord]


class ProjectTaskRecord(BaseModel):
    task_id: int
    case_id: str
    title: str
    description: str
    status: str
    priority: int
    owner_role: str
    orchestrator_agent: str | None = None
    executor_agent: str | None = None
    reviewer_agent: str | None = None
    tester_agent: str | None = None
    milestone_id: int | None = None
    milestone_title: str | None = None
    plan_version_id: int | None = None
    board_lane: str | None = None
    acceptance_criteria: dict | None = None
    collaboration_plan: dict | None = None
    execution_spec: dict | None = None
    execution_handoff: dict | None = None
    apply_followup: dict | None = None
    live_apply_split: dict | None = None
    scope_warnings: list[ScopeWarningRecord] = Field(default_factory=list)
    open_dependency_count: int = 0
    updated_at: datetime
    created_at: datetime


class ProjectBoardLane(BaseModel):
    lane: str
    tasks: list[ProjectTaskRecord]


class ProjectBoardSnapshot(BaseModel):
    project_id: int
    latest_plan_guard: MaterializationGuardSnapshot | None = None
    latest_plan_guard_note: str | None = None
    pending_operator_actions: list[dict] = Field(default_factory=list)
    recommended_operator_action: dict | None = None
    automation_mode: str | None = None
    eligible_for_autopilot: bool = False
    human_gate_required: bool = False
    autopilot_blockers: list[dict] = Field(default_factory=list)
    control_summary: ControlSummaryRecord | None = None
    lanes: list[ProjectBoardLane]


class ProjectActionResultRecord(ProjectStatusSnapshot):
    action_result: dict
    before_control_summary: ControlSummaryRecord | None = None
    after_control_summary: ControlSummaryRecord | None = None
    control_transition: ControlTransitionRecord | None = None


class ProjectActionResponse(BaseModel):
    project_id: int
    action: str
    executed_action: str
    audit_event_type: str | None = None
    result: ProjectActionResultRecord


class ApprovalRequestRecord(BaseModel):
    id: int
    project_id: int
    task_id: int | None = None
    milestone_id: int | None = None
    kind: str
    title: str
    detail: str | None = None
    status: str
    requested_by: str | None = None
    decided_by: str | None = None
    decision_note: str | None = None
    created_at: datetime
    updated_at: datetime
    decided_at: datetime | None = None


class RecentFailure(BaseModel):
    task_id: int
    case_id: str
    status: str
    attempts: int
    max_attempts: int
    next_retry_at: datetime | None = None
    last_error: str
    updated_at: datetime


class RecentRepair(BaseModel):
    task_id: int
    repaired_at: datetime
    status: str
    summary: str


class RetryQueueTask(BaseModel):
    task_id: int
    case_id: str
    status: str
    attempts: int
    max_attempts: int
    next_retry_at: datetime
    last_error: str
    updated_at: datetime


class RetryQueueSnapshot(BaseModel):
    tasks: list[RetryQueueTask]


class DeadLetterTask(BaseModel):
    task_id: int
    case_id: str
    status: str
    attempts: int
    max_attempts: int
    last_error: str
    updated_at: datetime


class DeadLetterSnapshot(BaseModel):
    count: int
    tasks: list[DeadLetterTask]


class OperatorSummary(BaseModel):
    completed_task_count: int
    failure_count: int
    repair_count: int
    retryable_task_count: int
    dead_letter_count: int
    dispatching_task_count: int
    oldest_dispatching_updated_at: datetime | None = None
    dispatch_lease_seconds: int


class ObservabilitySnapshot(BaseModel):
    failures: list[RecentFailure]
    repairs: list[RecentRepair]


class TaskOverview(BaseModel):
    task_id: int
    case_id: str
    status: str
    attempts: int
    max_attempts: int
    next_retry_at: datetime | None = None
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    last_error: str
    created_at: datetime
    updated_at: datetime
    event_count: int
    artifact_count: int
    latest_event_type: str | None = None
    latest_event_at: datetime | None = None


class TaskEventSummary(BaseModel):
    id: int
    event_type: str
    detail: str
    created_at: datetime


class TaskArtifactSummary(BaseModel):
    id: int
    kind: str
    path: str | None = None
    content_preview: str | None = None
    metadata_preview: str | None = None
    created_at: datetime


class TaskInvestigationSnapshot(BaseModel):
    overview: TaskOverview
    events: list[TaskEventSummary]
    artifacts: list[TaskArtifactSummary]


@app.on_event("startup")
def startup():
    setup_logging()
    threading.Thread(target=dispatcher_loop, daemon=True).start()
    threading.Thread(target=thread_ingest_loop, daemon=True).start()
    threading.Thread(target=reconcile_loop, daemon=True).start()


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/ops/summary", response_model=OperatorSummary)
def operator_summary():
    summary = fetch_operator_summary()
    summary["dispatch_lease_seconds"] = DISPATCH_LEASE_SECONDS
    return summary


@app.get("/ops/observability", response_model=ObservabilitySnapshot)
def observability_snapshot(limit: int = Query(default=20, ge=1, le=100)):
    return {
        "failures": fetch_recent_failures(limit),
        "repairs": fetch_recent_repairs(limit),
    }


@app.get("/ops/retry-queue", response_model=RetryQueueSnapshot)
def retry_queue_snapshot(limit: int = Query(default=20, ge=1, le=100)):
    return {"tasks": fetch_retry_queue(limit)}


@app.get("/ops/dead-letter", response_model=DeadLetterSnapshot)
def dead_letter_snapshot(limit: int = Query(default=20, ge=1, le=100)):
    return fetch_dead_letter(limit)


@app.get("/ops/tasks/{task_id}", response_model=TaskInvestigationSnapshot)
def task_investigation_snapshot(
    task_id: int,
    event_limit: int = Query(default=10, ge=1, le=50),
    artifact_limit: int = Query(default=10, ge=1, le=50),
):
    snapshot = fetch_task_investigation(
        task_id=task_id,
        event_limit=event_limit,
        artifact_limit=artifact_limit,
    )
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"task not found: {task_id}")
    return snapshot


@app.post("/cases")
def create_case_api(req: CreateCaseRequest):
    return create_case(req.goal, req.repo_subdir)


@app.post("/projects", response_model=ProjectRecord)
def create_project_api(req: CreateProjectRequest):
    return create_project(req.project_key, req.title, req.raw_goal)


@app.get("/projects", response_model=list[ProjectRecord])
def list_projects_api(limit: int = Query(default=50, ge=1, le=200)):
    return list_projects(limit)


@app.get("/projects/{project_id}", response_model=ProjectSnapshot)
def get_project_api(project_id: int):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    state = _project_action_state(project_id, snapshot)
    snapshot.update(state)
    return snapshot


@app.get("/projects/{project_id}/status", response_model=ProjectStatusSnapshot)
def get_project_status_api(project_id: int):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return {
        "project_id": project_id,
        **_project_action_state(project_id, snapshot),
    }


@app.post("/projects/{project_id}/act", response_model=ProjectActionResponse)
def project_action_api(project_id: int, req: ProjectActionRequest):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    before_state = _project_action_state(project_id, snapshot)

    try:
        executed_req, action_result, audit_event_type = _execute_project_action(project_id, req, snapshot)
    except HTTPException as exc:
        add_project_event(
            project_id,
            "project_action_failed",
            _project_action_trace_payload(
                requested_req=req,
                executed_req=req,
                action_result=None,
                before_state=before_state,
                result_snapshot=None,
                error_detail=exc.detail,
            ),
        )
        raise

    result = _project_action_result(project_id, action_result, before_state, req, executed_req)
    add_project_event(
        project_id,
        audit_event_type,
        _project_action_trace_payload(
            requested_req=req,
            executed_req=executed_req,
            action_result=action_result,
            before_state=before_state,
            result_snapshot=result,
        ),
    )
    return {
        "project_id": project_id,
        "action": req.action,
        "executed_action": executed_req.action,
        "audit_event_type": audit_event_type,
        "result": result,
    }


@app.get("/projects/{project_id}/events", response_model=list[ProjectEventRecord])
def list_project_events_api(project_id: int, limit: int = Query(default=50, ge=1, le=200)):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return list_project_events(project_id, limit)


@app.get("/projects/{project_id}/specs", response_model=list[ProjectSpecRecord])
def list_project_specs_api(project_id: int):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return list_project_specs(project_id)


@app.post("/projects/{project_id}/specs", response_model=ProjectSpecRecord)
def create_project_spec_api(project_id: int, req: CreateProjectSpecRequest):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return create_project_spec(
        project_id=project_id,
        status=req.status,
        summary=req.summary,
        spec_json=req.spec_json,
    )


@app.post("/projects/{project_id}/clarify-draft", response_model=ProjectSpecRecord)
def create_clarify_draft_api(project_id: int, req: CreateClarifyDraftRequest):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    project = snapshot["project"]
    spec_json, default_summary = build_clarify_draft(project)
    return create_project_spec(
        project_id=project_id,
        status="draft",
        summary=req.summary or default_summary,
        spec_json=spec_json,
    )


@app.post("/projects/{project_id}/clarify-revision", response_model=ProjectSpecRecord)
def revise_clarify_draft_api(project_id: int, req: ReviseClarifyDraftRequest):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    project = snapshot["project"]
    latest_spec = snapshot.get("latest_spec")
    if not latest_spec and req.base_spec_id is None:
        raise HTTPException(status_code=400, detail=f"project has no spec to revise: {project_id}")

    base_spec = _require_project_spec(project_id, req.base_spec_id) if req.base_spec_id else latest_spec
    base_spec_json = (base_spec or {}).get("spec_json") or {}
    spec_json, default_summary = build_clarify_revision(project, base_spec_json, req.overrides)
    revision_summary = summarize_clarify_revision(base_spec_json, spec_json, req.overrides)
    spec_json["revision_meta"] = {
        "mode": "revision",
        "based_on_spec_id": (base_spec or {}).get("id"),
        "revision_summary": revision_summary,
    }
    spec_record = create_project_spec(
        project_id=project_id,
        status="draft",
        summary=req.summary or default_summary,
        spec_json=spec_json,
    )
    add_project_event(
        project_id,
        "project_spec_revised",
        {
            "spec_id": spec_record["id"],
            "based_on_spec_id": (base_spec or {}).get("id"),
            "version": spec_record["version"],
            "revision_summary": revision_summary,
        },
    )
    return spec_record


@app.get("/projects/{project_id}/clarification-state", response_model=ClarificationStateSnapshot)
def get_clarification_state_api(project_id: int, spec_id: int | None = Query(default=None)):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    spec = _require_project_spec(project_id, spec_id) if spec_id else snapshot.get("latest_spec")
    return _build_clarification_state(project_id, spec)


@app.post("/projects/{project_id}/clarification-items", response_model=ClarificationItemRecord)
def create_clarification_item_api(project_id: int, req: CreateClarificationItemRequest):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return create_clarification_item_service(project_id, req.model_dump())


@app.get("/projects/{project_id}/clarification-items", response_model=list[ClarificationItemRecord])
def list_clarification_items_api(
    project_id: int,
    status: str | None = Query(default=None),
    required_by_phase: str | None = Query(default=None),
    limit: int = Query(default=100),
):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return list_clarification_items_service(
        project_id,
        status=status,
        required_by_phase=required_by_phase,
        limit=limit,
    )


@app.get("/projects/{project_id}/clarification-items/{item_id}", response_model=ClarificationItemRecord)
def get_clarification_item_api(project_id: int, item_id: int):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return get_clarification_item_service(project_id, item_id)


@app.get("/projects/{project_id}/clarification-items/{item_id}/events", response_model=list[ClarificationItemEventRecord])
def list_clarification_item_events_api(
    project_id: int,
    item_id: int,
    limit: int = Query(default=50, ge=1, le=200),
):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return list_clarification_item_events_service(project_id, item_id, limit)


@app.post("/projects/{project_id}/clarification-items/{item_id}/links", response_model=ClarificationLinkRecord)
def create_clarification_link_api(project_id: int, item_id: int, req: CreateClarificationLinkRequest):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return create_clarification_link_service(project_id, item_id, req.model_dump())


@app.get("/projects/{project_id}/clarification-items/{item_id}/links", response_model=list[ClarificationLinkRecord])
def list_clarification_links_api(
    project_id: int,
    item_id: int,
    limit: int = Query(default=100, ge=1, le=200),
):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return list_clarification_links_service(project_id, item_id, limit)


@app.delete("/projects/{project_id}/clarification-items/{item_id}/links/{link_id}", response_model=ClarificationLinkRecord)
def delete_clarification_link_api(project_id: int, item_id: int, link_id: int):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return delete_clarification_link_service(project_id, item_id, link_id)


@app.patch("/projects/{project_id}/clarification-items/{item_id}", response_model=ClarificationItemRecord)
def patch_clarification_item_api(project_id: int, item_id: int, req: PatchClarificationItemRequest):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return patch_clarification_item_service(project_id, item_id, req.model_dump(exclude_unset=True))


@app.post("/projects/{project_id}/clarification-items/{item_id}/answer", response_model=AnswerClarificationItemRecord)
def answer_clarification_item_api(project_id: int, item_id: int, req: AnswerClarificationItemRequest):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return answer_clarification_item_service(project_id, item_id, req.model_dump(exclude_unset=True))


@app.post("/projects/{project_id}/scope-decisions", response_model=ScopeDecisionRecord)
def create_scope_decision_api(project_id: int, req: CreateScopeDecisionRequest):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return create_scope_decision_service(project_id, req.model_dump())


@app.get("/projects/{project_id}/scope-decisions", response_model=list[ScopeDecisionRecord])
def list_scope_decisions_api(
    project_id: int,
    limit: int = Query(default=100, ge=1, le=200),
):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return list_scope_decisions_service(project_id, limit)


@app.get("/projects/{project_id}/scope-decisions/{decision_id}", response_model=ScopeDecisionRecord)
def get_scope_decision_api(project_id: int, decision_id: int):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return get_scope_decision_service(project_id, decision_id)


@app.get("/projects/{project_id}/scope-decisions/{decision_id}/events", response_model=list[ScopeDecisionEventRecord])
def list_scope_decision_events_api(
    project_id: int,
    decision_id: int,
    limit: int = Query(default=50, ge=1, le=200),
):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return list_scope_decision_events_service(project_id, decision_id, limit)


@app.patch("/projects/{project_id}/scope-decisions/{decision_id}", response_model=ScopeDecisionRecord)
def patch_scope_decision_api(project_id: int, decision_id: int, req: PatchScopeDecisionRequest):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return patch_scope_decision_service(project_id, decision_id, req.model_dump(exclude_unset=True))


@app.post("/projects/{project_id}/clarification-generate", response_model=ProjectSpecRecord)
def generate_clarification_questions_api(project_id: int, req: GenerateClarificationQuestionsRequest):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    project = snapshot["project"]
    base_spec = _require_project_spec(project_id, req.base_spec_id) if req.base_spec_id else snapshot.get("latest_spec")
    if not base_spec:
        raise HTTPException(status_code=400, detail=f"project has no clarify draft yet: {project_id}")

    base_spec_json = dict((base_spec or {}).get("spec_json") or {})
    loop = dict(base_spec_json.get("clarification_loop") or {})
    existing_questions = loop.get("questions") or []
    generated_questions = generate_clarification_questions(project, base_spec_json)
    if existing_questions and not req.replace_existing_open:
        answered_map = {q.get("question_id"): q for q in existing_questions if q.get("status") == "answered" and q.get("question_id")}
        merged_questions = []
        seen = set()
        for question in existing_questions + generated_questions:
            question_id = question.get("question_id")
            if not question_id or question_id in seen:
                continue
            if question_id in answered_map:
                merged_questions.append(answered_map[question_id])
            else:
                merged_questions.append(question)
            seen.add(question_id)
        questions = merged_questions
    else:
        questions = generated_questions

    loop["status"] = "questions_open"
    loop["scope_frozen"] = False
    loop["questions"] = questions
    spec_record = _clone_spec_with_clarification_loop(
        project,
        base_spec,
        loop,
        req.summary or "Generated clarification questions from the current draft spec.",
    )
    add_project_event(
        project_id,
        "project_clarification_questions_generated",
        {"spec_id": spec_record["id"], "question_count": len(questions), "version": spec_record["version"]},
    )
    return spec_record


@app.post("/projects/{project_id}/clarification-answer", response_model=ProjectSpecRecord)
def answer_clarification_question_api(project_id: int, req: AnswerClarificationQuestionRequest):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    project = snapshot["project"]
    spec = _require_project_spec(project_id, req.spec_id) if req.spec_id else snapshot.get("latest_spec")
    if not spec:
        raise HTTPException(status_code=400, detail=f"project has no clarify draft yet: {project_id}")

    spec_json = dict((spec or {}).get("spec_json") or {})
    loop = dict(spec_json.get("clarification_loop") or {})
    questions = list(loop.get("questions") or [])
    matched = False
    for question in questions:
        if question.get("question_id") == req.question_id:
            question["status"] = "answered"
            question["answer"] = req.answer
            question["answered_by"] = req.answered_by
            question["answered_at"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            matched = True
            break
    if not matched:
        raise HTTPException(status_code=404, detail=f"clarification question not found: {req.question_id}")

    loop["questions"] = questions
    pending_required = [q for q in questions if q.get("required", True) and q.get("status") != "answered"]
    loop["status"] = "scope_ready" if not pending_required else "questions_open"
    loop["scope_frozen"] = False
    spec_record = _clone_spec_with_clarification_loop(
        project,
        spec,
        loop,
        req.summary or f"Recorded clarification answer for {req.question_id}.",
    )
    add_project_event(
        project_id,
        "project_clarification_answer_recorded",
        {"spec_id": spec_record["id"], "question_id": req.question_id, "answered_by": req.answered_by, "version": spec_record["version"]},
    )
    return spec_record


@app.post("/projects/{project_id}/clarification-freeze", response_model=ProjectSpecRecord)
def freeze_clarification_api(project_id: int, req: FreezeClarificationRequest):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    project = snapshot["project"]
    spec = _require_project_spec(project_id, req.spec_id) if req.spec_id else snapshot.get("latest_spec")
    if not spec:
        raise HTTPException(status_code=400, detail=f"project has no clarify draft yet: {project_id}")

    spec_json = dict((spec or {}).get("spec_json") or {})
    loop = dict(spec_json.get("clarification_loop") or {})
    questions = list(loop.get("questions") or [])
    loop_summary = summarize_clarification_loop(spec_json)
    if not loop_summary.get("scope_ready_to_freeze", False):
        raise HTTPException(
            status_code=409,
            detail={
                "message": "clarification is not ready to freeze",
                "clarification_state": loop_summary,
            },
        )

    loop["questions"] = questions
    loop["status"] = "scope_frozen"
    loop["scope_frozen"] = True
    loop["frozen_by"] = req.frozen_by
    loop["frozen_at"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    if req.freeze_note is not None:
        loop["freeze_note"] = req.freeze_note
    spec_record = _clone_spec_with_clarification_loop(
        project,
        spec,
        loop,
        req.summary or "Clarification scope frozen and ready for planning.",
    )
    add_project_event(
        project_id,
        "project_clarification_scope_frozen",
        {"spec_id": spec_record["id"], "frozen_by": req.frozen_by, "version": spec_record["version"]},
    )
    return spec_record


@app.get("/projects/{project_id}/plans", response_model=list[ProjectPlanRecord])
def list_project_plans_api(project_id: int):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return list_project_plans(project_id)


@app.get("/projects/{project_id}/plans/{plan_id}/milestones", response_model=list[MilestoneRecord])
def list_plan_milestones_api(project_id: int, plan_id: int):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    _require_project_plan(project_id, plan_id)
    return list_plan_milestones(project_id, plan_id)


@app.get("/projects/{project_id}/plans/{plan_id}/tasks", response_model=list[ProjectTaskRecord])
def list_plan_tasks_api(project_id: int, plan_id: int):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    _require_project_plan(project_id, plan_id)
    return [_project_task_view(task) for task in list_plan_tasks(project_id, plan_id)]


@app.get("/projects/{project_id}/tasks", response_model=list[ProjectTaskRecord])
def list_project_tasks_api(project_id: int):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return [_project_task_view(task) for task in list_project_tasks(project_id)]


@app.get("/projects/{project_id}/roles", response_model=list[RoleProfileRecord])
def list_project_role_profiles_api(project_id: int):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return list_project_role_profiles(project_id)


@app.post("/projects/{project_id}/roles", response_model=RoleProfileRecord)
def upsert_project_role_profile_api(project_id: int, req: CreateProjectRoleProfileRequest):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return upsert_project_role_profile(
        project_id=project_id,
        role_key=req.role_key,
        display_name=req.display_name,
        default_agent=req.default_agent,
        responsibility=req.responsibility,
        config=req.config,
    )


@app.get("/projects/{project_id}/tasks/{task_id}/roles", response_model=list[TaskRoleAssignmentRecord])
def list_task_role_assignments_api(project_id: int, task_id: int):
    _require_project_task(project_id, task_id)
    return list_task_role_assignments(task_id)


@app.get("/projects/{project_id}/board", response_model=ProjectBoardSnapshot)
def get_project_board_api(project_id: int):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    active_scope_decisions = _build_active_scope_decision_summary(project_id)
    latest_plan = snapshot.get("latest_plan")
    latest_plan_guard = (
        _compute_materialization_guard(project_id, latest_plan, active_scope_decisions=active_scope_decisions)
        if latest_plan
        else None
    )
    latest_plan_materialized = bool(latest_plan and list_plan_tasks(project_id, latest_plan["id"]))
    latest_plan_guard_note = _materialization_guard_note(latest_plan_guard, latest_plan_materialized)
    tasks = list_project_tasks(project_id)
    approvals = list_approval_requests(project_id)
    pending_operator_actions = _build_pending_operator_actions(project_id, snapshot, latest_plan_guard, latest_plan_materialized, approvals)
    recommended_operator_action = pending_operator_actions[0] if pending_operator_actions else None
    automation_state = _project_automation_state(recommended_operator_action)
    pending_approval_kind_by_task = {
        a["task_id"]: a["kind"]
        for a in approvals
        if a["status"] == "pending" and a.get("task_id") is not None
    }

    def lane_for_task(task: dict) -> str:
        status = task["status"]
        if status in {"dispatching", "running"}:
            return "in_progress"
        if status == "failed_retryable":
            return "retry_queue"
        if status == "failed_permanent":
            return "dead_letter"
        if status == "done":
            return "done"
        if task.get("board_lane"):
            return task["board_lane"]
        pending_kind = pending_approval_kind_by_task.get(task["task_id"])
        if pending_kind == "apply":
            return "apply_pending"
        if pending_kind is not None:
            return "review"
        if status in {"ready", "backlog"} and task.get("open_dependency_count", 0) > 0:
            return "blocked"
        if status in {"ready", "backlog"}:
            return "ready"
        return status

    lanes_by_name: dict[str, list[dict]] = {}
    for task in tasks:
        lanes_by_name.setdefault(lane_for_task(task), []).append(task)

    lane_order = {"ready": 1, "blocked": 2, "in_review": 3, "in_progress": 4, "review": 5, "approval_pending": 6, "apply_pending": 7, "retry_queue": 8, "dead_letter": 9, "done": 10}
    lanes = [
        {"lane": lane, "tasks": items}
        for lane, items in sorted(lanes_by_name.items(), key=lambda item: lane_order.get(item[0], 999))
    ]
    return {
        "project_id": project_id,
        "latest_plan_guard": latest_plan_guard,
        "latest_plan_guard_note": latest_plan_guard_note,
        "pending_operator_actions": pending_operator_actions,
        "recommended_operator_action": recommended_operator_action,
        **automation_state,
        "control_summary": _build_control_summary(
            control_status=snapshot["project"]["control_status"],
            latest_plan_guard=latest_plan_guard,
            latest_plan_guard_note=latest_plan_guard_note,
            active_scope_decisions=active_scope_decisions,
            pending_operator_actions=pending_operator_actions,
            recommended_operator_action=recommended_operator_action,
            automation_mode=automation_state.get("automation_mode"),
            eligible_for_autopilot=bool(automation_state.get("eligible_for_autopilot", False)),
            human_gate_required=bool(automation_state.get("human_gate_required", False)),
            autopilot_blockers=list(automation_state.get("autopilot_blockers") or []),
        ),
        "lanes": lanes,
    }


@app.get("/projects/{project_id}/approval-requests", response_model=list[ApprovalRequestRecord])
def list_approval_requests_api(project_id: int):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return list_approval_requests(project_id)


@app.post("/projects/{project_id}/approval-requests", response_model=ApprovalRequestRecord)
def create_approval_request_api(project_id: int, req: CreateApprovalRequest):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    row = create_approval_request(
        project_id=project_id,
        kind=req.kind,
        title=req.title,
        detail=req.detail,
        task_id=req.task_id,
        milestone_id=req.milestone_id,
        requested_by=req.requested_by,
    )
    add_project_event(
        project_id,
        "approval_requested",
        {
            "approval_request_id": row["id"],
            "task_id": row.get("task_id"),
            "milestone_id": row.get("milestone_id"),
            "kind": row["kind"],
            "title": row["title"],
        },
    )
    return row


@app.post("/approval-requests/{request_id}/decision", response_model=ApprovalRequestRecord)
def decide_approval_request_api(request_id: int, req: DecideApprovalRequest):
    row = decide_approval_request(
        request_id=request_id,
        status=req.status,
        decided_by=req.decided_by,
        decision_note=req.decision_note,
    )
    if not row:
        raise HTTPException(status_code=404, detail=f"approval request not found: {request_id}")

    task_id = row.get("task_id")
    if task_id is not None:
        if req.status == "rejected":
            set_task_board_lane(task_id, "blocked")
        elif req.status == "approved":
            set_task_board_lane(task_id, None)

    add_project_event(
        row["project_id"],
        "approval_decided",
        {
            "approval_request_id": row["id"],
            "task_id": row.get("task_id"),
            "milestone_id": row.get("milestone_id"),
            "kind": row["kind"],
            "status": row["status"],
            "decided_by": row.get("decided_by"),
        },
    )

    return row


@app.post("/projects/{project_id}/plans", response_model=ProjectPlanRecord)
def create_project_plan_api(project_id: int, req: CreateProjectPlanRequest):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    latest_spec_json = (snapshot.get("latest_spec") or {}).get("spec_json") or {}
    plan_json = dict(req.plan_json)
    role_map, role_profiles = _build_plan_role_context(plan_json, latest_spec_json.get("suggested_roles"))
    if role_map:
        plan_json["roles"] = role_map
    if role_profiles:
        plan_json["role_profiles"] = role_profiles
        _persist_project_role_profiles(project_id, role_profiles)
    plan_record = create_project_plan(
        project_id=project_id,
        spec_id=req.spec_id,
        status=req.status,
        summary=req.summary,
        plan_json=plan_json,
    )
    ensure_plan_milestones(project_id, plan_record["id"], plan_json.get("milestones"))
    return plan_record


@app.post("/projects/{project_id}/plan-draft", response_model=ProjectPlanRecord)
def create_plan_draft_api(project_id: int, req: CreatePlanDraftRequest):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    latest_spec = snapshot.get("latest_spec")
    spec_id = req.spec_id or (latest_spec or {}).get("id")
    project = snapshot["project"]
    latest_spec_json = (latest_spec or {}).get("spec_json") or {}
    clarification_state = summarize_clarification_loop(latest_spec_json)
    if clarification_state.get("question_count", 0) > 0 and not clarification_state.get("scope_frozen", False):
        raise HTTPException(
            status_code=409,
            detail={
                "message": "clarification scope must be frozen before plan drafting",
                "clarification_state": clarification_state,
            },
        )
    active_scope_decisions = _build_active_scope_decision_summary(project_id)
    plan_json, default_summary = build_plan_draft(
        project,
        latest_spec_json,
        active_scope_decisions=active_scope_decisions,
    )
    role_map = _normalize_role_map(plan_json.get("roles"))
    role_profiles = _normalize_role_profiles(None, role_map)
    plan_json["roles"] = role_map
    plan_json["role_profiles"] = role_profiles
    _persist_project_role_profiles(project_id, role_profiles)
    plan_record = create_project_plan(
        project_id=project_id,
        spec_id=spec_id,
        status="draft",
        summary=req.summary or default_summary,
        plan_json=plan_json,
    )
    ensure_plan_milestones(project_id, plan_record["id"], plan_json.get("milestones"))
    return plan_record

@app.post("/projects/{project_id}/plan-revision", response_model=ProjectPlanRecord)
def revise_plan_draft_api(project_id: int, req: RevisePlanDraftRequest):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")

    project = snapshot["project"]
    latest_spec = snapshot.get("latest_spec")
    spec = _require_project_spec(project_id, req.spec_id) if req.spec_id else latest_spec
    latest_plan = snapshot.get("latest_plan")
    if not latest_plan and req.base_plan_id is None:
        raise HTTPException(status_code=400, detail=f"project has no plan to revise: {project_id}")

    base_plan = _require_project_plan(project_id, req.base_plan_id) if req.base_plan_id else latest_plan
    base_plan_json = (base_plan or {}).get("plan_json") or {}
    spec_id = (spec or {}).get("id")
    latest_spec_json = (spec or {}).get("spec_json") or {}
    active_scope_decisions = _build_active_scope_decision_summary(project_id)
    plan_json, default_summary = build_plan_revision(
        project,
        latest_spec_json,
        base_plan_json,
        req.overrides,
        active_scope_decisions=active_scope_decisions,
    )
    revision_summary = summarize_plan_revision(base_plan_json, plan_json, req.overrides)
    materialization_guard = build_materialization_guard(
        plan_json=plan_json,
        base_plan_json=base_plan_json,
        based_on_plan_id=(base_plan or {}).get("id"),
    )
    role_map = _normalize_role_map(plan_json.get("roles"))
    role_profiles = _normalize_role_profiles(plan_json.get("role_profiles"), role_map)
    plan_json["roles"] = role_map
    plan_json["role_profiles"] = role_profiles
    plan_json["revision_meta"] = {
        "mode": "revision",
        "based_on_plan_id": (base_plan or {}).get("id"),
        "revision_summary": revision_summary,
        "materialization_guard": {
            "requires_confirmation": materialization_guard.get("requires_confirmation", False),
            "reasons": materialization_guard.get("reasons") or [],
            "new_approval_milestones": materialization_guard.get("new_approval_milestones") or [],
            "lane_changes": materialization_guard.get("lane_changes") or [],
            "role_changes": materialization_guard.get("role_changes") or [],
        },
    }
    _persist_project_role_profiles(project_id, role_profiles)
    plan_record = create_project_plan(
        project_id=project_id,
        spec_id=spec_id,
        status="draft",
        summary=req.summary or default_summary,
        plan_json=plan_json,
    )
    ensure_plan_milestones(project_id, plan_record["id"], plan_json.get("milestones"))
    add_project_event(
        project_id,
        "project_plan_revised",
        {
            "plan_id": plan_record["id"],
            "based_on_plan_id": (base_plan or {}).get("id"),
            "version": plan_record["version"],
            "revision_summary": revision_summary,
        },
    )
    return plan_record


@app.get("/projects/{project_id}/materialize-guard", response_model=MaterializationGuardSnapshot)
def get_materialize_guard_api(project_id: int, plan_id: int | None = Query(default=None)):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    plan = _resolve_project_plan(snapshot, project_id, plan_id)
    guard = _compute_materialization_guard(project_id, plan)
    add_project_event(project_id, "plan_materialization_guard_evaluated", {"plan_id": plan["id"], "guard": guard})
    return guard


@app.post("/projects/{project_id}/confirm-plan-revision-impact", response_model=ProjectPlanRecord)
def confirm_plan_revision_impact_api(project_id: int, req: ConfirmPlanRevisionImpactRequest):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    plan = _resolve_project_plan(snapshot, project_id, req.plan_id)
    guard = _compute_materialization_guard(project_id, plan)
    if not guard.get("is_revision"):
        raise HTTPException(status_code=400, detail=f"plan is not a revision and does not need revision confirmation: {plan['id']}")
    if guard.get("confirmation_recorded"):
        return plan
    if not guard.get("requires_confirmation"):
        raise HTTPException(status_code=400, detail=f"plan does not require revision confirmation: {plan['id']}")
    return _record_plan_revision_confirmation(project_id, plan, req.confirmed_by, req.note, "explicit_action")


@app.post("/projects/{project_id}/materialize-plan", response_model=MaterializePlanResponse)
def materialize_plan_api(project_id: int, req: MaterializePlanRequest):
    snapshot = get_project(project_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    project = snapshot["project"]
    plan = _resolve_project_plan(snapshot, project_id, req.plan_id)
    active_scope_decisions = _build_active_scope_decision_summary(project_id)
    materialization_guard = _compute_materialization_guard(project_id, plan, active_scope_decisions=active_scope_decisions)
    add_project_event(project_id, "plan_materialization_guard_evaluated", {"plan_id": plan["id"], "guard": materialization_guard})
    if materialization_guard.get("requires_confirmation") and not req.confirm_revision_impact:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "latest revised plan requires confirmation before materialization",
                "project_id": project_id,
                "plan_id": plan["id"],
                "materialization_guard": materialization_guard,
            },
        )
    if materialization_guard.get("requires_confirmation") and req.confirm_revision_impact:
        plan = _record_plan_revision_confirmation(project_id, plan, "materialize-request", "Inline confirmation provided during materialization.", "materialize_inline")
        materialization_guard = _compute_materialization_guard(project_id, plan, active_scope_decisions=active_scope_decisions)

    add_project_event(project_id, "plan_materialization_started", {"plan_id": plan["id"], "guard": materialization_guard})

    existing_tasks = list_plan_tasks(project_id, plan["id"])
    if existing_tasks and not req.allow_existing:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "plan already materialized",
                "project_id": project_id,
                "plan_id": plan["id"],
                "existing_task_count": len(existing_tasks),
            },
        )
    if existing_tasks and req.allow_existing:
        existing_milestones = list_plan_milestones(project_id, plan["id"])
        add_project_event(project_id, "plan_materialization_reused", {"plan_id": plan["id"], "existing_task_count": len(existing_tasks)})
        return {
            "project_id": project_id,
            "plan_id": plan["id"],
            "materialization_guard": materialization_guard,
            "created_milestones": existing_milestones,
            "created_tasks": [
                dict(_project_task_view(task), role_assignments=list_task_role_assignments(task["task_id"]))
                for task in existing_tasks
            ],
        }

    plan_json = plan.get("plan_json") or {}
    materialization_scope_context = _materialization_scope_decision_context(plan_json, active_scope_decisions)
    latest_spec_json = (snapshot.get("latest_spec") or {}).get("spec_json") or {}
    role_map, role_profiles = _build_plan_role_context(plan_json, latest_spec_json.get("suggested_roles"))
    if role_profiles:
        _persist_project_role_profiles(project_id, role_profiles)
    milestone_specs = plan_json.get("milestones") or []
    plan_milestones = ensure_plan_milestones(project_id, plan["id"], milestone_specs)
    if not milestone_specs and plan_milestones:
        milestone_specs = plan_milestones

    created_milestones = []
    created_tasks = []
    previous_task_id: int | None = None
    for idx, milestone_spec in enumerate(milestone_specs, start=1):
        if isinstance(milestone_spec, dict):
            milestone_title = milestone_spec.get("title") or f"Milestone {idx}"
            milestone_status = milestone_spec.get("status") or "planned"
            milestone_description = milestone_spec.get("description")
            milestone_role_map = _normalize_role_map(milestone_spec.get("roles"), role_map)
            milestone_board_lane = milestone_spec.get("board_lane") or ("apply_pending" if "apply" in milestone_title.lower() else "ready")
            milestone_requires_approval = bool(milestone_spec.get("requires_approval", False))
        else:
            milestone_title = str(milestone_spec)
            milestone_status = "planned"
            milestone_description = None
            milestone_role_map = role_map
            milestone_board_lane = "apply_pending" if "apply" in milestone_title.lower() else "ready"
            milestone_requires_approval = False
        apply_followup_step = _is_apply_followup_step(milestone_title, milestone_board_lane, milestone_requires_approval)
        apply_followup_contract = (
            _build_apply_followup_contract(project_key=project["project_key"], milestone_title=milestone_title)
            if apply_followup_step
            else None
        )

        if idx <= len(plan_milestones):
            milestone = plan_milestones[idx - 1]
        else:
            milestone = create_milestone(
                project_id=project_id,
                title=milestone_title,
                description=milestone_description,
                status=milestone_status,
                sort_order=idx,
                plan_version_id=plan["id"],
            )
        created_milestones.append(milestone)

        milestone_scope = {
            "id": milestone.get("id"),
            "title": milestone_title,
            "description": milestone_description,
            "board_lane": milestone_board_lane,
            "requires_approval": milestone_requires_approval,
        }
        execution_scope_decision_effects = _scope_decision_effects_for_phase(
            project_id,
            phase="execute",
            plan=plan,
            milestone=milestone_scope,
            active_scope_decisions=active_scope_decisions,
        )
        apply_scope_decision_effects = (
            _scope_decision_effects_for_phase(
                project_id,
                phase="apply",
                plan=plan,
                milestone=milestone_scope,
                active_scope_decisions=active_scope_decisions,
            )
            if apply_followup_contract is not None
            else None
        )
        apply_scope_confirmation_required = _scope_confirmation_required(apply_scope_decision_effects)
        task_board_lane = milestone_board_lane
        if apply_followup_step and (milestone_requires_approval or apply_scope_confirmation_required):
            task_board_lane = "apply_pending"

        acceptance_criteria = {
            "source": "materialized-plan",
            "plan_id": plan["id"],
            "milestone_id": milestone["id"],
            "milestone_title": milestone_title,
        }
        collaboration_plan = {
            "roles": milestone_role_map,
            "materialized_from_plan": plan["id"],
            "milestone_title": milestone_title,
        }
        task_execution_contract = _build_task_execution_contract(
            spec_json=latest_spec_json,
            project_title=project["title"],
            project_key=project["project_key"],
            milestone_title=milestone_title,
            milestone_description=milestone_description,
            apply_followup_contract=apply_followup_contract,
        )
        if materialization_scope_context:
            scope_decision_summary = materialization_scope_context.get("scope_decision_summary")
            decision_types = list(materialization_scope_context.get("decision_types") or [])
            active_decisions = list(materialization_scope_context.get("active_decisions") or [])
            task_execution_contract["execution_spec"]["scope_decision_context"] = deepcopy(materialization_scope_context)
            if scope_decision_summary:
                task_execution_contract["execution_spec"]["scope_decision_summary"] = scope_decision_summary
                task_execution_contract["execution_spec"]["scope_decision_guidance"] = {
                    "summary": scope_decision_summary,
                    "decision_types": decision_types,
                    "non_blocking": True,
                    "enforcement": "informational_only",
                }
                task_execution_contract["execution_handoff"]["scope_decision_summary"] = scope_decision_summary
                task_execution_contract["execution_handoff"]["scope_decision_notes"] = [
                    "Treat active scope decisions as the current planning boundary for this task.",
                    "This guidance is informational only; it does not replace explicit approval or runtime policy.",
                ]
                if decision_types:
                    task_execution_contract["execution_handoff"]["scope_decision_types"] = decision_types
            if active_decisions:
                task_execution_contract["execution_handoff"]["active_scope_decisions"] = deepcopy(active_decisions[:3])
            collaboration_plan["scope_decision_context"] = deepcopy(materialization_scope_context)
            if scope_decision_summary:
                collaboration_plan["scope_decision_summary"] = scope_decision_summary
        if execution_scope_decision_effects:
            task_execution_contract["execution_spec"]["scope_decision_effects"] = deepcopy(execution_scope_decision_effects)
            task_execution_contract["execution_handoff"]["scope_decision_effects"] = deepcopy(execution_scope_decision_effects)
        acceptance_criteria["execution_spec"] = task_execution_contract["execution_spec"]
        collaboration_plan["execution_handoff"] = task_execution_contract["execution_handoff"]
        if apply_followup_contract is not None:
            if materialization_scope_context and materialization_scope_context.get("scope_decision_summary"):
                apply_followup_contract = dict(apply_followup_contract)
                apply_followup_contract["scope_decision_summary"] = materialization_scope_context.get("scope_decision_summary")
                apply_followup_contract["scope_decision_considerations"] = [
                    "Check whether accepted/applied scope decisions change apply sequencing, exclusions, or verification expectations.",
                    "This is a read-only reminder and does not introduce a new approval gate by itself.",
                ]
                if materialization_scope_context.get("decision_types"):
                    apply_followup_contract["scope_decision_types"] = list(materialization_scope_context.get("decision_types") or [])
            if apply_scope_decision_effects:
                apply_followup_contract = dict(apply_followup_contract)
                apply_followup_contract["scope_decision_effects"] = deepcopy(apply_scope_decision_effects)
            acceptance_criteria["apply_followup"] = apply_followup_contract
            collaboration_plan["apply_followup"] = apply_followup_contract

        task_id = create_task(
            case_id=str(uuid.uuid4()),
            title=f"[{project['project_key']}] {milestone_title}",
            description=milestone_description or f"Project {project['title']} milestone task: {milestone_title}",
            owner_role="coder",
            repo_subdir=req.repo_subdir,
            acceptance_criteria=acceptance_criteria,
            priority=req.priority,
            project_id=project_id,
            milestone_id=milestone["id"],
            plan_version_id=plan["id"],
            orchestrator_agent=milestone_role_map.get("orchestrator", "openclaw"),
            executor_agent=milestone_role_map.get("executor", "codex"),
            reviewer_agent=milestone_role_map.get("reviewer"),
            tester_agent=milestone_role_map.get("tester"),
            collaboration_plan=collaboration_plan,
            board_lane=task_board_lane,
        )
        if previous_task_id is not None:
            create_task_dependency(task_id, previous_task_id)
        if milestone_requires_approval or apply_scope_confirmation_required:
            approval_contract = (
                _replace_task_id_placeholder(apply_followup_contract, task_id)
                if apply_followup_contract is not None
                else None
            )
            approval_detail = (
                _apply_followup_detail(approval_contract)
                if approval_contract is not None
                else "Auto-generated apply gate created during plan materialization."
            )
            create_approval_request(
                project_id=project_id,
                task_id=task_id,
                milestone_id=milestone["id"],
                kind="apply",
                title=f"Approve apply for {project['project_key']} / {milestone_title}",
                detail=approval_detail,
                requested_by="openclaw",
            )
        previous_task_id = task_id

        role_assignments = [
            create_task_role_assignment(
                task_id=task_id,
                role_key=role_key,
                agent_name=agent_name,
                assignment_source="plan_materialization",
                status="planned",
                metadata={"plan_id": plan["id"], "milestone_id": milestone["id"]},
            )
            for role_key, agent_name in milestone_role_map.items()
            if agent_name
        ]
        materialized_task = _project_task_view(
            {
                "task_id": task_id,
                "title": f"[{project['project_key']}] {milestone_title}",
                "description": milestone_description or f"Project {project['title']} milestone task: {milestone_title}",
                "status": "ready",
                "priority": req.priority,
                "milestone_id": milestone["id"],
                "board_lane": task_board_lane,
                "orchestrator_agent": milestone_role_map.get("orchestrator", "openclaw"),
                "executor_agent": milestone_role_map.get("executor", "codex"),
                "reviewer_agent": milestone_role_map.get("reviewer"),
                "tester_agent": milestone_role_map.get("tester"),
                "acceptance_criteria": acceptance_criteria,
                "collaboration_plan": collaboration_plan,
            }
        )
        materialized_task["role_assignments"] = role_assignments
        created_tasks.append(materialized_task)

    add_project_event(
        project_id,
        "plan_materialization_completed",
        {
            "plan_id": plan["id"],
            "created_milestone_count": len(created_milestones),
            "created_task_count": len(created_tasks),
            "guard": materialization_guard,
        },
    )
    return {
        "project_id": project_id,
        "plan_id": plan["id"],
        "materialization_guard": materialization_guard,
        "created_milestones": created_milestones,
        "created_tasks": created_tasks,
    }


@app.post("/projects/{project_id}/milestones", response_model=MilestoneRecord)
def create_milestone_api(project_id: int, req: CreateMilestoneRequest):
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail=f"project not found: {project_id}")
    return create_milestone(
        project_id=project_id,
        title=req.title,
        description=req.description,
        status=req.status,
        sort_order=req.sort_order,
        plan_version_id=req.plan_version_id,
    )
