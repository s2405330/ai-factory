import json
import re
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.repositories.clarification_item_events import add_clarification_item_event
from app.repositories.clarification_items import get_clarification_item
from app.repositories.clarification_links import create_clarification_link
from app.repositories.db import get_conn
from app.repositories.scope_decision_events import (
    add_scope_decision_event,
    list_scope_decision_events,
)
from app.repositories.scope_decisions import (
    create_scope_decision,
    get_scope_decision,
    list_active_scope_decisions,
    list_scope_decisions,
    update_scope_decision,
)

ALLOWED_DECISION_TYPES = {"include", "exclude", "constraint", "defer", "assumption", "sequencing"}
ALLOWED_DECISION_STATUSES = {"proposed", "accepted", "applied", "superseded"}
ALLOWED_PHASES = {"clarify", "plan", "materialize", "apply"}
TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
STATUS_TRANSITIONS = {
    "proposed": {"proposed", "accepted", "superseded"},
    "accepted": {"accepted", "applied", "superseded"},
    "applied": {"applied", "superseded"},
    "superseded": {"superseded"},
}


def _clean_text(value: str | None, field_name: str, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise HTTPException(status_code=400, detail=f"{field_name} is required")
        return None
    cleaned = value.strip()
    if required and not cleaned:
        raise HTTPException(status_code=400, detail=f"{field_name} is required")
    return cleaned or None


def _clean_token(value: str | None, field_name: str, required: bool = False) -> str | None:
    cleaned = _clean_text(value, field_name, required=required)
    if cleaned is None:
        return None
    token = cleaned.lower()
    if not TOKEN_RE.match(token):
        raise HTTPException(
            status_code=400,
            detail=f"{field_name} must be a lowercase token using letters, digits, dashes, or underscores",
        )
    return token


def _clean_phase(value: str | None) -> str | None:
    if value is None:
        return None
    phase = _clean_token(value, "applies_to_phase")
    if phase not in ALLOWED_PHASES:
        raise HTTPException(status_code=400, detail=f"unsupported applies_to_phase: {phase}")
    return phase


def _clean_decision_type(value: str | None) -> str:
    decision_type = _clean_token(value, "decision_type", required=True)
    if decision_type not in ALLOWED_DECISION_TYPES:
        raise HTTPException(status_code=400, detail=f"unsupported scope decision type: {decision_type}")
    return decision_type


def _clean_status(value: str | None, default: str = "proposed") -> str:
    if value is None:
        return default
    status = _clean_token(value, "status", required=True)
    if status not in ALLOWED_DECISION_STATUSES:
        raise HTTPException(status_code=400, detail=f"unsupported scope decision status: {status}")
    return status


def _clean_payload(value) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="payload_json must be an object")
    return value


def _clean_source_clarification_item_id(value) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int) or value < 1:
        raise HTTPException(status_code=400, detail="source_clarification_item_id must be a positive integer")
    return value


def _ensure_status_transition(current_status: str, next_status: str):
    allowed = STATUS_TRANSITIONS.get(current_status, {current_status})
    if next_status not in allowed:
        raise HTTPException(
            status_code=409,
            detail=f"invalid scope decision status transition: {current_status} -> {next_status}",
        )


def _linked_event_payload(link: dict) -> dict:
    return {
        "link_id": link["id"],
        "target_type": link["target_type"],
        "target_id": link["target_id"],
        "link_type": link["link_type"],
        "metadata_json": link.get("metadata_json") or {},
    }


def _created_scope_decision_event_payload(decision: dict) -> dict:
    return {
        "decision_key": decision["decision_key"],
        "decision_type": decision["decision_type"],
        "status": decision["status"],
        "source_clarification_item_id": decision.get("source_clarification_item_id"),
        "applies_to_phase": decision.get("applies_to_phase"),
    }


def _status_changed_scope_decision_event_payload(before: dict, after: dict) -> dict:
    payload = {
        "from_status": before["status"],
        "to_status": after["status"],
    }
    applied_at = after.get("applied_at")
    if after.get("status") == "applied" and applied_at is not None:
        payload["applied_at"] = applied_at.isoformat()
    return payload


