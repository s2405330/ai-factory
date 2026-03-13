import json
import re
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.repositories.clarification_item_events import (
    add_clarification_item_event,
    list_clarification_item_events,
)
from app.repositories.clarification_items import (
    create_clarification_item,
    get_clarification_item,
    list_clarification_items,
    update_clarification_item,
)
from app.repositories.clarification_links import (
    create_clarification_link,
    delete_clarification_link,
    list_clarification_links,
)
from app.repositories.db import get_conn
from app.services.scope_decisions import create_scope_decision_in_tx

ALLOWED_ITEM_STATUSES = {"open", "in_progress", "answered", "accepted", "rejected", "obsolete"}
ALLOWED_PHASES = {"clarify", "plan", "materialize", "apply"}
ALLOWED_LINK_TARGET_TYPES = {"risk", "acceptance_item", "milestone", "task", "scope_decision"}
ALLOWED_LINK_TYPES = {"blocks", "clarifies", "derived_from", "affects", "resolves"}
TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
STATUS_TRANSITIONS = {
    "open": {"open", "in_progress", "answered", "rejected", "obsolete"},
    "in_progress": {"open", "in_progress", "answered", "rejected", "obsolete"},
    "answered": {"open", "in_progress", "answered", "accepted", "rejected", "obsolete"},
    "accepted": {"accepted"},
    "rejected": {"rejected"},
    "obsolete": {"obsolete"},
}
MAX_DERIVED_SCOPE_DECISIONS = 10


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
    phase = _clean_token(value, "required_by_phase")
    if phase not in ALLOWED_PHASES:
        raise HTTPException(status_code=400, detail=f"unsupported required_by_phase: {phase}")
    return phase


def _clean_link_target_type(value: str | None) -> str:
    target_type = _clean_token(value, "target_type", required=True)
    if target_type not in ALLOWED_LINK_TARGET_TYPES:
        raise HTTPException(status_code=400, detail=f"unsupported clarification link target_type: {target_type}")
    return target_type


def _clean_link_type(value: str | None) -> str:
    link_type = _clean_token(value, "link_type", required=True)
    if link_type not in ALLOWED_LINK_TYPES:
        raise HTTPException(status_code=400, detail=f"unsupported clarification link link_type: {link_type}")
    return link_type


def _clean_status(value: str | None, default: str = "open") -> str:
    if value is None:
        return default
    status = _clean_token(value, "status", required=True)
    if status not in ALLOWED_ITEM_STATUSES:
        raise HTTPException(status_code=400, detail=f"unsupported clarification item status: {status}")
    return status


def _clean_priority(value: int | None) -> int:
    if value is None:
        return 10
    if value < 0 or value > 100:
        raise HTTPException(status_code=400, detail="priority must be between 0 and 100")
    return value


def _clean_metadata(value) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="metadata_json must be an object")
    return value


def _clean_derived_scope_decisions(value) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise HTTPException(status_code=400, detail="derived_scope_decisions must be a list")
    if len(value) > MAX_DERIVED_SCOPE_DECISIONS:
        raise HTTPException(
            status_code=400,
            detail=f"derived_scope_decisions may contain at most {MAX_DERIVED_SCOPE_DECISIONS} items",
        )

    cleaned = []
    for index, entry in enumerate(value):
        if not isinstance(entry, dict):
            raise HTTPException(
                status_code=400,
                detail=f"derived_scope_decisions[{index}] must be an object",
            )
        cleaned.append(entry)
    return cleaned


def _build_resolution_summary(answer_text: str, explicit_summary: str | None) -> str:
    summary = _clean_text(explicit_summary, "resolution_summary")
    if summary:
        return summary
    return answer_text[:240]


def _ensure_status_transition(current_status: str, next_status: str):
    allowed = STATUS_TRANSITIONS.get(current_status, {current_status})
    if next_status not in allowed:
        raise HTTPException(
            status_code=409,
            detail=f"invalid clarification item status transition: {current_status} -> {next_status}",
        )


def _answerable_status(status: str) -> bool:
    return status in {"open", "in_progress", "answered"}


def _owner_ref(item: dict) -> dict:
    return {
        "owner_type": item.get("owner_type"),
        "owner_id": item.get("owner_id"),
    }


