"""Agenda generation: rule-based templates, optionally refined by an LLM."""

from __future__ import annotations

import json
import logging

from app.services.llm import LLMClient, LLMError

log = logging.getLogger(__name__)

KEYWORD_BLOCKS = [
    (("hackathon", "prototype", "prototyping", "build"), [("Problem framing", 0.15), ("Hands-on prototyping", 0.55), ("Demo & feedback", 0.2)]),
    (("ideation", "brainstorm", "innovation", "ideas"), [("Problem framing", 0.15), ("Idea generation", 0.35), ("Clustering & voting", 0.2), ("Concept sketches", 0.2)]),
    (("training", "onboarding", "introduction", "learn", "tutorial"), [("Concepts walkthrough", 0.35), ("Guided exercise", 0.35), ("Q&A", 0.2)]),
    (("retro", "retrospective", "review", "lessons"), [("What went well", 0.25), ("What to improve", 0.3), ("Action items", 0.35)]),
]
DEFAULT_BLOCKS = [("Context & objectives", 0.2), ("Working session", 0.5), ("Synthesis", 0.2)]


def _round5(x: float) -> int:
    return max(5, int(round(x / 5.0)) * 5)


def template_agenda(title: str, goal: str, duration_minutes: int) -> list[dict]:
    text = f"{title} {goal}".lower()
    blocks = DEFAULT_BLOCKS
    for keywords, candidate in KEYWORD_BLOCKS:
        if any(k in text for k in keywords):
            blocks = candidate
            break
    opening = 10 if duration_minutes >= 60 else 5
    closing = 10 if duration_minutes >= 60 else 5
    body = duration_minutes - opening - closing
    weight_total = sum(w for _, w in blocks)
    items = [{"title": "Welcome & goals", "minutes": opening, "description": goal[:200] if goal else ""}]
    allocated = 0
    for i, (name, weight) in enumerate(blocks):
        minutes = body - allocated if i == len(blocks) - 1 else _round5(body * weight / weight_total)
        allocated += minutes
        items.append({"title": name, "minutes": minutes, "description": ""})
    if duration_minutes >= 180:
        # Insert a break roughly in the middle.
        mid = len(items) // 2
        items.insert(mid, {"title": "Break", "minutes": 15, "description": ""})
        items[-1]["minutes"] = max(5, items[-1]["minutes"] - 15)
    items.append({"title": "Wrap-up & next steps", "minutes": closing, "description": ""})
    return items


def validate_agenda(items: list[dict], duration_minutes: int) -> list[dict]:
    cleaned = []
    for item in items:
        title = str(item.get("title", "")).strip()[:120]
        minutes = int(item.get("minutes", 0))
        if not title or minutes < 5:
            raise ValueError("invalid agenda item")
        cleaned.append({"title": title, "minutes": minutes, "description": str(item.get("description", ""))[:500]})
    if not cleaned or sum(i["minutes"] for i in cleaned) != duration_minutes:
        raise ValueError("agenda does not add up to the workshop duration")
    return cleaned


def generate_agenda(title: str, goal: str, duration_minutes: int, llm: LLMClient | None = None) -> list[dict]:
    """Return an agenda whose items always add up to the workshop duration."""
    base = template_agenda(title, goal, duration_minutes)
    if llm is None or not llm.available:
        return base
    prompt = (
        "Improve this workshop agenda. Keep the total minutes exactly "
        f"{duration_minutes}. Answer with JSON only: a list of objects with keys title, minutes, description.\n"
        f"Title: {title}\nGoal: {goal}\nDraft: {json.dumps(base)}"
    )
    try:
        raw = llm.complete([{"role": "user", "content": prompt}])
        content = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
        return validate_agenda(json.loads(content), duration_minutes)
    except (LLMError, ValueError, TypeError, json.JSONDecodeError) as exc:
        log.warning("LLM agenda refinement failed, using template: %s", exc)
        return base
