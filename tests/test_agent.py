import json

import httpx

from app.config import Settings
from app.models import User, Workshop, WorkshopStatus
from app.services.agent import PlanningAgent
from app.services.llm import LLMClient
from tests.conftest import login, next_monday


def test_offline_agent_plans_and_books(client, seeded):
    h = login(client, "org@lab.test")
    r = client.post("/api/agent/chat", headers=h, json={
        "message": 'Please plan a 2 hour workshop on "LLM agents deep dive" with Anna and Jonas next week, we need a projector'})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["provider"] == "offline"
    assert [s["tool"] for s in body["steps"]] == ["find_slots", "create_workshop", "book_workshop"]
    assert "Booked 'LLM agents deep dive'" in body["reply"]
    ws = client.get("/api/workshops", headers=h).json()
    assert ws[0]["status"] == "scheduled" and ws[0]["duration_minutes"] == 120
    assert ws[0]["room"]["name"] == "Innovation Space"
    assert set(ws[0]["participant_ids"]) == {seeded["anna"], seeded["jonas"]}


def test_offline_agent_lists_rooms_and_help(client, seeded):
    h = login(client, "anna@lab.test")
    assert "Innovation Space" in client.post("/api/agent/chat", headers=h, json={"message": "which rooms exist?"}).json()["reply"]
    assert "I can plan workshops" in client.post("/api/agent/chat", headers=h, json={"message": "hello"}).json()["reply"]


def test_member_agent_cannot_create(client, seeded):
    h = login(client, "anna@lab.test")
    reply = client.post("/api/agent/chat", headers=h, json={"message": "plan a 1 hour workshop on testing tomorrow"}).json()["reply"]
    assert "only organizers" in reply or "could not find" in reply


def test_agent_input_validation(client, seeded):
    h = login(client, "org@lab.test")
    assert client.post("/api/agent/chat", headers=h, json={"message": ""}).status_code == 422


def test_llm_tool_calling_loop_with_mocked_api(db, seeded):
    """Simulates an OpenAI-compatible API that calls tools and then answers."""
    monday = next_monday()
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls["n"] += 1
        assert request.headers["Authorization"] == "Bearer sk-test"
        if "tools" not in payload:  # agenda refinement request -> invalid JSON, must fall back to template
            return httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]})
        tool_msgs = [m for m in payload["messages"] if m["role"] == "tool"]
        if not tool_msgs:
            msg = {"content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {
                "name": "find_slots", "arguments": json.dumps({"duration_minutes": 60, "earliest": monday.isoformat(), "latest": monday.isoformat()})}}]}
        elif len(tool_msgs) == 1:
            slot = json.loads(tool_msgs[0]["content"])[0]
            msg = {"content": None, "tool_calls": [
                {"id": "c2", "type": "function", "function": {"name": "create_workshop", "arguments": json.dumps({"title": "Agent sync", "duration_minutes": 60})}},
            ]}
            handler.slot = slot
        elif len(tool_msgs) == 2:
            created = json.loads(tool_msgs[1]["content"])
            msg = {"content": None, "tool_calls": [{"id": "c3", "type": "function", "function": {"name": "book_workshop", "arguments": json.dumps(
                {"workshop_id": created["id"], "start": handler.slot["start"], "room_id": handler.slot["room_id"]})}}]}
        else:
            msg = {"content": "Booked Agent sync."}
        return httpx.Response(200, json={"choices": [{"message": msg}]})

    settings = Settings(llm_provider="openai", openai_api_key="sk-test", database_url="sqlite://")
    llm = LLMClient(settings, transport=httpx.MockTransport(handler))
    user = db.get(User, seeded["org"])
    result = PlanningAgent(db, user, llm=llm).run("book a 1h sync next monday")
    assert result["provider"] == "openai" and result["reply"] == "Booked Agent sync."
    assert [s["tool"] for s in result["steps"]] == ["find_slots", "create_workshop", "book_workshop"]
    w = db.query(Workshop).one()
    assert w.status == WorkshopStatus.scheduled and sum(i["minutes"] for i in w.agenda) == 60


def test_llm_failure_falls_back_to_offline(db, seeded):
    transport = httpx.MockTransport(lambda r: httpx.Response(500, json={"error": "down"}))
    llm = LLMClient(Settings(llm_provider="openai", openai_api_key="sk-test"), transport=transport)
    result = PlanningAgent(db, db.get(User, seeded["org"]), llm=llm).run("show rooms")
    assert result["provider"] == "offline" and "Focus Room" in result["reply"]