def _updated_scope_decision_event_payload(changed_fields: list[str]) -> dict:
    return {
        "changed_fields": changed_fields,
    }


def _normalize_create_scope_decision_payload(
    project_id: int,
    payload: dict,
    *,
    default_source_clarification_item_id: int | None = None,
    default_created_by: str | None = None,
    allowed_source_clarification_item_id: int | None = None,
) -> dict:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="scope decision payload must be an object")

    decision_key = _clean_token(payload.get("decision_key"), "decision_key") or f"sd-{project_id}-{uuid.uuid4().hex[:12]}"
    if "source_clarification_item_id" in payload:
        source_clarification_item_id = _clean_source_clarification_item_id(payload.get("source_clarification_item_id"))
    else:
        source_clarification_item_id = default_source_clarification_item_id

    if (
        allowed_source_clarification_item_id is not None
        and source_clarification_item_id not in {None, allowed_source_clarification_item_id}
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "derived scope decisions may only use source_clarification_item_id=null "
                f"or the answered clarification item id: {allowed_source_clarification_item_id}"
            ),
        )

    created_by = _clean_text(payload.get("created_by"), "created_by") or default_created_by
    if not created_by:
        raise HTTPException(status_code=400, detail="created_by is required")

    return {
        "decision_key": decision_key,
        "source_clarification_item_id": source_clarification_item_id,
        "title": _clean_text(payload.get("title"), "title", required=True),
        "summary": _clean_text(payload.get("summary"), "summary"),
        "decision_type": _clean_decision_type(payload.get("decision_type")),
        "status": _clean_status(payload.get("status"), default="proposed"),
        "applies_to_phase": _clean_phase(payload.get("applies_to_phase")),
        "payload_json": _clean_payload(payload.get("payload_json")),
        "created_by": created_by,
    }


def create_scope_decision_in_tx(
    project_id: int,
    payload: dict,
    *,
    conn,
    default_source_clarification_item_id: int | None = None,
    default_created_by: str | None = None,
    allowed_source_clarification_item_id: int | None = None,
) -> dict:
    normalized = _normalize_create_scope_decision_payload(
        project_id,
        payload,
        default_source_clarification_item_id=default_source_clarification_item_id,
        default_created_by=default_created_by,
        allowed_source_clarification_item_id=allowed_source_clarification_item_id,
    )
    source_clarification_item_id = normalized["source_clarification_item_id"]

    try:
        if source_clarification_item_id is not None:
            item = get_clarification_item(
                project_id,
                source_clarification_item_id,
                for_update=True,
                conn=conn,
            )
            if not item:
                raise HTTPException(
                    status_code=404,
                    detail=f"clarification item not found: {source_clarification_item_id}",
                )

        decision = create_scope_decision(
            project_id=project_id,
            decision_key=normalized["decision_key"],
            source_clarification_item_id=source_clarification_item_id,
            title=normalized["title"],
            summary=normalized["summary"],
            decision_type=normalized["decision_type"],
            status=normalized["status"],
            applies_to_phase=normalized["applies_to_phase"],
            payload_json=normalized["payload_json"],
            created_by=normalized["created_by"],
            conn=conn,
        )
        add_scope_decision_event(
            project_id=project_id,
            scope_decision_id=decision["id"],
            event_type="created",
            payload=_created_scope_decision_event_payload(decision),
            conn=conn,
        )
        if source_clarification_item_id is not None:
            link = create_clarification_link(
                project_id=project_id,
                clarification_item_id=source_clarification_item_id,
                target_type="scope_decision",
                target_id=str(decision["id"]),
                link_type="resolves",
                metadata_json={"decision_key": decision["decision_key"]},
                conn=conn,
            )
            add_clarification_item_event(
                project_id=project_id,
                clarification_item_id=source_clarification_item_id,
                event_type="linked",
                payload=_linked_event_payload(link),
                conn=conn,
            )
        return decision
    except IntegrityError as exc:
        message = str(exc).lower()
        if "idx_scope_decisions_project_decision_key" in message or (
            "decision_key" in message and ("duplicate" in message or "unique" in message)
        ):
            raise HTTPException(
                status_code=409,
                detail=f"scope decision decision_key already exists: {normalized['decision_key']}",
            ) from exc
        raise


