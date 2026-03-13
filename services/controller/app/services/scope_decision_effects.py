from typing import Any

SOFT_WARNING_DECISION_TYPES = {"exclude", "constraint", "sequencing", "defer"}
APPLY_CONFIRMATION_REQUIRED_DECISION_TYPES = {"exclude", "sequencing", "defer"}
EFFECT_PROFILES = {
    "exclude": {
        "effect_code": "exclude_attention_needed",
        "effect_level": "soft_warning",
        "hint": "Keep excluded work out of this step unless scope is explicitly revised.",
    },
    "constraint": {
        "effect_code": "constraint_attention_needed",
        "effect_level": "soft_warning",
        "hint": "Carry the constraint into the contract, execution notes, and verification evidence.",
    },
    "sequencing": {
        "effect_code": "sequencing_attention_needed",
        "effect_level": "soft_warning",
        "hint": "Check ordering and prerequisite expectations before proceeding.",
    },
    "defer": {
        "effect_code": "defer_attention_needed",
        "effect_level": "soft_warning",
        "hint": "Treat deferred work as later-iteration work unless it is explicitly reopened.",
    },
    "include": {
        "effect_code": "include_guidance",
        "effect_level": "informational",
        "hint": "Positive in-scope guidance for this step.",
    },
    "assumption": {
        "effect_code": "assumption_active",
        "effect_level": "informational",
        "hint": "Working assumption only; revise or clarify if it stops matching reality.",
    },
}
PHASE_MATCHES = {
    "plan": {"plan"},
    "materialize": {"materialize"},
    # Current scope decisions do not yet expose a dedicated execute phase,
    # so execution-facing warnings reuse materialize-scoped decisions.
    "execute": {"materialize"},
    "apply": {"apply"},
}
PHASE_LABELS = {
    "plan": "planning",
    "materialize": "materialization",
    "execute": "execution",
    "apply": "apply follow-up",
}


def _compact_text(value: str | None, max_length: int = 160) -> str | None:
    cleaned = " ".join((value or "").split())
    if not cleaned:
        return None
    if len(cleaned) <= max_length:
        return cleaned
    return cleaned[: max_length - 3].rstrip() + "..."


def _phase_matches(decision_phase: str | None, phase: str) -> bool:
    if not decision_phase or decision_phase == "all":
        return True
    return decision_phase in PHASE_MATCHES.get(phase, {phase})


def _dedupe_preserve_order(values: list[str]) -> list[str]:
    deduped = []
    for value in values:
        if value and value not in deduped:
            deduped.append(value)
    return deduped


def _compact_matching_decision(decision: dict[str, Any], profile: dict[str, str]) -> dict[str, Any]:
    return {
        "decision_key": decision.get("decision_key"),
        "title": decision.get("title"),
        "summary": decision.get("summary"),
        "decision_type": decision.get("decision_type"),
        "status": decision.get("status") or "accepted",
        "applies_to_phase": decision.get("applies_to_phase") or "all",
        "source_clarification_item_id": decision.get("source_clarification_item_id"),
        "effect_code": profile["effect_code"],
        "effect_level": profile["effect_level"],
        "hint": profile["hint"],
        "directive": _compact_text(
            decision.get("summary") or decision.get("title") or decision.get("decision_key"),
            max_length=160,
        ),
    }


def build_scope_warning_record(
    *,
    source: str,
    effects: dict[str, Any] | None,
    source_label: str | None = None,
    max_decisions: int = 3,
) -> dict[str, Any] | None:
    effects = effects or {}
    if (effects.get("warning_count") or 0) <= 0:
        return None

    matching_decisions = list(effects.get("matching_decisions") or [])
    decision_keys = [
        decision.get("decision_key")
        for decision in matching_decisions
        if decision.get("decision_key")
    ]
    top_decisions = []
    for decision in matching_decisions[:max_decisions]:
        top_decisions.append(
            {
                "decision_key": decision.get("decision_key"),
                "title": decision.get("title"),
                "decision_type": decision.get("decision_type"),
                "effect_code": decision.get("effect_code"),
                "directive": _compact_text(decision.get("directive") or decision.get("summary") or decision.get("hint"), max_length=120),
                "hint": decision.get("hint"),
            }
        )

    return {
        "source": source,
        "source_label": source_label or source.replace("_", " ").title(),
        "phase": effects.get("phase"),
        "summary": effects.get("summary") or "Active scope decisions require explicit attention but do not block.",
        "warning_count": effects.get("warning_count") or 0,
        "effect_codes": list(effects.get("effect_codes") or []),
        "decision_keys": decision_keys,
        "top_decisions": top_decisions,
        "non_blocking": bool(effects.get("non_blocking", True)),
    }



