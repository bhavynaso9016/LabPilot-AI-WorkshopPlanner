"""Microsoft Graph connector (calendar events + free/busy) with a local mock mode.

Live mode uses the OAuth2 client-credentials flow against Microsoft Entra ID and the
Graph v1.0 calendar endpoints. Mock mode keeps an in-memory calendar so the whole data
flow can be developed and tested without a tenant.
"""

from __future__ import annotations

import itertools
import threading
import time
from datetime import datetime

import httpx

from app.config import Settings, get_settings

GRAPH_BASE = "https://graph.microsoft.com/v1.0"


class GraphError(RuntimeError):
    pass


class MockGraphCalendar:
    """Process-local fake calendar used in mock mode and tests."""

    def __init__(self):
        self._events: dict[str, dict] = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        # email -> list of (start, end) busy ranges
        self.busy: dict[str, list[tuple[datetime, datetime]]] = {}

    def reset(self):
        with self._lock:
            self._events.clear()
            self.busy.clear()

    def create(self, event: dict) -> str:
        with self._lock:
            event_id = f"mock-event-{next(self._ids)}"
            self._events[event_id] = event
            return event_id

    def update(self, event_id: str, event: dict) -> None:
        with self._lock:
            if event_id not in self._events:
                raise GraphError("event not found")
            self._events[event_id] = event

    def delete(self, event_id: str) -> None:
        with self._lock:
            self._events.pop(event_id, None)

    def get(self, event_id: str) -> dict | None:
        return self._events.get(event_id)

    @property
    def events(self) -> dict[str, dict]:
        return dict(self._events)


mock_calendar = MockGraphCalendar()


class GraphConnector:
    def __init__(self, settings: Settings | None = None, transport: httpx.BaseTransport | None = None):
        self.settings = settings or get_settings()
        self._transport = transport
        self._token: str | None = None
        self._token_expiry = 0.0

    @property
    def mode(self) -> str:
        return self.settings.graph_mode

    def health(self) -> tuple[bool, str]:
        if self.mode == "mock":
            return True, f"mock calendar with {len(mock_calendar.events)} event(s)"
        missing = [
            n
            for n in ("graph_tenant_id", "graph_client_id", "graph_client_secret", "graph_calendar_user")
            if not getattr(self.settings, n)
        ]
        if missing:
            return False, "missing configuration: " + ", ".join(missing)
        try:
            self._access_token()
            return True, "token acquired"
        except GraphError as exc:
            return False, str(exc)

    # --- auth -------------------------------------------------------------------
    def _access_token(self) -> str:
        if self._token and time.time() < self._token_expiry - 60:
            return self._token
        url = f"https://login.microsoftonline.com/{self.settings.graph_tenant_id}/oauth2/v2.0/token"
        data = {
            "client_id": self.settings.graph_client_id,
            "client_secret": self.settings.graph_client_secret,
            "scope": "https://graph.microsoft.com/.default",
            "grant_type": "client_credentials",
        }
        try:
            with httpx.Client(timeout=20, transport=self._transport) as client:
                resp = client.post(url, data=data)
                resp.raise_for_status()
                body = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise GraphError(f"token request failed: {exc}") from exc
        self._token = body["access_token"]
        self._token_expiry = time.time() + int(body.get("expires_in", 3600))
        return self._token

    def _request(self, method: str, path: str, json: dict | None = None) -> dict:
        try:
            with httpx.Client(timeout=20, transport=self._transport) as client:
                resp = client.request(
                    method,
                    f"{GRAPH_BASE}{path}",
                    headers={"Authorization": f"Bearer {self._access_token()}"},
                    json=json,
                )
                resp.raise_for_status()
                return resp.json() if resp.content else {}
        except httpx.HTTPError as exc:
            raise GraphError(f"Graph {method} {path} failed: {exc}") from exc

    # --- calendar ----------------------------------------------------------------
    @staticmethod
    def build_event(title: str, body: str, start: datetime, end: datetime, location: str, attendees: list[str]) -> dict:
        return {
            "subject": title,
            "body": {"contentType": "text", "content": body},
            "start": {"dateTime": start.isoformat(), "timeZone": "UTC"},
            "end": {"dateTime": end.isoformat(), "timeZone": "UTC"},
            "location": {"displayName": location},
            "attendees": [{"emailAddress": {"address": a}, "type": "required"} for a in attendees],
        }

    def create_event(self, event: dict) -> str:
        if self.mode == "mock":
            return mock_calendar.create(event)
        user = self.settings.graph_calendar_user
        return self._request("POST", f"/users/{user}/events", event)["id"]

    def update_event(self, event_id: str, event: dict) -> None:
        if self.mode == "mock":
            mock_calendar.update(event_id, event)
            return
        self._request("PATCH", f"/users/{self.settings.graph_calendar_user}/events/{event_id}", event)

    def delete_event(self, event_id: str) -> None:
        if self.mode == "mock":
            mock_calendar.delete(event_id)
            return
        self._request("DELETE", f"/users/{self.settings.graph_calendar_user}/events/{event_id}")

    def get_schedule(self, emails: list[str], start: datetime, end: datetime) -> dict[str, list[tuple[datetime, datetime]]]:
        """Return busy ranges per email address."""
        if self.mode == "mock":
            result: dict[str, list[tuple[datetime, datetime]]] = {}
            for e in emails:
                ranges = [(s, t) for s, t in mock_calendar.busy.get(e, [])]
                # Events created through the connector block their attendees, like in Outlook.
                for ev in mock_calendar.events.values():
                    if any(a["emailAddress"]["address"] == e for a in ev.get("attendees", [])):
                        ranges.append((datetime.fromisoformat(ev["start"]["dateTime"]), datetime.fromisoformat(ev["end"]["dateTime"])))
                result[e] = [(s, t) for s, t in ranges if s < end and t > start]
            return result
        body = {
            "schedules": emails,
            "startTime": {"dateTime": start.isoformat(), "timeZone": "UTC"},
            "endTime": {"dateTime": end.isoformat(), "timeZone": "UTC"},
            "availabilityViewInterval": 30,
        }
        data = self._request("POST", f"/users/{self.settings.graph_calendar_user}/calendar/getSchedule", body)
        result: dict[str, list[tuple[datetime, datetime]]] = {}
        for item in data.get("value", []):
            ranges = []
            for s in item.get("scheduleItems", []):
                if s.get("status") in ("busy", "oof", "tentative"):
                    ranges.append(
                        (
                            datetime.fromisoformat(s["start"]["dateTime"][:19]),
                            datetime.fromisoformat(s["end"]["dateTime"][:19]),
                        )
                    )
            result[item.get("scheduleId", "")] = ranges
        return result
