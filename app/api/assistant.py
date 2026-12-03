import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.core.exceptions import ApiFault
from app.core.security import require_csrf
from app.schemas.assistant import AssistantAnswer, AssistantRequest, ReindexResult
from app.services import rag
from app.services.admin import require_admin
from app.services.catalog import products_collection

# Fora do contrato OpenAPI aprovado da V1 (mesmo critério das páginas HTML).
router = APIRouter(include_in_schema=False)
Collection = Annotated[object, Depends(products_collection)]


@router.post(
    "/api/assistente",
    response_model=AssistantAnswer,
    dependencies=[Depends(require_csrf)],
)
async def ask(body: AssistantRequest, request: Request, response: Response, collection: Collection):
    response.headers["Cache-Control"] = "no-store"
    return await rag.answer(request.app.state.settings, collection, body.question)


@router.post(
    "/api/admin/rag/reindex",
    response_model=ReindexResult,
    dependencies=[Depends(require_admin), Depends(require_csrf)],
)
async def admin_reindex(request: Request, response: Response, collection: Collection):
    response.headers["Cache-Control"] = "no-store"
    return await rag.reindex_all(request.app.state.settings, collection)


# ---------- n8n: autenticação por token compartilhado, sem cookie (logo, sem CSRF) ----------


def require_n8n(request: Request) -> None:
    expected = request.app.state.settings.n8n_webhook_token
    token = request.headers.get("x-n8n-token", "")
    if (
        not expected
        or not token.isascii()
        or not secrets.compare_digest(token, expected.get_secret_value())
    ):
        raise ApiFault(401, "AUTHENTICATION_FAILED", "Autenticação necessária ou inválida.")


@router.post(
    "/api/integracoes/n8n/perguntar",
    response_model=AssistantAnswer,
    dependencies=[Depends(require_n8n)],
)
async def n8n_ask(body: AssistantRequest, request: Request, collection: Collection):
    return await rag.answer(request.app.state.settings, collection, body.question)


@router.post(
    "/api/integracoes/n8n/reindexar",
    response_model=ReindexResult,
    dependencies=[Depends(require_n8n)],
)
async def n8n_reindex(request: Request, collection: Collection):
    return await rag.reindex_all(request.app.state.settings, collection)
