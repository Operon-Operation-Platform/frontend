"""Review uploaded image/video frames and record a trace event for each frame."""

import time
from typing import Any, Dict

from agents.nodes.qwen_vision_node import process_ticket_image
from agents.state import GraphState
from database.postgres.database import get_db_ctx
from database.postgres.models import ExecutionStep


async def review_uploaded_media(run_id: str, payload: Dict[str, Any]) -> str:
    reviews = []
    for media_index, media in enumerate(payload.get("media_files") or []):
        frames = media.get("frames") or ([media.get("data_url")] if media.get("data_url") else [])
        for frame_index, frame in enumerate(frames, start=1):
            started = time.perf_counter()
            result = await process_ticket_image(GraphState(has_image=True, images=[frame]))
            review = result.get("image_text", "")
            reviews.append(review)
            label = media.get("name") or f"Media {media_index + 1}"
            if len(frames) > 1:
                label = f"{label} (frame {frame_index})"
            try:
                with get_db_ctx() as db:
                    db.add(ExecutionStep(
                        run_id=run_id,
                        step_name=f"Media review: {label}",
                        status="completed" if review else "failed",
                        input_state={"file_name": media.get("name"), "mime_type": media.get("type"), "frame": frame_index},
                        output_state={"review": review},
                        duration_ms=(time.perf_counter() - started) * 1000,
                    ))
                    db.commit()
            except Exception:
                pass
    return "\n\n".join(filter(None, reviews))
