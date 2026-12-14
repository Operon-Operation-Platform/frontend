"""Hugging Face Inference API access for Sentence Transformer embeddings."""

import os
from typing import Any

import numpy as np
from huggingface_hub import InferenceClient

EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
HF_REQUEST_TIMEOUT_SECONDS = float(os.getenv("HF_REQUEST_TIMEOUT_SECONDS", "30"))


def get_hf_client() -> InferenceClient:
    token = os.getenv("HF_TOKEN") or os.getenv("HUGGING_FACE_API_KEY")
    if not token:
        raise RuntimeError("Embeddings are unavailable because HF_TOKEN is not configured.")
    return InferenceClient(
        provider="hf-inference",
        api_key=token,
        timeout=HF_REQUEST_TIMEOUT_SECONDS,
    )


def embed_texts(texts: list[str], model: str = EMBEDDING_MODEL) -> np.ndarray:
    """Create Sentence Transformer embeddings remotely and return a 2-D float array."""
    if not texts:
        return np.empty((0, 0), dtype=float)

    embeddings: Any = get_hf_client().feature_extraction(texts, model=model)
    result = np.asarray(embeddings, dtype=float)
    return result[np.newaxis, :] if result.ndim == 1 else result
