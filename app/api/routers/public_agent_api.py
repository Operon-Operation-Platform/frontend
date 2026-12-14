"""Public agent invocation endpoint authenticated by an agent-scoped API key."""

from datetime import datetime, timezone
import hashlib
import time
import uuid
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database.postgres.database import get_db
from database.postgres.models import (
    Agent,
    AgentAPIKey,
    AgentAPIUsage,
    AgentConversationMessage,
    AgentRun,
    AgentVersion,
)
from services.agent_public_api import generate_agent_reply
from services.tenant_context_builder import build_tenant_context

router = APIRouter(prefix="/v1", tags=["Public Agent API"])


class AgentRunRequest(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    conversation_id: Optional[str] = Field(default=None, max_length=200)
    customer_data: Dict[str, Any] = Field(default_factory=dict)


def _resolve_agent_key(authorization: Optional[str], db: Session) -> AgentAPIKey:
    if not authorization or not authorization.startswith("Bearer sk_agent_"):
        raise HTTPException(status_code=401, detail="Provide an agent API key as a Bearer token.")
    raw_key = authorization.removeprefix("Bearer ").strip()
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    api_key = db.query(AgentAPIKey).filter(
        AgentAPIKey.key_hash == digest,
        AgentAPIKey.revoked_at.is_(None),
    ).first()
    if not api_key:
        raise HTTPException(status_code=401, detail="Agent API key is invalid or has been revoked.")
    return api_key


async def _invoke(
    *,
    version: AgentVersion,
    request: AgentRunRequest,
    history: list[dict[str, str]],
    tenant_context: Any = None,
) -> dict:
    settings = version.model_config_settings or {}
    allowed_actions = version.allowed_actions if isinstance(version.allowed_actions, list) else []
    return await generate_agent_reply(
        instructions=version.instructions,
        business_rules=version.business_rules,
        approval_policy=version.escalation_rules,
        allowed_actions=allowed_actions,
        model=settings.get("model", "openai/gpt-oss-120b"),
        temperature=float(settings.get("temperature", 0.2)),
        history=history,
        message=request.message,
        customer_data=request.customer_data,
        tenant_context=tenant_context,
    )


@router.post("/run")
async def run_deployed_agent(
    request: AgentRunRequest,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    """Run the agent identified by the API key and keep its conversation server-side."""
    api_key = _resolve_agent_key(authorization, db)
    agent = db.query(Agent).filter(
        Agent.id == api_key.agent_id,
        Agent.organization_id == api_key.organization_id,
        Agent.is_deleted == False,
    ).first()
    if not agent:
        raise HTTPException(status_code=404, detail="The agent for this key no longer exists.")
    if agent.status != "active":
        raise HTTPException(status_code=409, detail="This agent is not active.")

    version = db.query(AgentVersion).filter(
        AgentVersion.agent_id == agent.id,
    ).order_by(AgentVersion.version_number.desc()).first()
    if not version:
        raise HTTPException(status_code=409, detail="This agent has no published configuration.")

    conversation_id = request.conversation_id or f"conv_{uuid.uuid4().hex}"
    history_rows = (
        db.query(AgentConversationMessage)
        .filter(
            AgentConversationMessage.agent_id == agent.id,
            AgentConversationMessage.organization_id == agent.organization_id,
            AgentConversationMessage.conversation_id == conversation_id,
        )
        .order_by(AgentConversationMessage.created_at.desc())
        .limit(20)
        .all()
    )
    history = [{"role": row.role, "content": row.content} for row in reversed(history_rows)]

    started = time.perf_counter()
    run = AgentRun(
        organization_id=agent.organization_id,
        agent_id=agent.id,
        version_id=version.id,
        status="running",
        trigger_type="api",
        input_payload={
            "message": request.message,
            "conversation_id": conversation_id,
            "customer_data_fields": list(request.customer_data.keys()),
        },
    )
    db.add(run)
    api_key.last_used_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(run)

    tenant_context = build_tenant_context(
        db=db,
        agent=agent,
        version=version,
        run_id=run.id,
    )

    try:
        result = await _invoke(version=version, request=request, history=history, tenant_context=tenant_context)
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        usage = result.pop("usage", {})
        run.status = "succeeded"
        run.output_payload = result
        run.token_count = int(usage.get("total_tokens", 0))
        run.latency_ms = latency_ms
        run.completed_at = datetime.now(timezone.utc)
        db.add(AgentConversationMessage(
            organization_id=agent.organization_id,
            agent_id=agent.id,
            conversation_id=conversation_id,
            role="user",
            content=request.message,
        ))
        db.add(AgentConversationMessage(
            organization_id=agent.organization_id,
            agent_id=agent.id,
            conversation_id=conversation_id,
            role="assistant",
            content=result["text"],
        ))
        db.add(AgentAPIUsage(
            organization_id=agent.organization_id,
            agent_id=agent.id,
            api_key_id=api_key.id,
            run_id=run.id,
            conversation_id=conversation_id,
            status="succeeded",
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
            total_tokens=int(usage.get("total_tokens", 0)),
            latency_ms=latency_ms,
        ))
        db.commit()
        return {
            "agent_id": agent.id,
            "run_id": run.id,
            "conversation_id": conversation_id,
            **result,
            "usage": {**usage, "latency_ms": latency_ms},
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        run.status = "failed"
        run.error_message = "Agent response generation failed."
        run.latency_ms = latency_ms
        run.completed_at = datetime.now(timezone.utc)
        db.add(AgentAPIUsage(
            organization_id=agent.organization_id,
            agent_id=agent.id,
            api_key_id=api_key.id,
            run_id=run.id,
            conversation_id=conversation_id,
            status="failed",
            latency_ms=latency_ms,
        ))
        db.commit()
        raise HTTPException(status_code=502, detail="Agent response generation failed.") from exc