def _owner_changed(before: dict, after: dict) -> bool:
    return before.get("owner_type") != after.get("owner_type") or before.get("owner_id") != after.get("owner_id")


def _created_event_payload(item: dict) -> dict:
    return {
        "item_key": item["item_key"],
        "kind": item["kind"],
        "status": item["status"],
        "required": item["required"],
        "priority": item["priority"],
        "required_by_phase": item.get("required_by_phase"),
        **_owner_ref(item),
    }


def _status_changed_event_payload(before_status: str, after_status: str) -> dict:
    return {
        "from_status": before_status,
        "to_status": after_status,
    }


def _owner_changed_event_payload(before: dict, after: dict) -> dict:
    return {
        "from_owner_type": before.get("owner_type"),
        "from_owner_id": before.get("owner_id"),
        "to_owner_type": after.get("owner_type"),
        "to_owner_id": after.get("owner_id"),
    }


def _answer_recorded_event_payload(item: dict) -> dict:
    answered_at = item.get("answered_at")
    if answered_at is not None:
        answered_at = answered_at.isoformat()
    return {
        "answered_by": item.get("answered_by"),
        "answered_at": answered_at,
        "resolution_type": item.get("resolution_type"),
        "resolution_summary": item.get("resolution_summary"),
        "status": item["status"],
    }


def _linked_event_payload(link: dict) -> dict:
    return {
        "link_id": link["id"],
        "target_type": link["target_type"],
        "target_id": link["target_id"],
        "link_type": link["link_type"],
        "metadata_json": link.get("metadata_json") or {},
    }


def _unlinked_event_payload(link: dict) -> dict:
    return {
        "link_id": link["id"],
        "target_type": link["target_type"],
        "target_id": link["target_id"],
        "link_type": link["link_type"],
    }


def list_clarification_items_service(
    project_id: int,
    status: str | None = None,
    required_by_phase: str | None = None,
    limit: int = 100,
) -> list[dict]:
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 200")
    normalized_status = _clean_status(status) if status is not None else None
    normalized_phase = _clean_phase(required_by_phase)
    return list_clarification_items(project_id, normalized_status, normalized_phase, limit)


def get_clarification_item_service(project_id: int, item_id: int) -> dict:
    item = get_clarification_item(project_id, item_id)
    if not item:
        raise HTTPException(status_code=404, detail=f"clarification item not found: {item_id}")
    return item


def list_clarification_item_events_service(project_id: int, item_id: int, limit: int = 50) -> list[dict]:
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 200")
    get_clarification_item_service(project_id, item_id)
    return list_clarification_item_events(project_id, item_id, limit)


def list_clarification_links_service(project_id: int, item_id: int, limit: int = 100) -> list[dict]:
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 200")
    get_clarification_item_service(project_id, item_id)
    return list_clarification_links(project_id, item_id, limit)


def create_clarification_link_service(project_id: int, item_id: int, payload: dict) -> dict:
    target_type = _clean_link_target_type(payload.get("target_type"))
    target_id = _clean_text(payload.get("target_id"), "target_id", required=True)
    link_type = _clean_link_type(payload.get("link_type"))
    metadata_json = _clean_metadata(payload.get("metadata_json"))

    try:
        with get_conn() as conn:
            if not get_clarification_item(project_id, item_id, for_update=True, conn=conn):
                raise HTTPException(status_code=404, detail=f"clarification item not found: {item_id}")
            link = create_clarification_link(
                project_id=project_id,
                clarification_item_id=item_id,
                target_type=target_type,
                target_id=target_id,
                link_type=link_type,
                metadata_json=metadata_json,
                conn=conn,
            )
            add_clarification_item_event(
                project_id=project_id,
                clarification_item_id=item_id,
                event_type="linked",
                payload=_linked_event_payload(link),
                conn=conn,
            )
            return link
    except IntegrityError as exc:
        message = str(exc).lower()
        if "idx_clarification_links_unique" in message or (
            "clarification_links" in message and ("duplicate" in message or "unique" in message)
        ):
            raise HTTPException(
                status_code=409,
                detail=f"clarification link already exists for item {item_id}: {link_type} {target_type} {target_id}",
            ) from exc
        raise


