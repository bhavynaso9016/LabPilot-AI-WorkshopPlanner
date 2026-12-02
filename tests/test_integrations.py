from datetime import datetime, time, timedelta

import httpx

from app.config import Settings
from app.models import BusySlot
from app.services.graph import GraphConnector, mock_calendar
from app.services.sync import import_availability, notify
from tests.conftest import login, next_monday


def test_integration_status(client, seeded):
    items = client.get("/api/integrations", headers=login(client, "admin@lab.test")).json()
    names = {i["name"]: i for i in items}
    assert names["Microsoft Graph (calendar)"]["healthy"] is True
    assert names["LLM provider"]["mode"] == "offline"


def test_import_availability_from_mock_graph(client, db, seeded):
    monday = next_monday()
    mock_calendar.busy["jonas@lab.test"] = [(datetime.combine(monday, time(9)), datetime.combine(monday, time(11)))]
    start = datetime.combine(monday - timedelta(days=1), time.min)
    assert import_availability(db, start, start + timedelta(days=3)) == 1
    # re-import replaces instead of duplicating
    assert import_availability(db, start, start + timedelta(days=3)) == 1
    assert db.query(BusySlot).filter_by(source="graph").count() == 1
    r = client.post("/api/integrations/graph/import-availability?days=0", headers=login(client, "admin@lab.test"))
    assert r.status_code == 422


def test_live_graph_connector_against_mocked_endpoints():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if "oauth2/v2.0/token" in request.url.path:
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        assert request.headers["Authorization"] == "Bearer tok"
        if request.url.path.endswith("/events"):
            return httpx.Response(201, json={"id": "AAMk-123"})
        if request.url.path.endswith("/getSchedule"):
            return httpx.Response(200, json={"value": [{"scheduleId": "a@x.test", "scheduleItems": [
                {"status": "busy", "start": {"dateTime": "2030-01-07T09:00:00.0000000"}, "end": {"dateTime": "2030-01-07T10:00:00.0000000"}},
                {"status": "free", "start": {"dateTime": "2030-01-07T11:00:00.0000000"}, "end": {"dateTime": "2030-01-07T12:00:00.0000000"}}]}]})
        return httpx.Response(404)

    s = Settings(graph_mode="live", graph_tenant_id="t", graph_client_id="c", graph_client_secret="s", graph_calendar_user="lab@x.test")
    g = GraphConnector(s, transport=httpx.MockTransport(handler))
    event = GraphConnector.build_event("T", "B", datetime(2030, 1, 7, 9), datetime(2030, 1, 7, 10), "Room", ["a@x.test"])
    assert g.create_event(event) == "AAMk-123"
    busy = g.get_schedule(["a@x.test"], datetime(2030, 1, 7), datetime(2030, 1, 8))
    assert busy == {"a@x.test": [(datetime(2030, 1, 7, 9), datetime(2030, 1, 7, 10))]}
    assert sum(1 for m, p in seen if "token" in p) == 1  # token is cached


def test_live_graph_health_reports_missing_config():
    ok, detail = GraphConnector(Settings(graph_mode="live")).health()
    assert ok is False and "graph_tenant_id" in detail


def test_webhook_notification(db, monkeypatch):
    received = []
    transport = httpx.MockTransport(lambda r: received.append(r) or httpx.Response(200))
    from app import config
    monkeypatch.setattr(config.get_settings(), "notification_webhook_url", "https://hooks.example.test/x")
    assert notify(db, "workshop.scheduled", {"id": 1}, transport=transport) is True
    assert received and received[0].url.host == "hooks.example.test"
    failing = httpx.MockTransport(lambda r: httpx.Response(500))
    assert notify(db, "workshop.scheduled", {"id": 1}, transport=failing) is False


def test_health_endpoint(client):
    assert client.get("/health").json()["database"] is True
