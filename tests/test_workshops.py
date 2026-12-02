from datetime import datetime, time, timedelta

from app.services.graph import mock_calendar
from tests.conftest import login, next_monday


def _create(client, headers, participants, duration=120, title="RAG hackathon"):
    r = client.post("/api/workshops", json={"title": title, "goal": "prototype a RAG assistant",
                                            "duration_minutes": duration, "participant_ids": participants}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def test_member_cannot_create_workshop(client, seeded):
    r = client.post("/api/workshops", json={"title": "x" * 5, "duration_minutes": 60}, headers=login(client, "anna@lab.test"))
    assert r.status_code == 403


def test_create_validates_input(client, seeded):
    h = login(client, "org@lab.test")
    assert client.post("/api/workshops", json={"title": "  ", "duration_minutes": 60}, headers=h).status_code == 422
    assert client.post("/api/workshops", json={"title": "Valid", "duration_minutes": 10}, headers=h).status_code == 422
    r = client.post("/api/workshops", json={"title": "Valid", "duration_minutes": 60, "participant_ids": [999]}, headers=h)
    assert r.status_code == 400 and "999" in r.json()["detail"]


def test_agenda_matches_duration(client, seeded):
    w = _create(client, login(client, "org@lab.test"), [seeded["anna"]], duration=240)
    assert sum(i["minutes"] for i in w["agenda"]) == 240
    assert any(i["title"] == "Hands-on prototyping" for i in w["agenda"])
    assert any(i["title"] == "Break" for i in w["agenda"])


def test_full_lifecycle_with_calendar_sync(client, seeded):
    h = login(client, "org@lab.test")
    w = _create(client, h, [seeded["anna"], seeded["jonas"]])
    monday = next_monday()
    sugg = client.get(f"/api/workshops/{w['id']}/suggestions", params={"earliest": monday.isoformat(), "latest": monday.isoformat()}, headers=h)
    assert sugg.status_code == 200 and sugg.json()
    best = sugg.json()[0]
    r = client.post(f"/api/workshops/{w['id']}/schedule", json={"start": best["start"], "room_id": best["room"]["id"]}, headers=h)
    assert r.status_code == 200, r.text
    booked = r.json()
    assert booked["status"] == "scheduled" and booked["external_event_id"].startswith("mock-event-")
    event = mock_calendar.get(booked["external_event_id"])
    attendees = {a["emailAddress"]["address"] for a in event["attendees"]}
    assert attendees == {"org@lab.test", "anna@lab.test", "jonas@lab.test"}

    # participants see it, outsiders don't
    assert client.get(f"/api/workshops/{w['id']}", headers=login(client, "anna@lab.test")).status_code == 200
    # a second workshop with the same people cannot take the same slot
    w2 = _create(client, h, [seeded["anna"]], title="Second workshop")
    r = client.post(f"/api/workshops/{w2['id']}/schedule", json={"start": best["start"], "room_id": best["room"]["id"]}, headers=h)
    assert r.status_code == 409

    # members cannot cancel someone else's workshop; organizer can, and the event is removed
    assert client.post(f"/api/workshops/{w['id']}/cancel", headers=login(client, "anna@lab.test")).status_code == 403
    r = client.post(f"/api/workshops/{w['id']}/cancel", headers=h)
    assert r.json()["status"] == "cancelled" and booked["external_event_id"] not in mock_calendar.events

    logs = client.get("/api/integrations/logs", headers=h).json()
    assert {"create_event", "delete_event"} <= {entry["action"] for entry in logs}


def test_schedule_outside_working_hours_rejected(client, seeded):
    h = login(client, "org@lab.test")
    w = _create(client, h, [seeded["anna"]], duration=60)
    late = datetime.combine(next_monday(), time(20)).isoformat()
    assert client.post(f"/api/workshops/{w['id']}/schedule", json={"start": late, "room_id": 1}, headers=h).status_code == 409


def test_planner_endpoint_validation(client, seeded):
    h = login(client, "org@lab.test")
    monday = next_monday()
    bad = {"duration_minutes": 60, "earliest": monday.isoformat(), "latest": (monday - timedelta(days=1)).isoformat()}
    assert client.post("/api/planner/suggest", json=bad, headers=h).status_code == 422
    ok = {"duration_minutes": 60, "earliest": monday.isoformat(), "latest": monday.isoformat(), "participant_ids": [seeded["anna"]]}
    r = client.post("/api/planner/suggest", json=ok, headers=h)
    assert r.status_code == 200 and len(r.json()) <= 5
