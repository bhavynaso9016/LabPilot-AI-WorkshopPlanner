import os
import tempfile
from datetime import date, timedelta

_db_file = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_db_file}"
os.environ["LLM_PROVIDER"] = "offline"
os.environ["GRAPH_MODE"] = "mock"
os.environ["JWT_SECRET"] = "test-secret-key-with-enough-length"
os.environ.pop("NOTIFICATION_WEBHOOK_URL", None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Role, Room, User  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.services.graph import mock_calendar  # noqa: E402

PASSWORD = "password123"


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    mock_calendar.reset()
    yield


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def seeded(db):
    users = {
        "admin": User(email="admin@lab.test", full_name="Lena Admin", role=Role.admin, hashed_password=hash_password(PASSWORD)),
        "org": User(email="org@lab.test", full_name="Omar Organizer", role=Role.organizer, hashed_password=hash_password(PASSWORD)),
        "anna": User(email="anna@lab.test", full_name="Anna Schmidt", role=Role.member, hashed_password=hash_password(PASSWORD)),
        "jonas": User(email="jonas@lab.test", full_name="Jonas Weber", role=Role.member, hashed_password=hash_password(PASSWORD)),
    }
    db.add_all(users.values())
    db.add_all([
        Room(name="Focus Room", capacity=4, equipment=["whiteboard"]),
        Room(name="Innovation Space", capacity=12, equipment=["projector", "whiteboard"]),
    ])
    db.commit()
    return {k: v.id for k, v in users.items()}


def login(client, email):
    r = client.post("/api/auth/token", data={"username": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def next_monday() -> date:
    today = date.today()
    return today + timedelta(days=(7 - today.weekday()) % 7 or 7)