def summarize_active_scope_decisions(project_id: int, limit: int = 25) -> dict:
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 200")

    decisions = list_active_scope_decisions(project_id, 200)
    latest_decisions = decisions[:limit]
    by_phase = {}
    by_type = {}
    accepted_count = 0
    applied_count = 0

    for decision in decisions:
        status = decision.get("status")
        if status == "accepted":
            accepted_count += 1
        elif status == "applied":
            applied_count += 1

        phase_key = decision.get("applies_to_phase") or "all"
        by_phase[phase_key] = by_phase.get(phase_key, 0) + 1

        decision_type = decision.get("decision_type") or "unknown"
        by_type[decision_type] = by_type.get(decision_type, 0) + 1

    return {
        "count": len(decisions),
        "accepted_count": accepted_count,
        "applied_count": applied_count,
        "by_phase": by_phase,
        "by_type": by_type,
        "latest_decisions": latest_decisions,
    }


def list_scope_decisions_service(project_id: int, limit: int = 100) -> list[dict]:
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 200")
    return list_scope_decisions(project_id, limit)


def get_scope_decision_service(project_id: int, decision_id: int) -> dict:
    decision = get_scope_decision(project_id, decision_id)
    if not decision:
        raise HTTPException(status_code=404, detail=f"scope decision not found: {decision_id}")
    return decision


def list_scope_decision_events_service(project_id: int, decision_id: int, limit: int = 50) -> list[dict]:
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 200")
    get_scope_decision_service(project_id, decision_id)
    return list_scope_decision_events(project_id, decision_id, limit)


def create_scope_decision_service(project_id: int, payload: dict) -> dict:
    with get_conn() as conn:
        return create_scope_decision_in_tx(project_id, payload, conn=conn)


def patch_scope_decision_service(project_id: int, decision_id: int, payload: dict) -> dict:
    with get_conn() as conn:
        current = get_scope_decision(project_id, decision_id, for_update=True, conn=conn)
        if not current:
            raise HTTPException(status_code=404, detail=f"scope decision not found: {decision_id}")

        updates = {}
        if "summary" in payload:
            updates["summary"] = _clean_text(payload.get("summary"), "summary")
        if "payload_json" in payload:
            updates["payload_json"] = json.dumps(_clean_payload(payload.get("payload_json")))
        if "status" in payload:
            next_status = _clean_status(payload.get("status"))
            _ensure_status_transition(current["status"], next_status)
            updates["status"] = next_status
            if next_status == "applied" and current.get("applied_at") is None:
                updates["applied_at"] = datetime.now(timezone.utc)

        if not updates:
            raise HTTPException(status_code=400, detail="no scope decision fields were provided")

        decision = update_scope_decision(project_id, decision_id, updates, conn=conn)
        if not decision:
            raise HTTPException(status_code=404, detail=f"scope decision not found: {decision_id}")

        if decision["status"] != current["status"]:
            add_scope_decision_event(
                project_id=project_id,
                scope_decision_id=decision_id,
                event_type="status_changed",
                payload=_status_changed_scope_decision_event_payload(current, decision),
                conn=conn,
            )

        changed_fields = []
        if decision.get("summary") != current.get("summary"):
            changed_fields.append("summary")
        if decision.get("payload_json") != current.get("payload_json"):
            changed_fields.append("payload_json")
        if changed_fields:
            add_scope_decision_event(
                project_id=project_id,
                scope_decision_id=decision_id,
                event_type="updated",
                payload=_updated_scope_decision_event_payload(changed_fields),
                conn=conn,
            )
        return decision
