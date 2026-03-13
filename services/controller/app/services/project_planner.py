from copy import deepcopy


PLANNER_GUIDANCE_DECISION_TYPES = ("exclude", "constraint", "sequencing", "include", "defer", "assumption")
MAX_PLANNER_GUIDANCE_ITEMS_PER_BUCKET = 3


def _normalize_goal_text(raw_goal: str) -> str:
    return (raw_goal or "").strip()


def _infer_scope_hints(raw_goal: str) -> dict:
    goal = (raw_goal or "").lower()
    return {
        "needs_api": any(k in goal for k in ["api", "endpoint", "service", "http"]),
        "needs_ui": any(k in goal for k in ["ui", "frontend", "dashboard", "page"]),
        "needs_docs": any(k in goal for k in ["doc", "docs", "documentation", "guide", "runbook"]),
        "needs_apply": any(k in goal for k in ["deploy", "apply", "restart", "live", "production"]),
        "needs_review": any(k in goal for k in ["review", "audit", "architecture", "design"]),
    }


def _suggest_roles(scope_hints: dict) -> dict:
    roles = {
        "orchestrator": "openclaw",
        "executor": "codex",
    }
    if scope_hints.get("needs_review") or scope_hints.get("needs_apply"):
        roles["reviewer"] = "openclaw"
    if scope_hints.get("needs_apply"):
        roles["tester"] = "openclaw"
    return roles


