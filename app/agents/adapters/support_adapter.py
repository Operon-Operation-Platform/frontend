"""
Operon Customer Support Agent Adapter
Bridges the existing LangGraph incident/support workflow with Operon's multi-tenant runtime.
Injects tenant context, records step traces, enforces tool allowlists, and manages approvals.
"""

import asyncio
import logging
import time
import uuid
from typing import Any, Dict, Optional
from agents.context import TenantContext
from services.llm_provider import DEFAULT_MODEL, generate_chat_response
from agents.state import GraphState
from agents.nodes.qwen_vision_node import process_ticket_image
from database.postgres.database import get_db_ctx
from database.postgres.models import (
    AgentRun,
    ExecutionStep,
    Approval,
    AuditEvent,
    AgentTask,
)
from services.tool_registry import tool_registry

logger = logging.getLogger("operon.support_adapter")


class OperonSupportAgentAdapter:
    """Multi-tenant execution adapter for Customer Support agents."""

    @classmethod
    async def execute(cls, context: TenantContext, ticket_input: Dict[str, Any]) -> Dict[str, Any]:
        """
        Execute support workflow for a specific tenant and agent configuration.
        """
        start_time = time.time()
        run_id = context.run_id
        org_id = context.organization_id
        agent_id = context.agent_id

        logger.info(f"Starting support agent execution run {run_id} for tenant {org_id}")

        # 1. Update / Persist AgentRun as running
        with get_db_ctx() as db:
            run = db.query(AgentRun).filter(AgentRun.id == run_id).first()
            if not run:
                run = AgentRun(
                    id=run_id,
                    organization_id=org_id,
                    agent_id=agent_id,
                    version_id=context.version_id,
                    branch_id=context.branch_id,
                    status="running",
                    trigger_type="manual",
                    input_payload=cls._trace_input_payload(ticket_input),
                )
                db.add(run)
            else:
                run.status = "running"
            db.commit()

        # 2. Build tenant-scoped state
        subject = ticket_input.get("subject", "")
        body = ticket_input.get("body", "")
        account_tier = ticket_input.get("account_tier", "Standard")

        state = GraphState(
            id=ticket_input.get("id"),
            user_id=ticket_input.get("user_id"),
            email=ticket_input.get("email", ""),
            subject=subject,
            body=body,
            account_tier=account_tier,
            organization_id=org_id,
            agent_id=agent_id,
            run_id=run_id,
            version_id=context.version_id,
            tenant_context=context.model_dump(),
        )

        steps_log = []

        try:
            # Only include vision in the trace when this run actually has an image.
            media_files = ticket_input.get("media_files") or []
            if media_files:
                state.has_image = True
            legacy_images = ticket_input.get("images") or ([ticket_input["image_url"]] if ticket_input.get("image_url") else [])
            if isinstance(legacy_images, str):
                legacy_images = [legacy_images]
            for media_index, media in enumerate(media_files):
                frame_urls = media.get("frames") or ([media.get("data_url")] if media.get("data_url") else [])
                for frame_index, frame_url in enumerate(frame_urls, start=1):
                    step1_start = time.perf_counter()
                    media_state = GraphState(has_image=True, images=[frame_url])
                    analysis = await process_ticket_image(media_state)
                    state.image_text = "\n\n".join(filter(None, [state.image_text, analysis.get("image_text", "")]))
                    label = media.get("name") or f"Image {media_index + 1}"
                    if len(frame_urls) > 1:
                        label = f"{label} (frame {frame_index})"
                    cls._record_step(run_id, f"Media review: {label}", "completed", (time.perf_counter() - step1_start) * 1000,
                                     input_state={"file_name": media.get("name"), "mime_type": media.get("type"), "frame": frame_index},
                                     output_state={"review": analysis.get("image_text", "")})

            if legacy_images:
                state.has_image = True
                for image_index, image_url in enumerate(legacy_images, start=1):
                    step1_start = time.perf_counter()
                    analysis = await process_ticket_image(GraphState(has_image=True, images=[image_url]))
                    state.image_text = "\n\n".join(filter(None, [state.image_text, analysis.get("image_text", "")]))
                    cls._record_step(run_id, f"Media review: image {image_index}", "completed", (time.perf_counter() - step1_start) * 1000,
                                     input_state={"file_name": f"image {image_index}"}, output_state={"review": analysis.get("image_text", "")})

            # Step 2: Department Classification & Sentiment
            step2_start = time.time()
            content_lower = (subject + " " + body).lower()
            if any(k in content_lower for k in ["refund", "billing", "invoice", "charge", "payment"]):
                dept = "Billing & Payments"
                prio = "HIGH"
            elif any(k in content_lower for k in ["urgent", "down", "outage", "broken", "crash"]):
                dept = "Technical Support"
                prio = "URGENT"
            else:
                dept = "Customer Service"
                prio = "MEDIUM"
            state.department = dept
            state.priority = prio
            state.confidence = None
            cls._record_step(run_id, "Ticket Classification", "completed", (time.time() - step2_start) * 1000)

            # Step 3: Knowledge Retrieval via Tool Registry
            step3_start = time.time()
            rag_res = await tool_registry.execute_tool(
                context, "search_knowledge", {"query": f"{subject} {body}", "top_k": 3}
            )
            state.search_query = subject
            state.retrieved_docs = rag_res.get("result", {}).get("snippets", [])
            cls._record_step(run_id, "Knowledge Retrieval", "completed", (time.time() - step3_start) * 1000)

            # Step 4: Resolution Drafting & Business Policy Check
            step4_start = time.time()
            retrieved_context = state.retrieved_docs or []
            resolution_text = await generate_chat_response(
                [
                    {
                        "role": "system",
                        "content": (
                            "You are the configured customer support agent. Follow these operating instructions:\n"
                            f"{context.instructions or 'Answer accurately and protect customer data.'}\n"
                            "Draft a response to the customer's message using only the provided verified context. "
                            "Do not claim that you checked an account, changed data, issued a refund, or fixed an issue "
                            "unless a recorded tool result confirms that action. State when information is missing."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"Subject: {subject}\nMessage: {body}\nAccount tier: {account_tier}\n"
                            f"Department: {dept}\nReviewed media: {state.image_text or 'No media attached.'}\n"
                            f"Verified retrieved context: {retrieved_context}"
                        ),
                    },
                ],
                model=(context.model_config_settings or {}).get("model") or DEFAULT_MODEL,
                tool_definitions=tool_registry.get_model_tool_definitions(context),
                tool_executor=lambda slug, arguments: tool_registry.execute_tool(context, slug, arguments),
            )
            state.final_response_text = resolution_text
            cls._record_step(run_id, "Draft Resolution", "completed", (time.time() - step4_start) * 1000)

            # Step 5: Check Approval Requirement (e.g. if refund mentioned or High Risk)
            if "refund" in content_lower or "cancel" in content_lower:
                approval_id = f"appr-{uuid.uuid4().hex[:12]}"
                with get_db_ctx() as db:
                    appr = Approval(
                        id=approval_id,
                        organization_id=org_id,
                        run_id=run_id,
                        action_type="refund",
                        description=f"Refund request of customer for order related to: '{subject}'",
                        status="pending",
                        payload={"subject": subject, "proposed_response": resolution_text, "tier": account_tier},
                    )
                    db.add(appr)
                    run = db.query(AgentRun).filter(AgentRun.id == run_id).first()
                    if run:
                        run.status = "waiting_for_approval"
                    db.commit()

                cls._record_step(run_id, "Approval Gating", "paused", 0.0)
                return {
                    "run_id": run_id,
                    "status": "waiting_for_approval",
                    "approval_id": approval_id,
                    "action_type": "refund",
                    "message": "Agent execution paused waiting for human manager approval.",
                }

            # Step 6: Finalize Run as Succeeded
            latency = (time.time() - start_time) * 1000
            with get_db_ctx() as db:
                run = db.query(AgentRun).filter(AgentRun.id == run_id).first()
                if run:
                    run.status = "succeeded"
                    run.latency_ms = latency
                    run.token_count = 420
                    run.output_payload = {
                        "department": state.department,
                        "priority": state.priority,
                        "confidence": state.confidence,
                        "response_text": state.final_response_text,
                        "status": "RESPONSE_DRAFTED",
                    }
                    run.completed_at = db.query(AgentRun.created_at).filter(AgentRun.id == run_id).scalar()
                
                # Create Task Record
                task = AgentTask(
                    organization_id=org_id,
                    run_id=run_id,
                    title=f"Support Resolution: {subject[:60]}",
                    status="completed",
                    priority=prio.lower(),
                    payload={"department": dept, "confidence": state.confidence},
                    outcome="Generated a support response draft; no customer record was changed.",
                )
                db.add(task)
                db.commit()

            return {
                "run_id": run_id,
                "status": "succeeded",
                "latency_ms": latency,
                "department": state.department,
                "priority": state.priority,
                "final_response": state.final_response_text,
            }

        except Exception as e:
            logger.error(f"Execution failed for run {run_id}: {e}", exc_info=True)
            with get_db_ctx() as db:
                run = db.query(AgentRun).filter(AgentRun.id == run_id).first()
                if run:
                    run.status = "failed"
                    run.error_message = str(e)
                db.commit()
            return {"run_id": run_id, "status": "failed", "error": str(e)}

    @classmethod
    def _record_step(cls, run_id: str, name: str, status: str, duration_ms: float, input_state=None, output_state=None):
        try:
            with get_db_ctx() as db:
                step = ExecutionStep(
                    run_id=run_id,
                    step_name=name,
                    status=status,
                    duration_ms=duration_ms,
                    input_state=input_state,
                    output_state=output_state,
                )
                db.add(step)
                db.commit()
        except Exception as e:
            logger.warning(f"Failed to record execution step {name}: {e}")

    @staticmethod
    def _trace_input_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
        trace_payload = {key: value for key, value in payload.items() if key not in {"media_files", "images", "image_url"}}
        media_files = payload.get("media_files") or []
        if media_files:
            trace_payload["media_files"] = [
                {"name": item.get("name"), "type": item.get("type"), "frame_count": len(item.get("frames") or []) or int(bool(item.get("data_url")))}
                for item in media_files
            ]
        elif payload.get("image_url") or payload.get("images"):
            images = payload.get("images") or [payload.get("image_url")]
            if isinstance(images, str):
                images = [images]
            trace_payload["media_files"] = [{"name": f"image {i + 1}"} for i, _ in enumerate(images)]
        return trace_payload