def evaluate_scope_decision_effects(
    *,
    phase: str,
    materialization_scope_context: dict | None = None,
    planner_semantics: dict | None = None,
    active_scope_decisions: dict | None = None,
) -> dict[str, Any] | None:
    materialization_scope_context = materialization_scope_context or {}
    planner_semantics = planner_semantics or {}
    active_scope_decisions = active_scope_decisions or {}

    active_decisions = list(
        materialization_scope_context.get("active_decisions")
        or active_scope_decisions.get("latest_decisions")
        or []
    )
    summary_seed = (
        materialization_scope_context.get("scope_decision_summary")
        or planner_semantics.get("scope_decision_summary")
    )

    if not active_decisions and not summary_seed:
        return None

    matching_decisions = []
    effect_codes = []
    hints = []
    confirmation_required_count = 0
    for decision in active_decisions:
        if not _phase_matches(decision.get("applies_to_phase"), phase):
            continue
        decision_type = decision.get("decision_type") or "assumption"
        profile = EFFECT_PROFILES.get(
            decision_type,
            {
                "effect_code": f"{decision_type}_attention_needed",
                "effect_level": "informational",
                "hint": "Treat this active scope decision as read-only guidance for now.",
            },
        )
        if phase == "apply" and decision_type in APPLY_CONFIRMATION_REQUIRED_DECISION_TYPES:
            profile = {
                **profile,
                "effect_level": "confirmation_required",
                "hint": "Explicit approval is required before this apply step proceeds.",
            }
            confirmation_required_count += 1
        effect_codes.append(profile["effect_code"])
        hints.append(profile["hint"])
        matching_decisions.append(_compact_matching_decision(decision, profile))

    effect_codes = _dedupe_preserve_order(effect_codes)
    hints = _dedupe_preserve_order(hints)
    warning_count = sum(1 for decision in matching_decisions if decision.get("decision_type") in SOFT_WARNING_DECISION_TYPES)
    informational_count = len(matching_decisions) - warning_count
    confirmation_required = confirmation_required_count > 0
    enforcement_level = "confirmation_required" if confirmation_required else ("soft_warning" if warning_count else "informational")
    recommended_action = "create_approval_request" if confirmation_required else ("warn" if enforcement_level == "soft_warning" else "none")

    phase_label = PHASE_LABELS.get(phase, phase)
    if matching_decisions:
        summary = f"{len(matching_decisions)} active scope decision(s) affect {phase_label}."
        if confirmation_required:
            summary += f" {confirmation_required_count} require explicit approval before {phase_label} proceeds."
            remaining_warnings = warning_count - confirmation_required_count
            if remaining_warnings > 0:
                summary += f" {remaining_warnings} more still require explicit attention."
        elif warning_count:
            summary += f" {warning_count} require explicit attention but do not block."
        else:
            summary += " Guidance remains informational only."
    else:
        summary = (
            f"Active scope decisions are present, but none directly target {phase_label}; "
            "carry forward as informational context only."
        )
        if summary_seed:
            summary = f"{summary} {summary_seed}"

    return {
        "phase": phase,
        "enforcement_level": enforcement_level,
        "effect_codes": effect_codes,
        "summary": summary,
        "matching_decisions": matching_decisions,
        "recommended_action": recommended_action,
        "non_blocking": not confirmation_required,
        "decision_count": len(matching_decisions),
        "warning_count": warning_count,
        "informational_count": informational_count,
        "confirmation_required_count": confirmation_required_count,
        "requires_explicit_approval": confirmation_required,
        "hints": hints,
    }
