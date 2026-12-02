"""Pydantic request/response schemas with input validation."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.models import Role, WorkshopStatus


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- identity -----------------------------------------------------------------
class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    role: Role = Role.member


class UserOut(ORM):
    id: int
    email: str
    full_name: str
    role: Role
    is_active: bool


class UserUpdate(BaseModel):
    role: Role | None = None
    is_active: bool | None = None


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# --- rooms / availability -------------------------------------------------------
class RoomCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    capacity: int = Field(ge=1, le=1000)
    equipment: list[str] = Field(default_factory=list)
    is_virtual: bool = False


class RoomOut(ORM):
    id: int
    name: str
    capacity: int
    equipment: list[str]
    is_virtual: bool


class BusySlotCreate(BaseModel):
    start: datetime
    end: datetime

    @model_validator(mode="after")
    def check_range(self):
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class BusySlotOut(ORM):
    id: int
    user_id: int
    start: datetime
    end: datetime
    source: str


# --- workshops ------------------------------------------------------------------
class AgendaItem(BaseModel):
    title: str
    minutes: int = Field(ge=5)
    description: str = ""


class WorkshopCreate(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    goal: str = Field(default="", max_length=2000)
    duration_minutes: int = Field(ge=30, le=480)
    participant_ids: list[int] = Field(default_factory=list, max_length=200)
    required_equipment: list[str] = Field(default_factory=list)

    @field_validator("title")
    @classmethod
    def strip_title(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 3:
            raise ValueError("title must contain at least 3 non-blank characters")
        return v


class WorkshopOut(ORM):
    id: int
    title: str
    goal: str
    duration_minutes: int
    start: datetime | None
    end: datetime | None
    status: WorkshopStatus
    room: RoomOut | None
    organizer_id: int
    agenda: list[AgendaItem]
    external_event_id: str | None
    participant_ids: list[int]


# --- planner --------------------------------------------------------------------
class PlanRequest(BaseModel):
    duration_minutes: int = Field(ge=30, le=480)
    participant_ids: list[int] = Field(default_factory=list)
    earliest: date
    latest: date
    required_equipment: list[str] = Field(default_factory=list)
    max_suggestions: int = Field(default=5, ge=1, le=20)

    @model_validator(mode="after")
    def check_window(self):
        if self.latest < self.earliest:
            raise ValueError("latest must not be before earliest")
        if (self.latest - self.earliest).days > 60:
            raise ValueError("planning window is limited to 60 days")
        return self


class SlotSuggestion(BaseModel):
    start: datetime
    end: datetime
    room: RoomOut
    score: float
    reasons: list[str]


class ScheduleRequest(BaseModel):
    start: datetime
    room_id: int


# --- agent ----------------------------------------------------------------------
class AgentMessage(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class AgentStep(BaseModel):
    tool: str
    arguments: dict
    result: dict | list | str | None


class AgentReply(BaseModel):
    reply: str
    steps: list[AgentStep]
    provider: str


# --- integrations ---------------------------------------------------------------
class SyncLogOut(ORM):
    id: int
    connector: str
    action: str
    status: str
    detail: str
    created_at: datetime


class IntegrationStatus(BaseModel):
    name: str
    mode: str
    healthy: bool
    detail: str
