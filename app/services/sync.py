"""Data flows between LabPilot and external tools (calendar + webhook notifications)."""

from __future__ import annotations

import logging
from datetime import datetime

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import BusySlot, SyncLog, User, Workshop
from app.services.graph import GraphConnector, GraphError

log = logging.getLogger(__name__)


def _log(db: Session, connector: str, action: str, status: str, detail: str = "") -> None:
    db.add(SyncLog(connector=connector, action=action, status=status, detail=detail[:2000]))


def _attendees(workshop: Workshop) -> list[str]:
    return sorted({p.user.email for p in workshop.participants} | {workshop.organizer.email})


def _event_for(workshop: Workshop) -> dict:
    agenda = "\n".join(f"- {i['title']} ({i['minutes']} min)" for i in workshop.agenda or [])
    body = f"{workshop.goal}\n\nAgenda:\n{agenda}".strip()
    location = workshop.room.name if workshop.room else "TBD"
    return GraphConnector.build_event(workshop.title, body, workshop.start, workshop.end, location, _attendees(workshop))


def push_workshop(db: Session, workshop: Workshop, graph: GraphConnector | None = None) -> None:
    """Create or update the calendar event for a scheduled workshop and send a notification."""
    graph = graph or GraphConnector()
    try:
        event = _event_for(workshop)
        if workshop.external_event_id:
            graph.update_event(workshop.external_event_id, event)
            _log(db, f"graph:{graph.mode}", "update_event", "ok", f"workshop {workshop.id}")
        else:
            workshop.external_event_id = graph.create_event(event)
            _log(db, f"graph:{graph.mode}", "create_event", "ok", f"workshop {workshop.id} -> {workshop.external_event_id}")
    except GraphError as exc:
        _log(db, f"graph:{graph.mode}", "push_event", "error", str(exc))
    notify(db, "workshop.scheduled", {
        "id": workshop.id,
        "title": workshop.title,
        "start": workshop.start.isoformat() if workshop.start else None,
        "room": workshop.room.name if workshop.room else None,
    })


def remove_workshop(db: Session, workshop: Workshop, graph: GraphConnector | None = None) -> None:
    graph = graph or GraphConnector()
    if not workshop.external_event_id:
        return
    try:
        graph.delete_event(workshop.external_event_id)
        _log(db, f"graph:{graph.mode}", "delete_event", "ok", f"workshop {workshop.id}")
        workshop.external_event_id = None
    except GraphError as exc:
        _log(db, f"graph:{graph.mode}", "delete_event", "error", str(exc))
    notify(db, "workshop.cancelled", {"id": workshop.id, "title": workshop.title})


def notify(db: Session, event_type: str, payload: dict, transport: httpx.BaseTransport | None = None) -> bool:
    url = get_settings().notification_webhook_url
    if not url:
        return False
    try:
        with httpx.Client(timeout=10, transport=transport) as client:
            client.post(url, json={"type": event_type, "text": f"LabPilot: {event_type}", "data": payload}).raise_for_status()
        _log(db, "webhook", event_type, "ok")
        return True
    except httpx.HTTPError as exc:
        _log(db, "webhook", event_type, "error", str(exc))
        return False


def import_availability(db: Session, start: datetime, end: datetime, graph: GraphConnector | None = None) -> int:
    """Pull free/busy data for all active users into BusySlot rows (source='graph')."""
    graph = graph or GraphConnector()
    users = list(db.scalars(select(User).where(User.is_active.is_(True))))
    by_email = {u.email: u for u in users}
    try:
        schedule = graph.get_schedule(list(by_email), start, end)
    except GraphError as exc:
        _log(db, f"graph:{graph.mode}", "get_schedule", "error", str(exc))
        db.commit()
        raise
    db.execute(
        delete(BusySlot).where(BusySlot.source == "graph", BusySlot.start < end, BusySlot.end > start)
    )
    count = 0
    for email, ranges in schedule.items():
        user = by_email.get(email)
        if not user:
            continue
        for s, e in ranges:
            db.add(BusySlot(user_id=user.id, start=s, end=e, source="graph"))
            count += 1
    _log(db, f"graph:{graph.mode}", "get_schedule", "ok", f"imported {count} busy slot(s)")
    db.commit()
    return count
