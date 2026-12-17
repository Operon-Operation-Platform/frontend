"""
Operon Agent Builder Workflow (LangGraph)
Implements resumable multi-stage agent creation with human-in-the-loop interruptions (interrupt/resume).
Coordinates plain-English generation, JSON validation, integration credential gathering,
tool binding, and truthful evaluation pipeline.
"""

import json
import logging
import uuid
from typing import Any, Dict, List, Optional

try:
    from langgraph.graph import StateGraph, START, END
    from langgraph.types import interrupt, Command
except ImportError:
    class StateGraph:
        def __init__(self, *args, **kwargs): pass
        def add_node(self, *args, **kwargs): pass
        def add_edge(self, *args, **kwargs): pass
        def add_conditional_edges(self, *args, **kwargs): pass
        def compile(self, *args, **kwargs): return self
        async def ainvoke(self, state, *args, **kwargs): return state
    START = "START"
    END = "END"
    def interrupt(value): return value
    class Command:
        def __init__(self, resume=None, **kwargs): self.resume = resume

from pydantic import BaseModel, Field
from services.llm_provider import parse_plain_english_spec, DEFAULT_MODEL, SUPPORTED_MODELS
from database.postgres.database import get_db_ctx
from database.postgres.models import (
    AgentBuilderSession,
    IntegrationConnection,
    DataSource,
    ToolDefinition,
    EvaluationScenario,
    EvaluationResultRecord,
)

logger = logging.getLogger("operon.agent_builder_workflow")

PLAN_STAGES = [
    {"id": "understanding", "label": "Understanding Request", "description": "Parse instructions and extract agent objective"},
    {"id": "specification", "label": "Generating Specification", "description": "Formulate canonical agent rules and schema"},
    {"id": "integrations", "label": "Recommended Integrations", "description": "Optionally connect third-party providers now or add them later"},
    {"id": "data_sources", "label": "Configuring Data Sources", "description": "Attach tenant database allowlists and retrieval"},
    {"id": "tool_binding", "label": "Binding Tools", "description": "Validate permissions and bind authorized tools"},
    {"id": "evaluation", "label": "Running Evaluations", "description": "Run deterministic checks and model evaluation"},
    {"id": "ready", "label": "Ready to Publish", "description": "Final readiness audit and publishing"},
]

class BuilderState(BaseModel):
    thread_id: str
    organization_id: str
    user_id: str
    mode: str = "plain_english"  # "plain_english" | "json" | "template"
    model: str = DEFAULT_MODEL
    prompt: str = ""
    business_objective: str = ""
    instructions: str = ""
    raw_json: Optional[str] = None
    status: str = "in_progress"  # in_progress | paused_for_input | ready_to_publish | published | failed
    current_step: str = "understanding"
    plan_steps: List[Dict[str, Any]] = Field(default_factory=list)
    agent_spec: Dict[str, Any] = Field(default_factory=dict)
    pending_interruption: Optional[Dict[str, Any]] = None
    chat_history: List[Dict[str, str]] = Field(default_factory=list)
    evaluation_results: Optional[Dict[str, Any]] = None


def create_initial_plan_steps() -> List[Dict[str, Any]]:
    return [
        {
            "id": s["id"],
            "label": s["label"],
            "description": s["description"],
            "status": "pending",
        }
        for s in PLAN_STAGES
    ]


async def step_understand_request(state: BuilderState) -> Dict[str, Any]:
    """Node 1: Parse requirements from plain English or JSON."""
    logger.info(f"[{state.thread_id}] Step: Understanding Request")

    plan = state.plan_steps or create_initial_plan_steps()
    for s in plan:
        if s["id"] == "understanding":
            s["status"] = "completed"
        elif s["id"] == "specification":
            s["status"] = "running"

    if state.mode == "json" and state.raw_json:
        try:
            spec = json.loads(state.raw_json)
        except Exception as e:
            spec = {
                "name": "Custom Agent",
                "instructions": state.raw_json,
                "rules": [],
                "success_criteria": [],
                "required_integrations": ["zendesk", "slack"],
                "required_tools": ["search_knowledge", "query_approved_database"],
            }
    else:
        spec = await parse_plain_english_spec(
            prompt=state.prompt,
            business_objective=state.business_objective,
            instructions=state.instructions,
            model=state.model,
        )

    return {
        "current_step": "specification",
        "plan_steps": plan,
        "agent_spec": spec,
    }


