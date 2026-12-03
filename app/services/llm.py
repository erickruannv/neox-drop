"""Cliente mínimo da API Gemini (REST via httpx, sem SDK extra)."""

import math

from httpx import AsyncClient

from app.core.config import Settings
from app.core.exceptions import ServiceUnavailable

API = "https://generativelanguage.googleapis.com/v1beta/models"


def _headers(settings: Settings) -> dict:
    if not settings.gemini_api_key:
        raise ServiceUnavailable()
    return {
        "x-goog-api-key": settings.gemini_api_key.get_secret_value(),
        "Content-Type": "application/json",
    }


def normalize(vector: list[float]) -> list[float]:
    # Abaixo de 3072 dimensões o gemini-embedding-001 não devolve vetor normalizado.
    norm = math.sqrt(sum(v * v for v in vector))
    if not norm:
        raise ServiceUnavailable()
    return [v / norm for v in vector]


async def embed(settings: Settings, texts: list[str], task_type: str) -> list[list[float]]:
    """task_type: RETRIEVAL_DOCUMENT para indexar, RETRIEVAL_QUERY para perguntas."""
    model = f"models/{settings.gemini_embedding_model}"
    vectors: list[list[float]] = []
    async with AsyncClient(timeout=settings.rag_timeout_seconds) as http:
        for start in range(0, len(texts), 100):  # limite de 100 por lote da API
            batch = texts[start : start + 100]
            response = await http.post(
                f"{API}/{settings.gemini_embedding_model}:batchEmbedContents",
                json={
                    "requests": [
                        {
                            "model": model,
                            "content": {"parts": [{"text": text}]},
                            "taskType": task_type,
                            "outputDimensionality": settings.rag_embedding_dimensions,
                        }
                        for text in batch
                    ]
                },
                headers=_headers(settings),
            )
            response.raise_for_status()
            items = response.json().get("embeddings", [])
            if len(items) != len(batch):
                raise ServiceUnavailable()
            for item in items:
                values = item.get("values", [])
                if len(values) != settings.rag_embedding_dimensions:
                    raise ServiceUnavailable()
                vectors.append(normalize(values))
    return vectors


async def generate(settings: Settings, system: str, prompt: str) -> str:
    async with AsyncClient(timeout=settings.rag_timeout_seconds) as http:
        response = await http.post(
            f"{API}/{settings.gemini_chat_model}:generateContent",
            json={
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            },
            headers=_headers(settings),
        )
        response.raise_for_status()
        data = response.json()
    candidates = data.get("candidates") or []
    parts = (candidates[0].get("content") or {}).get("parts", []) if candidates else []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    if not text:
        raise ServiceUnavailable()
    return text
