"""FastAPI application entry point."""

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app import __version__
from app.config import get_settings
from app.database import Base, SessionLocal, engine
from app.models import Role, User
from app.routers import agent, auth, integrations, rooms, workshops
from app.security import hash_password

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("labpilot")
STATIC_DIR = Path(__file__).parent / "static"


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
    settings = get_settings()
    if settings.bootstrap_admin_email and settings.bootstrap_admin_password:
        with SessionLocal() as db:
            if db.scalar(select(func.count(User.id))) == 0:
                db.add(User(email=settings.bootstrap_admin_email.lower(), full_name="Lab Admin",
                            hashed_password=hash_password(settings.bootstrap_admin_password), role=Role.admin))
                db.commit()
                log.info("bootstrap admin created")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="LabPilot API", version=__version__, lifespan=lifespan,
              description="AI-assisted workshop planning and tool-integration hub")

for r in (auth.router, auth.users_router, rooms.router, workshops.router, agent.router, integrations.router):
    app.include_router(r)


@app.exception_handler(SQLAlchemyError)
async def db_error_handler(_: Request, exc: SQLAlchemyError):
    log.exception("database error: %s", exc)
    return JSONResponse(status_code=500, content={"detail": "database error"})


@app.get("/health", tags=["ops"])
def health():
    try:
        with SessionLocal() as db:
            db.execute(select(1))
        db_ok = True
    except SQLAlchemyError:
        db_ok = False
    return {"status": "ok" if db_ok else "degraded", "database": db_ok, "version": __version__}


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html")
