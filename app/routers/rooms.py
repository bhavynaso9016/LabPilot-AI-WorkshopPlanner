from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import BusySlot, Role, Room, User
from app.schemas import BusySlotCreate, BusySlotOut, RoomCreate, RoomOut
from app.security import get_current_user, require_roles

router = APIRouter(prefix="/api", tags=["resources"])


@router.get("/rooms", response_model=list[RoomOut])
def list_rooms(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return list(db.scalars(select(Room).order_by(Room.name)))


@router.post("/rooms", response_model=RoomOut, status_code=201)
def create_room(data: RoomCreate, db: Session = Depends(get_db), _: User = Depends(require_roles(Role.admin))):
    if db.scalar(select(Room).where(Room.name == data.name)):
        raise HTTPException(409, "room name already exists")
    room = Room(**data.model_dump())
    db.add(room)
    db.commit()
    db.refresh(room)
    return room


@router.get("/me/busy", response_model=list[BusySlotOut])
def my_busy(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return list(db.scalars(select(BusySlot).where(BusySlot.user_id == user.id).order_by(BusySlot.start)))


@router.post("/me/busy", response_model=BusySlotOut, status_code=201)
def add_busy(data: BusySlotCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    slot = BusySlot(user_id=user.id, start=data.start.replace(tzinfo=None), end=data.end.replace(tzinfo=None))
    db.add(slot)
    db.commit()
    db.refresh(slot)
    return slot


@router.delete("/me/busy/{slot_id}", status_code=204)
def delete_busy(slot_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    slot = db.get(BusySlot, slot_id)
    if slot is None or slot.user_id != user.id:
        raise HTTPException(404, "busy slot not found")
    db.delete(slot)
    db.commit()
