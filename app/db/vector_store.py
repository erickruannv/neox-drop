"""Banco vetorial: tabela rag_documents (pgvector) no PostgreSQL do Supabase, via PostgREST.

Usa a chave secret do backend porque a tabela não tem nenhuma permissão para anon/authenticated.
"""

from httpx import AsyncClient

from app.core.config import Settings
from app.core.exceptions import ServiceUnavailable


def _headers(settings: Settings, **extra) -> dict:
    secret = settings.supabase_secret_key.get_secret_value()
    headers = {"apikey": secret, "Content-Type": "application/json", **extra}
    if not secret.startswith("sb_secret_"):
        headers["Authorization"] = f"Bearer {secret}"
    return headers


def _base(settings: Settings) -> str:
    if not settings.rag_enabled:
        raise ServiceUnavailable()
    return settings.supabase_url.get_secret_value().rstrip("/") + "/rest/v1"


async def match_documents(settings: Settings, embedding: list[float]) -> list[dict]:
    """Busca por similaridade de cosseno (operador <=> do pgvector) na função SQL."""
    async with AsyncClient(timeout=settings.request_timeout_seconds) as http:
        response = await http.post(
            f"{_base(settings)}/rpc/match_rag_documents",
            json={
                "query_embedding": embedding,
                "match_count": settings.rag_top_k,
                "min_similarity": settings.rag_min_similarity,
            },
            headers=_headers(settings),
        )
        response.raise_for_status()
        rows = response.json()
    if not isinstance(rows, list):
        raise ServiceUnavailable()
    return rows


async def stored_hashes(settings: Settings, source_type: str | None = None) -> dict[str, str]:
    """id → content_hash dos chunks já indexados (para não gerar embedding de novo à toa)."""
    params = {"select": "id,content_hash"}
    if source_type:
        params["source_type"] = f"eq.{source_type}"
    async with AsyncClient(timeout=settings.request_timeout_seconds) as http:
        response = await http.get(
            f"{_base(settings)}/rag_documents", params=params, headers=_headers(settings)
        )
        response.raise_for_status()
    return {row["id"]: row["content_hash"] for row in response.json()}


async def upsert_documents(settings: Settings, rows: list[dict]) -> None:
    if not rows:
        return
    async with AsyncClient(timeout=settings.rag_timeout_seconds) as http:
        response = await http.post(
            f"{_base(settings)}/rag_documents",
            params={"on_conflict": "id"},
            json=rows,
            headers=_headers(settings, Prefer="resolution=merge-duplicates,return=minimal"),
        )
        response.raise_for_status()


async def delete_documents(settings: Settings, ids: list[str]) -> None:
    if not ids:
        return
    # IDs gerados pelo backend (product:<ObjectId>:n / guide:<slug>:n). O ":" é reservado no
    # filtro in.() do PostgREST, por isso cada valor vai entre aspas duplas.
    if any('"' in i or "\\" in i for i in ids):
        raise ValueError("ID de documento inválido.")
    quoted = ",".join(f'"{i}"' for i in ids)
    async with AsyncClient(timeout=settings.request_timeout_seconds) as http:
        response = await http.delete(
            f"{_base(settings)}/rag_documents",
            params={"id": f"in.({quoted})"},
            headers=_headers(settings, Prefer="return=minimal"),
        )
        response.raise_for_status()


async def delete_source(settings: Settings, source_type: str, source_id: str) -> None:
    async with AsyncClient(timeout=settings.request_timeout_seconds) as http:
        response = await http.delete(
            f"{_base(settings)}/rag_documents",
            params={"source_type": f"eq.{source_type}", "source_id": f"eq.{source_id}"},
            headers=_headers(settings, Prefer="return=minimal"),
        )
        response.raise_for_status()