def delete_clarification_link_service(project_id: int, item_id: int, link_id: int) -> dict:
    with get_conn() as conn:
        if not get_clarification_item(project_id, item_id, for_update=True, conn=conn):
            raise HTTPException(status_code=404, detail=f"clarification item not found: {item_id}")
        link = delete_clarification_link(project_id, item_id, link_id, conn=conn)
        if not link:
            raise HTTPException(status_code=404, detail=f"clarification link not found: {link_id}")
        add_clarification_item_event(
            project_id=project_id,
            clarification_item_id=item_id,
            event_type="unlinked",
            payload=_unlinked_event_payload(link),
            conn=conn,
        )
        return link


def create_clarification_item_service(project_id: int, payload: dict) -> dict:
    prompt = _clean_text(payload.get("prompt"), "prompt", required=True)
    rationale = _clean_text(payload.get("rationale"), "rationale")
    item_key = _clean_token(payload.get("item_key"), "item_key") or f"cq-{project_id}-{uuid.uuid4().hex[:12]}"
    kind = _clean_token(payload.get("kind") or "question", "kind", required=True)
    status = _clean_status(payload.get("status"), default="open")
    if status not in {"open", "in_progress"}:
        raise HTTPException(status_code=400, detail="new clarification items must start as open or in_progress")
    priority = _clean_priority(payload.get("priority"))
    owner_type = _clean_token(payload.get("owner_type"), "owner_type")
    owner_id = _clean_text(payload.get("owner_id"), "owner_id")
    source_type = _clean_token(payload.get("source_type"), "source_type")
    source_id = _clean_text(payload.get("source_id"), "source_id")
    required_by_phase = _clean_phase(payload.get("required_by_phase")) or "plan"
    metadata_json = _clean_metadata(payload.get("metadata_json"))
    required = bool(payload.get("required", True))

    try:
        with get_conn() as conn:
            item = create_clarification_item(
                project_id=project_id,
                item_key=item_key,
                kind=kind,
                prompt=prompt,
                rationale=rationale,
                required=required,
                status=status,
                priority=priority,
                owner_type=owner_type,
                owner_id=owner_id,
                source_type=source_type,
                source_id=source_id,
                required_by_phase=required_by_phase,
                resolution_type=None,
                resolution_summary=None,
                answer_text=None,
                answered_by=None,
                metadata_json=metadata_json,
                conn=conn,
            )
            add_clarification_item_event(
                project_id=project_id,
                clarification_item_id=item["id"],
                event_type="created",
                payload=_created_event_payload(item),
                conn=conn,
            )
            return item
    except IntegrityError as exc:
        message = str(exc).lower()
        if "idx_clarification_questions_project_item_key" in message or (
            "item_key" in message and ("duplicate" in message or "unique" in message)
        ):
            raise HTTPException(status_code=409, detail=f"clarification item_key already exists: {item_key}") from exc
        raise


