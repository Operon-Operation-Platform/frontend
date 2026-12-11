import os
import asyncio
import json

from model.schemas.schema import DistilbertOutput
from services.telemetry import telemetry_client
from agents.state import GraphState
from services.groq_provider import FAST_GROQ_MODEL, get_groq_client

encoder_classes = [
    "Billing and Payments",
    "Customer Service",
    "General Inquiry",
    "Human Resources",
    "IT Support",
    "Product Support",
    "Returns and Exchanges",
    "Sales and Pre-Sales",
    "Service Outages and Maintenance",
    "Technical Support",
]

CLASSIFIER_TIMEOUT_SECONDS = float(os.getenv("GROQ_CLASSIFIER_TIMEOUT_SECONDS", "30"))
CLASSIFIER_RETRIES = max(0, int(os.getenv("GROQ_CLASSIFIER_RETRIES", "2")))


def _classify_ticket(text: str) -> tuple[str, float]:
    result = get_groq_client().chat.completions.create(
        model=FAST_GROQ_MODEL,
        messages=[
            {"role": "system", "content": "Classify the ticket into exactly one supplied department. Return only JSON with keys department and confidence (0 to 1)."},
            {"role": "user", "content": f"Departments: {json.dumps(encoder_classes)}\nTicket:\n{text}"},
        ],
        response_format={"type": "json_object"},
        temperature=0,
        max_tokens=100,
    )
    content = result.choices[0].message.content or "{}"
    parsed = json.loads(content)
    label = str(parsed.get("department", "General Inquiry"))
    if label not in encoder_classes:
        label = "General Inquiry"
    confidence = max(0.0, min(1.0, float(parsed.get("confidence", 0.5))))
    return label, confidence


async def run_local_classifier(
    state: GraphState,
) -> DistilbertOutput:

    subject = state.subject or ""
    body = state.body or ""
    image_output = state.image_text or ""

    has_image = bool(state.has_image)

    if has_image:
        full_ticket_text = (
            f"Subject: {subject}\n" f"Body: {body}\n" f"Image Text: {image_output}"
        )

    else:
        full_ticket_text = f"Subject: {subject}\n" f"Body: {body}"

    last_error: Exception | None = None
    for attempt in range(CLASSIFIER_RETRIES + 1):
        try:
            transformed_label, confidence = await asyncio.wait_for(
                asyncio.to_thread(_classify_ticket, full_ticket_text),
                timeout=CLASSIFIER_TIMEOUT_SECONDS,
            )
            break
        except Exception as exc:
            last_error = exc
            if attempt < CLASSIFIER_RETRIES:
                await asyncio.sleep(2**attempt)
    else:
        raise RuntimeError("Groq ticket classification failed.") from last_error

    telemetry_data = None

    telemetry_departments = {
        "Billing and Payments",
        "Customer Service",
        "General Inquiry",
        "Human Resources",
        "IT Support",
        "Product Support",
        "Returns and Exchanges",
        "Sales and Pre-Sales",
        "Service Outages and Maintenance",
        "Technical Support",
    }

    if transformed_label in telemetry_departments:

        telemetry_data = await telemetry_client.query_cluster_metrics(
            region="EU-West-1"
        )

    return {
        "department": transformed_label,
        "confidence": confidence,
        "unified_ticket": full_ticket_text,
        "telemetry_data": telemetry_data,
    }
