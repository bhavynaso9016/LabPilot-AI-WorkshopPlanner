"""LabPilot planning agent.

The agent exposes a small set of tools (rooms, people, slot search, workshop creation and
booking). With an LLM configured it runs an OpenAI-style tool-calling loop; without one it
falls back to a deterministic intent parser so the feature stays usable offline and testable.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import Role, Room, User, Workshop, WorkshopStatus
from app.services import workshops as ws
from app.services.llm import LLMClient, LLMError
from app.services.scheduler import find_slots

MAX_STEPS = 6

SYSTEM_PROMPT = (
    "You are LabPilot, an assistant that plans workshops for an AI lab. Use the tools to look up "
    "people and rooms, find free slots, create workshops and book them. Never invent ids: look them "
    "up first. Dates are ISO 8601. Today is {today}. When you are done, answer briefly in the user's "
    "language and mention what you booked or which options you found."
)

TOOL_SPECS = [
    {"type": "function", "function": {"name": "list_rooms", "description": "List rooms with capacity and equipment.", "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "find_people", "description": "Find active users by name or email fragment.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "find_slots", "description": "Find free slots for participants.", "parameters": {"type": "object", "properties": {
        "duration_minutes": {"type": "integer"}, "participant_ids": {"type": "array", "items": {"type": "integer"}},
        "earliest": {"type": "string", "format": "date"}, "latest": {"type": "string", "format": "date"},
        "required_equipment": {"type": "array", "items": {"type": "string"}}}, "required": ["duration_minutes", "earliest", "latest"]}}},
    {"type": "function", "function": {"name": "create_workshop", "description": "Create a draft workshop with a generated agenda.", "parameters": {"type": "object", "properties": {
        "title": {"type": "string"}, "goal": {"type": "string"}, "duration_minutes": {"type": "integer"},
        "participant_ids": {"type": "array", "items": {"type": "integer"}}}, "required": ["title", "duration_minutes"]}}},
    {"type": "function", "function": {"name": "book_workshop", "description": "Book a draft workshop into a slot and room.", "parameters": {"type": "object", "properties": {
        "workshop_id": {"type": "integer"}, "start": {"type": "string", "format": "date-time"}, "room_id": {"type": "integer"}},
        "required": ["workshop_id", "start", "room_id"]}}},
    {"type": "function", "function": {"name": "list_workshops", "description": "List upcoming workshops of the current user.", "parameters": {"type": "object", "properties": {}}}},
]


class PlanningAgent:
    def __init__(self, db: Session, user: User, llm: LLMClient | None = None, today: date | None = None):
        self.db = db
        self.user = user
        self.llm = llm or LLMClient()
        self.today = today or date.today()
        self.steps: list[dict] = []

    # --- tools -------------------------------------------------------------------
    def tool_list_rooms(self) -> list[dict]:
        return [
            {"id": r.id, "name": r.name, "capacity": r.capacity, "equipment": r.equipment, "virtual": r.is_virtual}
            for r in self.db.scalars(select(Room).order_by(Room.name))
        ]

    def tool_find_people(self, query: str) -> list[dict]:
        q = f"%{query.strip().lower()}%"
        rows = self.db.scalars(
            select(User).where(User.is_active.is_(True), or_(User.email.ilike(q), User.full_name.ilike(q))).limit(10)
        )
        return [{"id": u.id, "name": u.full_name, "email": u.email} for u in rows]

    def tool_find_slots(self, duration_minutes: int, earliest: str, latest: str, participant_ids=None, required_equipment=None) -> list[dict]:
        ids = sorted(set((participant_ids or []) + [self.user.id]))
        suggestions = find_slots(
            self.db,
            duration_minutes=int(duration_minutes),
            participant_ids=ids,
            earliest=date.fromisoformat(earliest),
            latest=date.fromisoformat(latest),
            required_equipment=required_equipment or [],
            headcount=len(ids),
        )
        return [
            {"start": s.start.isoformat(), "end": s.end.isoformat(), "room_id": s.room.id, "room": s.room.name, "score": s.score}
            for s in suggestions
        ]

    def tool_create_workshop(self, title: str, duration_minutes: int, goal: str = "", participant_ids=None) -> dict:
        if self.user.role not in (Role.admin, Role.organizer):
            raise ws.WorkshopError("only organizers can create workshops", 403)
        w = ws.create_workshop(
            self.db, self.user, title=title, goal=goal, duration_minutes=int(duration_minutes),
            participant_ids=participant_ids or [], llm=self.llm,
        )
        return {"id": w.id, "title": w.title, "agenda": w.agenda}

    def tool_book_workshop(self, workshop_id: int, start: str, room_id: int) -> dict:
        w = self.db.get(Workshop, int(workshop_id))
        if w is None:
            raise ws.WorkshopError("workshop not found", 404)
        w = ws.schedule_workshop(self.db, self.user, w, datetime.fromisoformat(start), int(room_id))
        return {"id": w.id, "start": w.start.isoformat(), "room": w.room.name, "calendar_event": w.external_event_id}

    def tool_list_workshops(self) -> list[dict]:
        rows = self.db.scalars(
            select(Workshop).where(Workshop.organizer_id == self.user.id, Workshop.status != WorkshopStatus.cancelled).order_by(Workshop.start)
        )
        return [{"id": w.id, "title": w.title, "status": w.status.value, "start": w.start.isoformat() if w.start else None} for w in rows]

    def call_tool(self, name: str, arguments: dict):
        fn = getattr(self, f"tool_{name}", None)
        if fn is None:
            result: object = {"error": f"unknown tool {name}"}
        else:
            try:
                result = fn(**arguments)
            except (ws.WorkshopError, ValueError, TypeError) as exc:
                self.db.rollback()
                result = {"error": str(exc)}
        self.steps.append({"tool": name, "arguments": arguments, "result": result})
        return result

    # --- entry point ---------------------------------------------------------------
    def run(self, message: str) -> dict:
        if self.llm.available:
            try:
                return {"reply": self._run_llm(message), "steps": self.steps, "provider": "openai"}
            except LLMError:
                self.steps.clear()  # fall through to deterministic mode
        return {"reply": self._run_offline(message), "steps": self.steps, "provider": "offline"}

    def _run_llm(self, message: str) -> str:
        messages: list[dict] = [
            {"role": "system", "content": SYSTEM_PROMPT.format(today=self.today.isoformat())},
            {"role": "user", "content": message},
        ]
        for _ in range(MAX_STEPS):
            reply = self.llm.chat(messages, tools=TOOL_SPECS)
            calls = reply.get("tool_calls") or []
            if not calls:
                return reply.get("content") or ""
            messages.append({"role": "assistant", "content": reply.get("content"), "tool_calls": calls})
            for call in calls:
                try:
                    args = json.loads(call["function"].get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                result = self.call_tool(call["function"]["name"], args)
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result, default=str)})
        return "I stopped after the maximum number of planning steps. Please refine the request."

    # --- deterministic fallback -----------------------------------------------------------
    def _parse_duration(self, text: str) -> int:
        if "half day" in text or "half-day" in text:
            return 240
        if m := re.search(r"(\d+(?:\.\d+)?)\s*(h|hr|hrs|hour|hours|stunde|stunden)\b", text):
            return max(30, int(round(float(m.group(1)) * 60 / 30)) * 30)
        if m := re.search(r"(\d+)\s*(m|min|mins|minutes|minuten)\b", text):
            return max(30, int(m.group(1)))
        return 90

    def _parse_window(self, text: str) -> tuple[date, date]:
        dates = [date.fromisoformat(d) for d in re.findall(r"\b(\d{4}-\d{2}-\d{2})\b", text)]
        if dates:
            return min(dates), max(dates) if len(dates) > 1 else min(dates) + timedelta(days=4)
        if "tomorrow" in text or "morgen" in text:
            d = self.today + timedelta(days=1)
            return d, d
        if "next week" in text or "nächste woche" in text:
            monday = self.today + timedelta(days=7 - self.today.weekday())
            return monday, monday + timedelta(days=4)
        return self.today + timedelta(days=1), self.today + timedelta(days=14)

    def _parse_title(self, message: str) -> str:
        if m := re.search(r"[\"“'](.{3,120}?)[\"”']", message):
            return m.group(1).strip()
        if m := re.search(r"\b(?:on|about|zum thema|über)\s+([\w\s\-&/]{3,80}?)(?:\s+(?:with|for|next|tomorrow|in|on|mit|für)\b|[.,!?]|$)", message, re.I):
            return m.group(1).strip().title()
        return "AI Lab Workshop"

    def _parse_people(self, message: str) -> list[int]:
        ids = set()
        for email in re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", message):
            for p in self.tool_find_people(email):
                ids.add(p["id"])
        lowered = message.lower()
        for u in self.db.scalars(select(User).where(User.is_active.is_(True))):
            first = u.full_name.split()[0].lower()
            if u.id != self.user.id and (u.full_name.lower() in lowered or re.search(rf"\b{re.escape(first)}\b", lowered)):
                ids.add(u.id)
        return sorted(ids)

    def _run_offline(self, message: str) -> str:
        text = message.lower()
        if re.search(r"\b(rooms?|räume?)\b", text) and not re.search(r"\b(plan|schedule|organi[sz]e|book)\b", text):
            rooms = self.call_tool("list_rooms", {})
            return "Available rooms: " + "; ".join(f"{r['name']} ({r['capacity']} seats)" for r in rooms)
        if re.search(r"\b(my workshops|upcoming|list workshops|meine workshops)\b", text):
            items = self.call_tool("list_workshops", {})
            if not items:
                return "You have no upcoming workshops."
            return "Your workshops: " + "; ".join(f"#{w['id']} {w['title']} ({w['status']}, {w['start'] or 'not scheduled'})" for w in items)
        if not re.search(r"\b(plan|schedule|organi[sz]e|book|set up|planen|organisieren)\b", text):
            return (
                "I can plan workshops for you. Try: 'Plan a 2 hour workshop on \"RAG for engineers\" with Anna and "
                "Jonas next week, we need a projector'. I can also list rooms or your workshops."
            )
        duration = self._parse_duration(text)
        earliest, latest = self._parse_window(text)
        people = self._parse_people(message)
        equipment = [e for e in ("projector", "whiteboard", "gpu", "camera") if e in text]
        slots = self.call_tool("find_slots", {
            "duration_minutes": duration, "earliest": earliest.isoformat(), "latest": latest.isoformat(),
            "participant_ids": people, "required_equipment": equipment,
        })
        if isinstance(slots, dict) or not slots:
            return f"I could not find a free {duration}-minute slot between {earliest} and {latest} for everyone. Try a wider window."
        title = self._parse_title(message)
        created = self.call_tool("create_workshop", {
            "title": title, "goal": message.strip()[:500], "duration_minutes": duration, "participant_ids": people,
        })
        if "error" in created:
            return f"I found free slots but could not create the workshop: {created['error']}"
        best = slots[0]
        booked = self.call_tool("book_workshop", {"workshop_id": created["id"], "start": best["start"], "room_id": best["room_id"]})
        if "error" in booked:
            return f"Workshop #{created['id']} was created as a draft, but booking failed: {booked['error']}"
        alternatives = ", ".join(s["start"].replace("T", " ")[:16] for s in slots[1:3])
        return (
            f"Booked '{title}' (#{created['id']}) on {best['start'].replace('T', ' ')[:16]} in {best['room']} "
            f"for {duration} minutes with {len(people)} participant(s) plus you. "
            f"The agenda has {len(created['agenda'])} items and a calendar invite was created."
            + (f" Alternatives were: {alternatives}." if alternatives else "")
        )