def patch_clarification_item_service(project_id: int, item_id: int, payload: dict) -> dict:
    with get_conn() as conn:
        current = get_clarification_item(project_id, item_id, for_update=True, conn=conn)
        if not current:
            raise HTTPException(status_code=404, detail=f"clarification item not found: {item_id}")

        updates = {}
        if "prompt" in payload:
            updates["prompt"] = _clean_text(payload.get("prompt"), "prompt", required=True)
        if "rationale" in payload:
            updates["rationale"] = _clean_text(payload.get("rationale"), "rationale")
        if "kind" in payload:
            updates["kind"] = _clean_token(payload.get("kind"), "kind", required=True)
        if "required" in payload:
            updates["required"] = bool(payload.get("required"))
        if "priority" in payload:
            updates["priority"] = _clean_priority(payload.get("priority"))
        if "owner_type" in payload:
            updates["owner_type"] = _clean_token(payload.get("owner_type"), "owner_type")
        if "owner_id" in payload:
            updates["owner_id"] = _clean_text(payload.get("owner_id"), "owner_id")
        if "source_type" in payload:
            updates["source_type"] = _clean_token(payload.get("source_type"), "source_type")
        if "source_id" in payload:
            updates["source_id"] = _clean_text(payload.get("source_id"), "source_id")
        if "required_by_phase" in payload:
            updates["required_by_phase"] = _clean_phase(payload.get("required_by_phase"))
        if "resolution_type" in payload:
            updates["resolution_type"] = _clean_token(payload.get("resolution_type"), "resolution_type")
        if "resolution_summary" in payload:
            updates["resolution_summary"] = _clean_text(payload.get("resolution_summary"), "resolution_summary")
        if "metadata_json" in payload:
            updates["metadata_json"] = json.dumps(_clean_metadata(payload.get("metadata_json")))
        if "status" in payload:
            next_status = _clean_status(payload.get("status"))
            _ensure_status_transition(current["status"], next_status)
            if next_status == "answered" and not current.get("answer_text"):
                raise HTTPException(status_code=409, detail="cannot mark clarification item answered without answer_text")
            if next_status == "accepted" and current["status"] != "answered":
                raise HTTPException(status_code=409, detail="clarification item must be answered before it can be accepted")
            updates["status"] = next_status

        if not updates:
            raise HTTPException(status_code=400, detail="no clarification item fields were provided")

        item = update_clarification_item(project_id, item_id, updates, conn=conn)
        if not item:
            raise HTTPException(status_code=404, detail=f"clarification item not found: {item_id}")

        if item["status"] != current["status"]:
            add_clarification_item_event(
                project_id=project_id,
                clarification_item_id=item_id,
                event_type="status_changed",
                payload=_status_changed_event_payload(current["status"], item["status"]),
                conn=conn,
            )
        if _owner_changed(current, item):
            add_clarification_item_event(
                project_id=project_id,
                clarification_item_id=item_id,
                event_type="owner_changed",
                payload=_owner_changed_event_payload(current, item),
                conn=conn,
            )
        return item


def answer_clarification_item_service(project_id: int, item_id: int, payload: dict) -> dict:
    answer_text = _clean_text(payload.get("answer_text"), "answer_text", required=True)
    answered_by = _clean_text(payload.get("answered_by"), "answered_by", required=True)
    resolution_type = _clean_token(payload.get("resolution_type") or "answered", "resolution_type", required=True)
    resolution_summary = _build_resolution_summary(answer_text, payload.get("resolution_summary"))
    metadata_json = _clean_metadata(payload.get("metadata_json")) if "metadata_json" in payload else None
    derived_scope_decisions = _clean_derived_scope_decisions(payload.get("derived_scope_decisions"))

    with get_conn() as conn:
        current = get_clarification_item(project_id, item_id, for_update=True, conn=conn)
        if not current:
            raise HTTPException(status_code=404, detail=f"clarification item not found: {item_id}")
        if not _answerable_status(current["status"]):
            raise HTTPException(
                status_code=409,
                detail=f"clarification item cannot be answered from status: {current['status']}",
            )
        updates = {
            "answer_text": answer_text,
            "answered_by": answered_by,
            "answered_at": datetime.now(timezone.utc),
            "resolution_type": resolution_type,
            "resolution_summary": resolution_summary,
            "status": "answered",
        }
        if metadata_json is not None:
            updates["metadata_json"] = json.dumps(metadata_json)
        item = update_clarification_item(project_id, item_id, updates, conn=conn)
        if not item:
            raise HTTPException(status_code=404, detail=f"clarification item not found: {item_id}")

        add_clarification_item_event(
            project_id=project_id,
            clarification_item_id=item_id,
            event_type="answer_recorded",
            payload=_answer_recorded_event_payload(item),
            conn=conn,
        )
        if item["status"] != current["status"]:
            add_clarification_item_event(
                project_id=project_id,
                clarification_item_id=item_id,
                event_type="status_changed",
                payload=_status_changed_event_payload(current["status"], item["status"]),
                conn=conn,
            )

        created_decisions = [
            create_scope_decision_in_tx(
                project_id,
                decision_payload,
                conn=conn,
                default_source_clarification_item_id=item_id,
                default_created_by=answered_by,
                allowed_source_clarification_item_id=item_id,
            )
            for decision_payload in derived_scope_decisions
        ]
        return {
            **item,
            "derived_scope_decisions": created_decisions,
        }
