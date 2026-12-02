"""Workshop use cases shared by the REST API and the AI agent."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Participant, Role, Room, User, Workshop, WorkshopStatus
from app.services import sync
from app.services.agenda import generate_agenda
from app.services.llm import LLMClient
from app.services.scheduler import find_slots


class WorkshopError(ValueError):
    """Business-rule violation (mapped to HTTP 400/409 by the API)."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def to_dict(w: Workshop) -> dict:
    return {
        "id": w.id,
        "title": w.title,
        "goal": w.goal,
        "duration_minutes": w.duration_minutes,
        "start": w.start,
        "end": w.end,
        "status": w.status,
        "room": w.room,
        "organizer_id": w.organizer_id,
        "agenda": w.agenda or [],
        "external_event_id": w.external_event_id,
        "participant_ids": sorted(p.user_id for p in w.participants),
    }


def resolve_users(db: Session, ids: list[int]) -> list[User]:
    ids = sorted(set(ids))
    if not ids:
        return []
    users = list(db.scalars(select(User).where(User.id.in_(ids), User.is_active.is_(True))))
    missing = set(ids) - {u.id for u in users}
    if missing:
        raise WorkshopError(f"unknown or inactive participant id(s): {sorted(missing)}")
    return users


def create_workshop(
    db: Session,
    organizer: User,
    *,
    title: str,
    goal: str,
    duration_minutes: int,
    participant_ids: list[int],
    llm: LLMClient | None = None,
) -> Workshop:
    users = resolve_users(db, participant_ids)
    w = Workshop(
        title=title,
        goal=goal,
        duration_minutes=duration_minutes,
        organizer_id=organizer.id,
        agenda=generate_agenda(title, goal, duration_minutes, llm),
    )
    w.participants = [Participant(user_id=u.id) for u in users]
    db.add(w)
    db.commit()
    db.refresh(w)
    return w


def check_can_edit(user: User, w: Workshop) -> None:
    if user.role != Role.admin and w.organizer_id != user.id:
        raise WorkshopError("only the organizer or an admin can change this workshop", 403)


def schedule_workshop(db: Session, user: User, w: Workshop, start: datetime, room_id: int) -> Workshop:
    check_can_edit(user, w)
    if w.status == WorkshopStatus.cancelled:
        raise WorkshopError("cancelled workshops cannot be scheduled", 409)
    room = db.get(Room, room_id)
    if room is None:
        raise WorkshopError("room not found", 404)
    start = start.replace(tzinfo=None, second=0, microsecond=0)
    end = start + timedelta(minutes=w.duration_minutes)
    people = [p.user_id for p in w.participants] + [w.organizer_id]
    # Re-validate the exact slot against current data (prevents double booking races in the UI).
    ok = find_slots(
        db,
        duration_minutes=w.duration_minutes,
        participant_ids=people,
        earliest=start.date(),
        latest=start.date(),
        max_suggestions=1000,
        headcount=len(set(people)),
        exclude_workshop_id=w.id,
    )
    if not any(s.start == start for s in ok):
        raise WorkshopError("slot is outside working hours or conflicts with existing bookings", 409)
    if room.capacity < len(set(people)):
        raise WorkshopError("room capacity too small for participants", 409)
    from app.services.scheduler import _overlaps, _room_bookings

    for b0, b1 in _room_bookings(db, start, end).get(room.id, []):
        if (b0, b1) != (w.start, w.end) and _overlaps(start, end, b0, b1):
            raise WorkshopError("room is already booked in this slot", 409)
    w.start, w.end, w.room_id, w.status = start, end, room.id, WorkshopStatus.scheduled
    db.flush()
    db.refresh(w)
    sync.push_workshop(db, w)
    db.commit()
    db.refresh(w)
    return w


def cancel_workshop(db: Session, user: User, w: Workshop) -> Workshop:
    check_can_edit(user, w)
    sync.remove_workshop(db, w)
    w.status = WorkshopStatus.cancelled
    db.commit()
    db.refresh(w)
    return w