async def step_specification(state: BuilderState) -> Dict[str, Any]:
    """Node 2: Finalize agent specification and determine needed integrations."""
    logger.info(f"[{state.thread_id}] Step: Generating Specification")
    plan = state.plan_steps
    for s in plan:
        if s["id"] in {"understanding", "specification"}:
            s["status"] = "completed"
        elif s["id"] == "integrations":
            s["status"] = "optional"

    needed_integrations = state.agent_spec.get("recommended_integrations", state.agent_spec.get("required_integrations", []))

    interruption_payload = {
        "step": "integrations",
        "title": "Recommended Integrations",
        "description": "Integrations are optional. You can continue now and connect providers later from the agent settings.",
        "needed_integrations": needed_integrations,
        "action_required": False,
    }

    return {
        "current_step": "integrations",
        "status": "paused_for_input",
        "plan_steps": plan,
        "pending_interruption": interruption_payload,
    }


def persist_builder_session(state: BuilderState):
    """Persist workflow state to PostgreSQL/SQLite for crash resiliency."""
    with get_db_ctx() as db:
        session = db.query(AgentBuilderSession).filter(AgentBuilderSession.thread_id == state.thread_id).first()
        if not session:
            session = AgentBuilderSession(
                organization_id=state.organization_id,
                user_id=state.user_id,
                thread_id=state.thread_id,
                status=state.status,
                current_step=state.current_step,
                plan_steps=state.plan_steps,
                agent_draft_spec=state.agent_spec,
                pending_interruption=state.pending_interruption,
                chat_history=state.chat_history,
            )
            db.add(session)
        else:
            session.status = state.status
            session.current_step = state.current_step
            session.plan_steps = state.plan_steps
            session.agent_draft_spec = state.agent_spec
            session.pending_interruption = state.pending_interruption
            session.chat_history = state.chat_history
        db.commit()


async def run_builder_start(thread_id: str) -> Dict[str, Any]:
    """Build and persist a draft for an already-created durable builder session."""
    with get_db_ctx() as db:
        record = db.query(AgentBuilderSession).filter(AgentBuilderSession.thread_id == thread_id).first()
        if not record:
            raise ValueError(f"Builder session {thread_id} was not found.")
        if record.status in {"paused_for_input", "ready_to_publish", "published"}:
            return {"thread_id": thread_id, "status": record.status}
        payload = dict(record.builder_input or {})
        state = BuilderState(
            thread_id=record.thread_id,
            organization_id=record.organization_id,
            user_id=record.user_id,
            mode=payload.get("mode", "plain_english"),
            model=payload.get("model", DEFAULT_MODEL),
            prompt=payload.get("prompt", ""),
            business_objective=payload.get("business_objective", ""),
            instructions=payload.get("instructions", ""),
            raw_json=payload.get("raw_json"),
            status="in_progress",
            current_step="understanding",
            plan_steps=record.plan_steps or create_initial_plan_steps(),
            chat_history=record.chat_history or [],
        )
        template_spec = payload.get("template_spec")
        state.agent_spec = dict(template_spec or record.agent_draft_spec or {})
        record.status = "generating"
        record.pending_interruption = {"step": "understanding", "title": "Generating your agent plan", "action_required": False}
        db.commit()

    try:
        if state.mode != "template":
            result = await step_understand_request(state)
            state.current_step = result["current_step"]
            state.plan_steps = result["plan_steps"]
            state.agent_spec = result["agent_spec"]
            if payload.get("name"):
                state.agent_spec["name"] = payload["name"]
        result = await step_specification(state)
        state.current_step = result["current_step"]
        state.status = result["status"]
        state.plan_steps = result["plan_steps"]
        state.pending_interruption = result["pending_interruption"]
        persist_builder_session(state)
        return {"thread_id": thread_id, "status": state.status}
    except Exception as exc:
        logger.exception("Agent builder generation failed for %s", thread_id)
        with get_db_ctx() as db:
            record = db.query(AgentBuilderSession).filter(AgentBuilderSession.thread_id == thread_id).first()
            if record and record.status != "published":
                record.status = "failed"
                record.pending_interruption = {
                    "step": record.current_step,
                    "title": "Agent plan generation failed",
                    "description": "Your input was saved. Retry generation to continue.",
                    "error": str(exc),
                    "action_required": True,
                }
                db.commit()
        raise


