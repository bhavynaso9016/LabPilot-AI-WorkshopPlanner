"""Constraint-based workshop slot finder.

Given a duration, participants, a date window and required equipment, the scheduler
enumerates candidate slots on working days, removes those that clash with participants'
busy slots, existing workshops or room bookings, and ranks the rest with a transparent
score (earlier dates, morning slots, a well-sized room and spare buffer time score higher).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import BusySlot, Participant, Room, Workshop, WorkshopStatus

SLOT_STEP_MINUTES = 30


@dataclass
class Suggestion:
    start: datetime
    end: datetime
    room: Room
    score: float
    reasons: list[str] = field(default_factory=list)


def _overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def _working_days(earliest: date, latest: date):
    day = earliest
    while day <= latest:
        if day.weekday() < 5:
            yield day
        day += timedelta(days=1)


def _busy_by_user(db: Session, user_ids: list[int], lo: datetime, hi: datetime) -> list[tuple[datetime, datetime]]:
    if not user_ids:
        return []
    busy: list[tuple[datetime, datetime]] = []
    rows = db.scalars(
        select(BusySlot).where(BusySlot.user_id.in_(user_ids), BusySlot.start < hi, BusySlot.end > lo)
    )
    busy.extend((r.start, r.end) for r in rows)
    # Participants (or organisers) of already scheduled workshops are busy too.
    # Select ids first: DISTINCT over whole rows fails on PostgreSQL JSON columns.
    involved = select(Participant.workshop_id).where(Participant.user_id.in_(user_ids))
    ws_rows = db.scalars(
        select(Workshop).where(
            Workshop.status == WorkshopStatus.scheduled,
            Workshop.start < hi,
            Workshop.end > lo,
            Workshop.id.in_(involved) | Workshop.organizer_id.in_(user_ids),
        )
    )
    busy.extend((w.start, w.end) for w in ws_rows)
    return busy


def _room_bookings(db: Session, lo: datetime, hi: datetime) -> dict[int, list[tuple[datetime, datetime]]]:
    bookings: dict[int, list[tuple[datetime, datetime]]] = {}
    for w in db.scalars(
        select(Workshop).where(
            Workshop.status == WorkshopStatus.scheduled,
            Workshop.room_id.is_not(None),
            Workshop.start < hi,
            Workshop.end > lo,
        )
    ):
        bookings.setdefault(w.room_id, []).append((w.start, w.end))
    return bookings


def find_slots(
    db: Session,
    *,
    duration_minutes: int,
    participant_ids: list[int],
    earliest: date,
    latest: date,
    required_equipment: list[str] | None = None,
    max_suggestions: int = 5,
    headcount: int | None = None,
    exclude_workshop_id: int | None = None,
    now: datetime | None = None,
) -> list[Suggestion]:
    settings = get_settings()
    required = {e.strip().lower() for e in (required_equipment or []) if e.strip()}
    people = headcount if headcount is not None else max(len(participant_ids), 1)

    rooms = [
        r
        for r in db.scalars(select(Room).order_by(Room.capacity))
        if r.capacity >= people and required.issubset({e.lower() for e in (r.equipment or [])})
    ]
    if not rooms:
        return []

    lo = datetime.combine(earliest, time.min)
    hi = datetime.combine(latest, time.max)
    busy = _busy_by_user(db, participant_ids, lo, hi)
    bookings = _room_bookings(db, lo, hi)
    if exclude_workshop_id is not None:
        own = db.get(Workshop, exclude_workshop_id)
        if own and own.start:
            busy = [b for b in busy if b != (own.start, own.end)]
            for key in bookings:
                bookings[key] = [b for b in bookings[key] if b != (own.start, own.end)]

    duration = timedelta(minutes=duration_minutes)
    not_before = now or datetime.now()
    window_days = max((latest - earliest).days, 1)
    suggestions: list[Suggestion] = []

    for day in _working_days(earliest, latest):
        day_start = datetime.combine(day, time(settings.workday_start_hour))
        day_end = datetime.combine(day, time(settings.workday_end_hour))
        cursor = day_start
        while cursor + duration <= day_end:
            end = cursor + duration
            if cursor < not_before:
                cursor += timedelta(minutes=SLOT_STEP_MINUTES)
                continue
            if not any(_overlaps(cursor, end, b0, b1) for b0, b1 in busy):
                for room in rooms:
                    if any(_overlaps(cursor, end, b0, b1) for b0, b1 in bookings.get(room.id, [])):
                        continue
                    reasons = ["all participants available"]
                    score = 100.0
                    score -= 25.0 * (day - earliest).days / window_days
                    if cursor.hour < 12:
                        score += 5
                        reasons.append("morning slot (higher focus)")
                    fit = people / room.capacity
                    score += 10 * fit
                    if fit >= 0.5:
                        reasons.append(f"room size fits group ({people}/{room.capacity})")
                    buffer_ok = not any(
                        _overlaps(end, end + timedelta(minutes=15), b0, b1) for b0, b1 in busy
                    )
                    if buffer_ok:
                        score += 3
                        reasons.append("15 min buffer afterwards")
                    if required:
                        reasons.append("required equipment present")
                    suggestions.append(Suggestion(cursor, end, room, round(score, 2), reasons))
                    break  # best-fitting (smallest suitable) free room for this slot
            cursor += timedelta(minutes=SLOT_STEP_MINUTES)

    suggestions.sort(key=lambda s: (-s.score, s.start))
    # Prefer variety: at most two suggestions per day.
    picked: list[Suggestion] = []
    per_day: dict[date, int] = {}
    for s in suggestions:
        if per_day.get(s.start.date(), 0) >= 2:
            continue
        picked.append(s)
        per_day[s.start.date()] = per_day.get(s.start.date(), 0) + 1
        if len(picked) >= max_suggestions:
            break
    return picked
