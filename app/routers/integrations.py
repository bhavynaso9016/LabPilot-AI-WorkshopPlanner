from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import Role, SyncLog, User
from app.schemas import IntegrationStatus, SyncLogOut
from app.security import require_roles
from app.services.graph import GraphConnector, GraphError
from app.services.llm import LLMClient
from app.services.sync import import_availability

router = APIRouter(prefix="/api/integrations", tags=["integrations"])


@router.get("", response_model=list[IntegrationStatus])
def status(_: User = Depends(require_roles(Role.admin, Role.organizer))):
    settings = get_settings()
    graph_ok, graph_detail = GraphConnector().health()
    llm = LLMClient()
    return [
        IntegrationStatus(name="Microsoft Graph (calendar)", mode=settings.graph_mode, healthy=graph_ok, detail=graph_detail),
        IntegrationStatus(name="LLM provider", mode=settings.llm_provider, healthy=True,
                          detail=f"model {settings.openai_model}" if llm.available else "offline planner (no API key needed)"),
        IntegrationStatus(name="Notification webhook", mode="enabled" if settings.notification_webhook_url else "disabled",
                          healthy=True, detail="posts workshop events as JSON"),
    ]


@router.post("/graph/import-availability")
def import_graph(days: int = 14, db: Session = Depends(get_db), _: User = Depends(require_roles(Role.admin))):
    if not 1 <= days <= 60:
        raise HTTPException(422, "days must be between 1 and 60")
    start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        count = import_availability(db, start, start + timedelta(days=days))
    except GraphError as exc:
        raise HTTPException(502, f"Microsoft Graph error: {exc}") from exc
    return {"imported": count}


@router.get("/logs", response_model=list[SyncLogOut])
def logs(limit: int = 50, db: Session = Depends(get_db), _: User = Depends(require_roles(Role.admin, Role.organizer))):
    return list(db.scalars(select(SyncLog).order_by(SyncLog.id.desc()).limit(min(max(limit, 1), 200))))