def _deep_merge(base: dict | None, overlay: dict | None) -> dict:
    result = deepcopy(base or {})
    for key, value in (overlay or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def _listify(value) -> list:
    return value if isinstance(value, list) else []


def _compact_text(value: str | None, max_length: int = 160) -> str | None:
    cleaned = " ".join((value or "").split())
    if not cleaned:
        return None
    if len(cleaned) <= max_length:
        return cleaned
    return cleaned[: max_length - 3].rstrip() + "..."


def _scope_decision_guidance_item(decision: dict) -> dict | None:
    directive = _compact_text(
        decision.get("summary") or decision.get("title") or decision.get("decision_key"),
        max_length=160,
    )
    if not directive:
        return None
    return {
        "decision_key": decision.get("decision_key"),
        "directive": directive,
        "phase": decision.get("applies_to_phase") or "all",
        "status": decision.get("status") or "accepted",
        "source_clarification_item_id": decision.get("source_clarification_item_id"),
    }


def _planner_guidance_semantic_summary(guidance_buckets: dict) -> str | None:
    fragments = []
    for decision_type in PLANNER_GUIDANCE_DECISION_TYPES:
        bucket = guidance_buckets.get(decision_type) or {}
        items = _listify(bucket.get("items"))
        if not items:
            continue

        labels = []
        for item in items[:2]:
            directive = _compact_text(item.get("directive"), max_length=72)
            if not directive:
                continue
            phase = item.get("phase")
            if phase and phase != "all":
                directive = f"{directive} [{phase}]"
            labels.append(directive)

        if labels:
            fragments.append(f"{decision_type}: " + " | ".join(labels))

    return "; ".join(fragments) or None


def _scope_decision_planner_guidance(active_scope_decisions: dict | None) -> dict | None:
    active_scope_decisions = active_scope_decisions or {}
    latest_decisions = _listify(active_scope_decisions.get("latest_decisions"))
    if not latest_decisions:
        return None

    by_type = dict(active_scope_decisions.get("by_type") or {})
    buckets = {}
    non_empty_types = []

    for decision_type in PLANNER_GUIDANCE_DECISION_TYPES:
        items = []
        for decision in latest_decisions:
            if decision.get("decision_type") != decision_type:
                continue
            guidance_item = _scope_decision_guidance_item(decision)
            if guidance_item is None:
                continue
            items.append(guidance_item)
            if len(items) >= MAX_PLANNER_GUIDANCE_ITEMS_PER_BUCKET:
                break

        total_count = int(by_type.get(decision_type, 0) or 0)
        bucket = {
            "count": total_count,
            "items": items,
            "truncated": total_count > len(items),
        }
        buckets[decision_type] = bucket
        if total_count > 0 or items:
            non_empty_types.append(decision_type)

    if not non_empty_types:
        return None

    return {
        "decision_types": non_empty_types,
        "buckets": buckets,
        "semantic_summary": _planner_guidance_semantic_summary(buckets),
    }


def _plan_scope_decision_semantics(scope_decision_context: dict | None) -> dict | None:
    scope_decision_context = scope_decision_context or {}
    guidance = scope_decision_context.get("planner_guidance") or {}
    semantic_summary = guidance.get("semantic_summary")
    if not semantic_summary:
        return None
    return {
        "scope_decision_summary": semantic_summary,
        "active_scope_decision_count": scope_decision_context.get("decision_count", 0),
        "decision_types": guidance.get("decision_types") or [],
    }


def _scope_decision_plan_context(active_scope_decisions: dict | None) -> dict | None:
    active_scope_decisions = active_scope_decisions or {}
    latest_decisions = _listify(active_scope_decisions.get("latest_decisions"))
    if not latest_decisions:
        return None
    context = {
        "decision_count": active_scope_decisions.get("count", len(latest_decisions)),
        "accepted_count": active_scope_decisions.get("accepted_count", 0),
        "applied_count": active_scope_decisions.get("applied_count", 0),
        "by_phase": dict(active_scope_decisions.get("by_phase") or {}),
        "by_type": dict(active_scope_decisions.get("by_type") or {}),
        "active_decisions": [
            {
                "decision_key": decision.get("decision_key"),
                "title": decision.get("title"),
                "summary": decision.get("summary"),
                "decision_type": decision.get("decision_type"),
                "status": decision.get("status"),
                "applies_to_phase": decision.get("applies_to_phase"),
                "source_clarification_item_id": decision.get("source_clarification_item_id"),
            }
            for decision in latest_decisions
        ],
    }
    planner_guidance = _scope_decision_planner_guidance(active_scope_decisions)
    if planner_guidance:
        context["planner_guidance"] = planner_guidance
    return context


def _milestone_view(milestone, idx: int) -> dict:
    if isinstance(milestone, dict):
        return {
            "title": milestone.get("title") or f"Milestone {idx}",
            "status": milestone.get("status") or "planned",
            "description": milestone.get("description"),
            "board_lane": milestone.get("board_lane"),
            "requires_approval": bool(milestone.get("requires_approval", False)),
            "roles": milestone.get("roles") or {},
        }
    return {
        "title": str(milestone),
        "status": "planned",
        "description": None,
        "board_lane": None,
        "requires_approval": False,
        "roles": {},
    }


def _question(
    question_id: str,
    prompt: str,
    rationale: str,
    *,
    category: str,
    required: bool = True,
    risk_level: str = "medium",
) -> dict:
    return {
        "question_id": question_id,
        "category": category,
        "prompt": prompt,
        "rationale": rationale,
        "required": required,
        "risk_level": risk_level,
        "status": "open",
        "answer": None,
        "answered_by": None,
        "answered_at": None,
    }


def generate_clarification_questions(project: dict, spec_json: dict | None = None) -> list[dict]:
    raw_goal = _normalize_goal_text(project.get("raw_goal"))
    spec_json = spec_json or {}
    scope_hints = spec_json.get("scope_hints") or _infer_scope_hints(raw_goal)
    questions: list[dict] = []

    questions.append(
        _question(
            "success_outcome",
            "What concrete outcome should count as success for this project?",
            "Clarify the target outcome before freezing scope.",
            category="goal",
            required=True,
            risk_level="high",
        )
    )
    questions.append(
        _question(
            "non_goals",
            "What should explicitly stay out of scope for this phase?",
            "Out-of-scope boundaries keep planning and acceptance criteria from drifting.",
            category="scope_boundary",
            required=True,
            risk_level="high",
        )
    )

    if scope_hints.get("needs_api"):
        questions.append(
            _question(
                "api_surface",
                "Which API surface or endpoint behavior is in scope for the first implementation pass?",
                "The planner needs a clear API boundary before decomposing implementation tasks.",
                category="scope_boundary",
                required=True,
                risk_level="high",
            )
        )
    if scope_hints.get("needs_ui"):
        questions.append(
            _question(
                "ui_scope",
                "How much UI or dashboard work is actually required in this phase?",
                "UI effort can dominate planning unless its scope is explicitly bounded.",
                category="scope_boundary",
                required=False,
                risk_level="medium",
            )
        )
    if scope_hints.get("needs_docs"):
        questions.append(
            _question(
                "docs_depth",
                "What documentation or runbook outputs are required for acceptance?",
                "Documentation should be planned explicitly rather than treated as an afterthought.",
                category="acceptance",
                required=True,
                risk_level="medium",
            )
        )
    if scope_hints.get("needs_apply"):
        questions.append(
            _question(
                "apply_boundary",
                "Should live apply/deploy be in scope for this iteration, or remain a separately approved follow-up step?",
                "Apply boundaries drive both approval policy and final acceptance criteria.",
                category="apply_boundary",
                required=True,
                risk_level="high",
            )
        )
    if scope_hints.get("needs_review"):
        questions.append(
            _question(
                "review_expectation",
                "What level of review or architecture sign-off is expected before execution is considered complete?",
                "Review expectations affect milestone structure and human gates.",
                category="review_boundary",
                required=True,
                risk_level="medium",
            )
        )

    questions.append(
        _question(
            "key_risks",
            "What are the top risks or unknowns that could change scope, sequencing, or acceptance?",
            "Risk capture helps prevent premature scope freeze and weak plans.",
            category="risk",
            required=True,
            risk_level="high",
        )
    )
    return questions


def build_clarification_freeze_checklist(spec_json: dict | None) -> list[dict]:
    spec_json = spec_json or {}
    loop = spec_json.get("clarification_loop") or {}
    questions = _listify(loop.get("questions"))
    required_questions = [q for q in questions if q.get("required", True)]
    unanswered_required = [q for q in required_questions if q.get("status") != "answered"]
    unanswered_optional = [q for q in questions if not q.get("required", True) and q.get("status") != "answered"]
    risks_answered = any(q.get("question_id") == "key_risks" and q.get("status") == "answered" for q in questions)
    non_goals_answered = any(q.get("question_id") == "non_goals" and q.get("status") == "answered" for q in questions)

    return [
        {
            "item_id": "required_questions_answered",
            "label": "All required clarification questions are answered.",
            "status": "done" if not unanswered_required else "open",
            "blocking": True,
            "remaining_question_ids": [q.get("question_id") for q in unanswered_required if q.get("question_id")],
        },
        {
            "item_id": "risk_question_answered",
            "label": "Key project risks or unknowns are explicitly captured.",
            "status": "done" if risks_answered else "open",
            "blocking": True,
        },
        {
            "item_id": "scope_boundary_answered",
            "label": "Out-of-scope boundaries are explicit enough to freeze scope.",
            "status": "done" if non_goals_answered else "open",
            "blocking": True,
        },
        {
            "item_id": "optional_questions_reviewed",
            "label": "Optional clarification questions were either answered or intentionally deferred.",
            "status": "done" if not unanswered_optional else "open",
            "blocking": False,
            "remaining_question_ids": [q.get("question_id") for q in unanswered_optional if q.get("question_id")],
        },
    ]


def summarize_clarification_loop(spec_json: dict | None) -> dict:
    spec_json = spec_json or {}
    loop = spec_json.get("clarification_loop") or {}
    questions = _listify(loop.get("questions"))
    answered = [q for q in questions if q.get("status") == "answered"]
    open_questions = [q for q in questions if q.get("status") != "answered"]
    required_questions = [q for q in questions if q.get("required", True)]
    open_required = [q for q in required_questions if q.get("status") != "answered"]
    freeze_checklist = build_clarification_freeze_checklist(spec_json)
    blocking_items = [item for item in freeze_checklist if item.get("blocking") and item.get("status") != "done"]
    unresolved_risks = []
    for question in open_questions:
        if question.get("risk_level") in {"high", "medium"}:
            unresolved_risks.append(
                {
                    "question_id": question.get("question_id"),
                    "category": question.get("category"),
                    "risk_level": question.get("risk_level"),
                    "prompt": question.get("prompt"),
                }
            )

    if loop.get("scope_frozen"):
        status = "scope_frozen"
    elif open_required:
        status = "questions_open"
    elif questions:
        status = "scope_ready"
    else:
        status = "not_started"

    return {
        "status": status,
        "question_count": len(questions),
        "answered_count": len(answered),
        "open_question_count": len(open_questions),
        "required_question_count": len(required_questions),
        "open_required_question_count": len(open_required),
        "scope_frozen": bool(loop.get("scope_frozen", False)),
        "scope_ready_to_freeze": len(blocking_items) == 0 and bool(questions),
        "open_question_ids": [q.get("question_id") for q in open_questions if q.get("question_id")],
        "freeze_checklist": freeze_checklist,
        "unresolved_risks": unresolved_risks,
    }


def summarize_clarify_revision(base_spec_json: dict | None, revised_spec_json: dict | None, overrides: dict | None = None) -> dict:
    base_spec_json = base_spec_json or {}
    revised_spec_json = revised_spec_json or {}
    overrides = overrides or {}
    changed_top_level_keys = sorted(
        key
        for key in revised_spec_json.keys()
        if key != "revision_meta" and base_spec_json.get(key) != revised_spec_json.get(key)
    )
    return {
        "changed_top_level_keys": changed_top_level_keys,
        "override_top_level_keys": sorted(overrides.keys()),
        "open_question_count": len(_listify(revised_spec_json.get("open_questions"))),
        "constraint_count": len(_listify(revised_spec_json.get("constraints"))),
        "success_criteria_count": len(_listify(revised_spec_json.get("success_criteria"))),
        "clarification_loop": summarize_clarification_loop(revised_spec_json),
    }


def summarize_plan_revision(base_plan_json: dict | None, revised_plan_json: dict | None, overrides: dict | None = None) -> dict:
    base_plan_json = base_plan_json or {}
    revised_plan_json = revised_plan_json or {}
    overrides = overrides or {}
    changed_top_level_keys = sorted(
        key
        for key in revised_plan_json.keys()
        if key != "revision_meta" and base_plan_json.get(key) != revised_plan_json.get(key)
    )

    base_milestones = _listify(base_plan_json.get("milestones"))
    revised_milestones = _listify(revised_plan_json.get("milestones"))
    milestone_changes = []
    for idx in range(max(len(base_milestones), len(revised_milestones))):
        base_milestone = base_milestones[idx] if idx < len(base_milestones) else None
        revised_milestone = revised_milestones[idx] if idx < len(revised_milestones) else None

        if base_milestone is None and revised_milestone is not None:
            view = _milestone_view(revised_milestone, idx + 1)
            milestone_changes.append({"title": view["title"], "change": "added"})
            continue
        if revised_milestone is None and base_milestone is not None:
            view = _milestone_view(base_milestone, idx + 1)
            milestone_changes.append({"title": view["title"], "change": "removed"})
            continue

        before = _milestone_view(base_milestone, idx + 1)
        after = _milestone_view(revised_milestone, idx + 1)
        changed_fields = []
        for field in ["title", "status", "description", "board_lane", "requires_approval", "roles"]:
            if before.get(field) != after.get(field):
                changed_fields.append(field)
        if changed_fields:
            milestone_changes.append(
                {
                    "title": after["title"],
                    "change": "modified",
                    "changed_fields": changed_fields,
                    "board_lane": after.get("board_lane"),
                    "requires_approval": after.get("requires_approval"),
                }
            )

    summary = {
        "changed_top_level_keys": changed_top_level_keys,
        "override_top_level_keys": sorted(overrides.keys()),
        "approval_milestones": [
            _milestone_view(milestone, idx + 1)["title"]
            for idx, milestone in enumerate(revised_milestones)
            if _milestone_view(milestone, idx + 1).get("requires_approval")
        ],
        "milestone_changes": milestone_changes,
    }
    planner_semantics = revised_plan_json.get("planner_semantics") or {}
    if planner_semantics.get("scope_decision_summary"):
        summary["planner_semantics"] = planner_semantics
    return summary


def build_materialization_guard(
    plan_json: dict | None,
    base_plan_json: dict | None = None,
    based_on_plan_id: int | None = None,
) -> dict:
    plan_json = plan_json or {}
    base_plan_json = base_plan_json or {}
    base_milestones = _listify(base_plan_json.get("milestones"))
    revised_milestones = _listify(plan_json.get("milestones"))

    lane_changes = []
    role_changes = []
    new_approval_milestones = []
    approval_milestones = []

    for idx in range(max(len(base_milestones), len(revised_milestones))):
        base_view = _milestone_view(base_milestones[idx], idx + 1) if idx < len(base_milestones) else None
        revised_view = _milestone_view(revised_milestones[idx], idx + 1) if idx < len(revised_milestones) else None
        if revised_view is None:
            continue

        if revised_view.get("requires_approval"):
            approval_milestones.append(revised_view["title"])
        if based_on_plan_id is not None and revised_view.get("requires_approval") and (not base_view or not base_view.get("requires_approval")):
            new_approval_milestones.append(revised_view["title"])
        if base_view and base_view.get("board_lane") != revised_view.get("board_lane"):
            lane_changes.append({"title": revised_view["title"], "from": base_view.get("board_lane"), "to": revised_view.get("board_lane")})
        if base_view and base_view.get("roles") != revised_view.get("roles"):
            role_changes.append({"title": revised_view["title"], "from": base_view.get("roles"), "to": revised_view.get("roles")})

    revision_summary = summarize_plan_revision(base_plan_json, plan_json, None) if based_on_plan_id else None
    reasons = []
    if based_on_plan_id is not None:
        if new_approval_milestones:
            reasons.append("new approval gates introduced")
        if lane_changes:
            reasons.append("milestone board lanes changed")
        if role_changes:
            reasons.append("milestone role assignments changed")

    return {
        "is_revision": based_on_plan_id is not None,
        "based_on_plan_id": based_on_plan_id,
        "approval_milestones": approval_milestones,
        "new_approval_milestones": new_approval_milestones,
        "lane_changes": lane_changes,
        "role_changes": role_changes,
        "requires_confirmation": bool(reasons),
        "reasons": reasons,
        "revision_summary": revision_summary,
    }


def build_clarify_draft(project: dict) -> tuple[dict, str]:
    raw_goal = _normalize_goal_text(project["raw_goal"])
    scope_hints = _infer_scope_hints(raw_goal)
    roles = _suggest_roles(scope_hints)
    questions = generate_clarification_questions(project, {"scope_hints": scope_hints})

    in_scope = [
        "Turn the raw goal into a structured draft specification.",
        "Capture constraints, success criteria, and approval boundaries.",
        "Prepare the project for milestone-level planning and task materialization.",
    ]
    if scope_hints["needs_api"]:
        in_scope.append("Include API-oriented scope and endpoint expectations in the draft spec.")
    if scope_hints["needs_docs"]:
        in_scope.append("Track documentation/runbook deliverables in the draft spec.")

    out_of_scope = [
        "Fully autonomous multi-turn clarification without review.",
        "Production-grade UI/control-plane polish.",
        "Automatic live apply inside the same controller self-modification task.",
    ]
    if not scope_hints["needs_ui"]:
        out_of_scope.append("A dedicated UI/frontend implementation in this first pass.")

    success_criteria = [
        "The project has at least one structured spec draft.",
        "The spec clearly identifies goal, constraints, and suggested roles.",
        "The spec is usable as input for plan drafting.",
    ]

    clarification_loop = {
        "status": "questions_open",
        "scope_frozen": False,
        "questions": questions,
    }
    spec_json = {
        "raw_goal": raw_goal,
        "clarified_goal": raw_goal,
        "scope_hints": scope_hints,
        "in_scope": in_scope,
        "out_of_scope": out_of_scope,
        "constraints": [
            "Keep the current execution kernel as the durable runtime foundation.",
            "Treat live apply/rebuild as a separate operator step unless explicitly required.",
        ],
        "open_questions": [q["prompt"] for q in questions if q.get("status") != "answered"],
        "approval_boundary": "Changes that affect live runtime/apply should require explicit approval.",
        "success_criteria": success_criteria,
        "suggested_roles": roles,
        "clarification_loop": clarification_loop,
        "clarification_freeze_checklist": build_clarification_freeze_checklist({"clarification_loop": clarification_loop}),
    }
    summary = "Auto-generated clarification draft from the raw project goal."
    return spec_json, summary


def build_plan_draft(
    project: dict,
    latest_spec_json: dict | None,
    active_scope_decisions: dict | None = None,
) -> tuple[dict, str]:
    raw_goal = _normalize_goal_text(project["raw_goal"])
    latest_spec_json = latest_spec_json or {}
    scope_hints = latest_spec_json.get("scope_hints") or _infer_scope_hints(raw_goal)
    roles = latest_spec_json.get("suggested_roles") or _suggest_roles(scope_hints)
    scope_decision_context = _scope_decision_plan_context(active_scope_decisions)

    milestones = [
        {
            "title": "Clarify scope",
            "status": "planned",
            "description": "Refine and freeze the draft specification so execution work has clear scope, constraints, and success criteria.",
            "roles": {"orchestrator": roles.get("orchestrator", "openclaw")},
            "board_lane": "ready",
            "requires_approval": False,
        },
        {
            "title": "Implement core work",
            "status": "planned",
            "description": "Deliver the main implementation tasks needed to satisfy the agreed project goal.",
            "roles": {
                "orchestrator": roles.get("orchestrator", "openclaw"),
                "executor": roles.get("executor", "codex"),
                "reviewer": roles.get("reviewer"),
            },
            "board_lane": "ready",
            "requires_approval": False,
        },
        {
            "title": "Apply and verify",
            "status": "planned",
            "description": "Handle any required live apply/rebuild/deployment and post-change verification as a separate controlled step.",
            "roles": {
                "orchestrator": roles.get("orchestrator", "openclaw"),
                "tester": roles.get("tester"),
                "reviewer": roles.get("reviewer"),
            },
            "board_lane": "apply_pending",
            "requires_approval": True,
        },
    ]

    if scope_hints.get("needs_docs"):
        milestones.insert(
            2,
            {
                "title": "Finalize docs and runbooks",
                "status": "planned",
                "description": "Update operator/developer documentation so the new behavior is understandable and operable.",
                "roles": {
                    "orchestrator": roles.get("orchestrator", "openclaw"),
                    "executor": roles.get("executor", "codex"),
                },
                "board_lane": "ready",
                "requires_approval": False,
            },
        )

    plan_json = {
        "project_key": project["project_key"],
        "goal": raw_goal,
        "roles": roles,
        "scope_hints": scope_hints,
        "milestones": milestones,
        "acceptance_strategy": {
            "execution_kernel": "current production-v1 controller runtime",
            "apply_policy": "separate operator/apply step by default",
        },
    }
    if scope_decision_context:
        plan_json["scope_decision_context"] = scope_decision_context
    planner_semantics = _plan_scope_decision_semantics(scope_decision_context)
    if planner_semantics:
        plan_json["planner_semantics"] = planner_semantics
    summary = "Auto-generated initial plan draft."
    return plan_json, summary


def build_clarify_revision(project: dict, base_spec_json: dict | None, overrides: dict | None = None) -> tuple[dict, str]:
    generated_spec_json, _ = build_clarify_draft(project)
    revised_spec_json = _deep_merge(generated_spec_json, base_spec_json or {})
    revised_spec_json = _deep_merge(revised_spec_json, overrides or {})
    revised_spec_json["clarification_freeze_checklist"] = build_clarification_freeze_checklist(revised_spec_json)
    summary = "Auto-generated revised clarification draft from the previous spec."
    return revised_spec_json, summary


def build_plan_revision(
    project: dict,
    latest_spec_json: dict | None,
    base_plan_json: dict | None,
    overrides: dict | None = None,
    active_scope_decisions: dict | None = None,
) -> tuple[dict, str]:
    generated_plan_json, _ = build_plan_draft(
        project,
        latest_spec_json,
        active_scope_decisions=active_scope_decisions,
    )
    revised_plan_json = _deep_merge(generated_plan_json, base_plan_json or {})
    revised_plan_json = _deep_merge(revised_plan_json, overrides or {})
    scope_decision_context = _scope_decision_plan_context(active_scope_decisions)
    if scope_decision_context:
        revised_plan_json["scope_decision_context"] = scope_decision_context
    else:
        revised_plan_json.pop("scope_decision_context", None)
    planner_semantics = _plan_scope_decision_semantics(scope_decision_context)
    if planner_semantics:
        revised_plan_json["planner_semantics"] = planner_semantics
    else:
        revised_plan_json.pop("planner_semantics", None)
    summary = "Auto-generated revised plan draft from the previous plan."
    return revised_plan_json, summary
