from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.schemas import AgentMessage, AgentReply
from app.security import get_current_user
from app.services.agent import PlanningAgent

router = APIRouter(prefix="/api/agent", tags=["ai-agent"])


@router.post("/chat", response_model=AgentReply)
def chat(data: AgentMessage, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return PlanningAgent(db, user).run(data.message)
