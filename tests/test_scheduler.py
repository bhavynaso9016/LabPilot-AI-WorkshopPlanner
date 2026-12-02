from datetime import datetime, time, timedelta

from app.models import BusySlot
from app.services.scheduler import find_slots
from tests.conftest import next_monday


def test_slots_respect_busy_times_and_working_hours(db, seeded):
    monday = next_monday()
    db.add(BusySlot(user_id=seeded["anna"], start=datetime.combine(monday, time(9)), end=datetime.combine(monday, time(12))))
    db.commit()
    slots = find_slots(db, duration_minutes=60, participant_ids=[seeded["anna"], seeded["jonas"]],
                       earliest=monday, latest=monday, max_suggestions=50)
    assert slots
    for s in slots:
        assert s.start >= datetime.combine(monday, time(12))
        assert s.end <= datetime.combine(monday, time(17))


def test_weekends_are_skipped(db, seeded):
    saturday = next_monday() - timedelta(days=2)
    assert find_slots(db, duration_minutes=60, participant_ids=[seeded["anna"]], earliest=saturday,
                      latest=saturday + timedelta(days=1)) == []


def test_room_capacity_and_equipment_filtering(db, seeded):
    monday = next_monday()
    slots = find_slots(db, duration_minutes=60, participant_ids=[seeded["anna"]], earliest=monday, latest=monday,
                       required_equipment=["projector"])
    assert slots and all(s.room.name == "Innovation Space" for s in slots)
    assert find_slots(db, duration_minutes=60, participant_ids=[], earliest=monday, latest=monday, headcount=50) == []


def test_ranking_prefers_earlier_and_morning(db, seeded):
    monday = next_monday()
    slots = find_slots(db, duration_minutes=90, participant_ids=[seeded["anna"]], earliest=monday, latest=monday + timedelta(days=4))
    assert slots[0].start.date() == monday and slots[0].start.hour < 12
    assert slots == sorted(slots, key=lambda s: (-s.score, s.start))


def test_past_slots_are_never_suggested(db, seeded):
    monday = next_monday()
    now = datetime.combine(monday, time(13, 10))
    slots = find_slots(db, duration_minutes=60, participant_ids=[seeded["anna"]], earliest=monday, latest=monday, max_suggestions=50, now=now)
    assert slots and all(s.start >= now for s in slots)