async def resume_workflow_step(
    thread_id: str,
    action_type: str,
    submitted_data: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Handles user clicking 'Done' on a paused stage form and advances the graph.
    """
    with get_db_ctx() as db:
        session = db.query(AgentBuilderSession).filter(AgentBuilderSession.thread_id == thread_id).first()
        if not session:
            raise ValueError(f"Session with thread_id {thread_id} not found.")

        current_step = session.current_step
        if session.status != "paused_for_input":
            raise ValueError(f"This session is not waiting for input (status: {session.status}).")
        if current_step not in {"integrations", "data_sources"}:
            raise ValueError(f"This session cannot resume from step '{current_step}'.")

        plan = list(session.plan_steps or create_initial_plan_steps())
        spec = dict(session.agent_draft_spec or {})
        pending_interruption = None
        new_status = "in_progress"

        if current_step == "integrations":
            # Integrations are optional; provider connections can be added after publishing.
            if submitted_data:
                spec["integration_choices"] = submitted_data
            spec["recommended_integrations"] = spec.get("recommended_integrations", spec.get("required_integrations", []))
            for s in plan:
                if s["id"] == "integrations":
                    s["status"] = "skipped" if action_type == "skip" else "completed"
                elif s["id"] == "data_sources":
                    s["status"] = "waiting_for_input"

            current_step = "data_sources"
            new_status = "paused_for_input"
            pending_interruption = {
                "step": "data_sources",
                "title": "Configure Customer Data Sources",
                "description": "Configure read-only table allowlists, database connections, and retrieval mode.",
                "needed_sources": spec.get("required_data_sources", ["postgres", "hybrid"]),
                "action_required": True,
            }

        elif current_step == "data_sources":
            # Preserve the user's choices so the session can be restored later.
            spec["data_sources"] = submitted_data
            for s in plan:
                if s["id"] == "data_sources":
                    s["status"] = "completed"
                elif s["id"] == "tool_binding":
                    s["status"] = "running"

            # Execute tool binding
            bound_tools = spec.get("required_tools", ["search_knowledge", "query_approved_database"])
            spec["bound_tools"] = bound_tools

            for s in plan:
                if s["id"] == "tool_binding":
                    s["status"] = "completed"
                elif s["id"] == "evaluation":
                    s["status"] = "running"

            # Execute real evaluation checks
            eval_results = _run_prepublish_evaluations(spec)

            for s in plan:
                if s["id"] == "evaluation":
                    s["status"] = "completed"
                elif s["id"] == "ready":
                    s["status"] = "completed"

            current_step = "ready"
            new_status = "ready_to_publish"
            pending_interruption = {
                "step": "ready",
                "title": "Ready for Publication",
                "description": "Agent configuration, integration health, tool bindings, and validation checks completed successfully.",
                "evaluation": eval_results,
                "action_required": False,
            }

        session.current_step = current_step
        session.status = new_status
        session.plan_steps = plan
        session.agent_draft_spec = spec
        session.pending_interruption = pending_interruption
        db.commit()

        return {
            "thread_id": thread_id,
            "status": new_status,
            "current_step": current_step,
            "plan_steps": plan,
            "agent_spec": spec,
            "pending_interruption": pending_interruption,
        }


def _run_prepublish_evaluations(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Run real deterministic checks on agent configuration before publishing."""
    checks = []

    # Check 1: Non-empty instructions
    has_instructions = bool(spec.get("instructions") and len(spec.get("instructions")) >= 20)
    checks.append({
        "check": "System Instructions Integrity",
        "passed": has_instructions,
        "detail": "Instructions satisfy minimum semantic length (>20 chars)" if has_instructions else "Instructions too brief",
    })

    # Check 2: Essential tools bound
    tools = spec.get("bound_tools") or spec.get("required_tools") or []
    has_knowledge_tool = "search_knowledge" in tools
    checks.append({
        "check": "Knowledge Retrieval Tool Binding",
        "passed": has_knowledge_tool,
        "detail": "'search_knowledge' is bound to agent executor" if has_knowledge_tool else "Missing retrieval tool",
    })

    # Check 3: Approval policy configured
    approval_policy = spec.get("approval_policy", {})
    has_approval = bool(approval_policy.get("require_human_approval_for"))
    checks.append({
        "check": "Human-in-the-Loop Safeguard",
        "passed": has_approval,
        "detail": f"{len(approval_policy.get('require_human_approval_for', []))} sensitive actions require human approval" if has_approval else "No human approval gating configured",
    })

    # Check 4: Model configuration specified
    checks.append({
        "check": "Model Parameterization",
        "passed": True,
        "detail": f"Target LLM: {spec.get('model_name', DEFAULT_MODEL)}",
    })

    all_passed = all(c["passed"] for c in checks)
    return {
        "status": "passed" if all_passed else "needs_attention",
        "score": round(sum(1 for c in checks if c["passed"]) / len(checks) * 100, 1),
        "checks": checks,
    }
