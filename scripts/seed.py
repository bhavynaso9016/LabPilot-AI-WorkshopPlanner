"""Seed demo data: users, rooms and some busy slots (idempotent).

Usage:  python -m scripts.seed
"""

from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from app.database import Base, SessionLocal, engine
from app.models import BusySlot, Role, Room, User
from app.security import hash_password

DEMO_PASSWORD = "labpilot-demo"  # demo only, documented in README

USERS = [
    ("admin@labpilot.example.com", "Lena Admin", Role.admin),
    ("organizer@labpilot.example.com", "Omar Organizer", Role.organizer),
    ("anna@labpilot.example.com", "Anna Schmidt", Role.member),
    ("jonas@labpilot.example.com", "Jonas Weber", Role.member),
    ("mia@labpilot.example.com", "Mia Fischer", Role.member),
]
ROOMS = [
    ("Focus Room", 4, ["whiteboard"], False),
    ("Innovation Space", 12, ["projector", "whiteboard", "camera"], False),
    ("GPU Lab", 8, ["gpu", "projector"], False),
    ("Teams Room (virtual)", 100, ["camera"], True),
]


def next_monday(d: date) -> date:
    return d + timedelta(days=(7 - d.weekday()) % 7 or 7)


def main() -> None:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        for email, name, role in USERS:
            if not db.scalar(select(User).where(User.email == email)):
                db.add(User(email=email, full_name=name, role=role, hashed_password=hash_password(DEMO_PASSWORD)))
        for name, cap, eq, virtual in ROOMS:
            if not db.scalar(select(Room).where(Room.name == name)):
                db.add(Room(name=name, capacity=cap, equipment=eq, is_virtual=virtual))
        db.commit()

        monday = next_monday(date.today())
        anna = db.scalar(select(User).where(User.email == "anna@labpilot.example.com"))
        if not db.scalar(select(BusySlot).where(BusySlot.user_id == anna.id)):
            db.add(BusySlot(user_id=anna.id, start=datetime.combine(monday, time(9)), end=datetime.combine(monday, time(12)), source="manual"))
            db.commit()
    print(f"Seeded {len(USERS)} users (password: {DEMO_PASSWORD}) and {len(ROOMS)} rooms.")


if __name__ == "__main__":
    main()
