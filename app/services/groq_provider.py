"""Shared Groq client and model configuration for all hosted LLM tasks."""

import os
from functools import lru_cache

from groq import Groq

from database.postgres.config import settings

DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
FAST_GROQ_MODEL = "openai/gpt-oss-20b"
VISION_GROQ_MODEL = "qwen/qwen3.8-27b"


def get_groq_api_key() -> str:
    return (
        os.getenv("GROQ_API_KEY")
        or os.getenv("GROQ_KEY")
        or settings.GROQ_API_KEY
        or settings.GROQ_KEY
    )


@lru_cache(maxsize=1)
def get_groq_client() -> Groq:
    api_key = get_groq_api_key()
    if not api_key:
        raise RuntimeError("AI is unavailable because GROQ_API_KEY is not configured.")
    return Groq(api_key=api_key)


def resolve_groq_model(model: str | None = None) -> str:
    """Map legacy saved model selections to their Groq equivalents."""
    if not model or model in {
        "meta-llama/Llama-3.3-70B-Instruct",
        "deepseek-ai/DeepSeek-R1-Distill-Qwen-32B",
        "meta-llama/Llama-3.1-8B-Instruct",
        "llama-3-70b",
    }:
        return DEFAULT_GROQ_MODEL
    if model in {"openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"}:
        return model
    return DEFAULT_GROQ_MODEL
