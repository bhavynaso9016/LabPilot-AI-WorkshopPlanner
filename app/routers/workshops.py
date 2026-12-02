from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Participant, Role, User, Workshop
from app.schemas import PlanRequest, ScheduleRequest, SlotSuggestion, WorkshopCreate, WorkshopOut
from app.security import get_current_user, require_roles
from app.services import workshops as ws
from app.services.llm import LLMClient
from app.services.scheduler import find_slots

router = APIRouter(prefix="/api", tags=["workshops"])


def _raise(exc: ws.WorkshopError):
    raise HTTPException(exc.status_code, str(exc)) from exc


def _get(db: Session, workshop_id: int, user: User) -> Workshop:
    w = db.get(Workshop, workshop_id)
    if w is None:
        raise HTTPException(404, "workshop not found")
    visible = user.role == Role.admin or w.organizer_id == user.id or any(p.user_id == user.id for p in w.participants)
    if not visible:
        raise HTTPException(404, "workshop not found")
    return w


@router.get("/workshops", response_model=list[WorkshopOut])
def list_workshops(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = select(Workshop).order_by(Workshop.start.is_(None), Workshop.start, Workshop.id)
    if user.role != Role.admin:
        mine = select(Participant.workshop_id).where(Participant.user_id == user.id)
        q = q.where(or_(Workshop.organizer_id == user.id, Workshop.id.in_(mine)))
    return [ws.to_dict(w) for w in db.scalars(q)]


@router.post("/workshops", response_model=WorkshopOut, status_code=201)
def create(data: WorkshopCreate, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.admin, Role.organizer))):
    try:
        w = ws.create_workshop(db, user, title=data.title, goal=data.goal, duration_minutes=data.duration_minutes,
                               participant_ids=data.participant_ids, llm=LLMClient())
    except ws.WorkshopError as exc:
        _raise(exc)
    return ws.to_dict(w)


@router.get("/workshops/{workshop_id}", response_model=WorkshopOut)
def get_one(workshop_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return ws.to_dict(_get(db, workshop_id, user))


@router.get("/workshops/{workshop_id}/suggestions", response_model=list[SlotSuggestion])
def suggestions(workshop_id: int, earliest: str, latest: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    w = _get(db, workshop_id, user)
    try:
        req = PlanRequest(duration_minutes=w.duration_minutes, earliest=earliest, latest=latest)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    people = sorted({p.user_id for p in w.participants} | {w.organizer_id})
    return find_slots(db, duration_minutes=w.duration_minutes, participant_ids=people, earliest=req.earliest,
                      latest=req.latest, headcount=len(people), exclude_workshop_id=w.id)


@router.post("/workshops/{workshop_id}/schedule", response_model=WorkshopOut)
def schedule(workshop_id: int, data: ScheduleRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    w = _get(db, workshop_id, user)
    try:
        w = ws.schedule_workshop(db, user, w, data.start, data.room_id)
    except ws.WorkshopError as exc:
        _raise(exc)
    return ws.to_dict(w)


@router.post("/workshops/{workshop_id}/cancel", response_model=WorkshopOut)
def cancel(workshop_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    w = _get(db, workshop_id, user)
    try:
        w = ws.cancel_workshop(db, user, w)
    except ws.WorkshopError as exc:
        _raise(exc)
    return ws.to_dict(w)


@router.post("/planner/suggest", response_model=list[SlotSuggestion])
def plan(data: PlanRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    people = sorted(set(data.participant_ids) | {user.id})
    try:
        ws.resolve_users(db, people)
    except ws.WorkshopError as exc:
        _raise(exc)
    return find_slots(db, duration_minutes=data.duration_minutes, participant_ids=people, earliest=data.earliest,
                      latest=data.latest, required_equipment=data.required_equipment,
                      max_suggestions=data.max_suggestions, headcount=len(people))
