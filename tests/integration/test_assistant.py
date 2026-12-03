from unittest.mock import AsyncMock

import httpx
import pytest

from app.core.config import Settings
from app.main import create_app
from app.services.catalog import products_collection

TOKEN = "n8n-" + "t" * 40
ANSWER = {"answer": "ok [1]", "sources": [], "timings": {"embeddingMs": 1}, "usedLlm": True}


@pytest.fixture
def rag_app(monkeypatch):
    app = create_app(
        Settings(
            _env_file=None,
            app_env="test",
            test_connections_enabled=True,
            cookie_secret="test-only-" * 8,
            supabase_url="https://example.supabase.co",
            supabase_secret_key="sb_secret_test",
            gemini_api_key="test-key",
            n8n_webhook_token=TOKEN,
            assistant_rate_limit_requests=3,
        )
    )

    async def products():
        yield object()

    app.dependency_overrides[products_collection] = products
    answer = AsyncMock(return_value=ANSWER)
    reindex = AsyncMock(
        return_value={
            "products": {"embedded": 1, "unchanged": 0, "removed": 0},
            "guides": {"embedded": 0, "unchanged": 5, "removed": 0},
        }
    )
    monkeypatch.setattr("app.services.rag.answer", answer)
    monkeypatch.setattr("app.services.rag.reindex_all", reindex)
    return app, answer, reindex


def client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test")


async def test_assistant_page_and_csrf_protected_question(rag_app):
    app, answer, _ = rag_app
    async with client(app) as http:
        page = await http.get("/assistente")
        assert page.status_code == 200
        assert "data-assistant" in page.text and "/static/js/assistant.js" in page.text
        token = http.cookies.get("neox_csrf")
        headers = {"Origin": app.state.settings.allowed_origin, "X-CSRF-Token": token}
        assert (
            await http.post("/api/assistente", json={"question": "tem tênis verde?"})
        ).status_code == 403
        response = await http.post(
            "/api/assistente", headers=headers, json={"question": "tem tênis verde?"}
        )
        assert response.status_code == 200, response.text
        assert response.json() == ANSWER
        assert answer.await_args.args[2] == "tem tênis verde?"
        too_long = await http.post("/api/assistente", headers=headers, json={"question": "x" * 501})
        assert too_long.status_code == 422


async def test_assistant_has_its_own_rate_limit(rag_app):
    app, _, _ = rag_app
    async with client(app) as http:
        await http.get("/assistente")
        headers = {
            "Origin": app.state.settings.allowed_origin,
            "X-CSRF-Token": http.cookies.get("neox_csrf"),
        }
        codes = [
            (
                await http.post("/api/assistente", headers=headers, json={"question": "oi?"})
            ).status_code
            for _ in range(4)
        ]
        assert codes == [200, 200, 200, 429]
        assert (await http.get("/api/products/x")).status_code != 429  # limite geral separado


async def test_n8n_endpoints_require_token(rag_app):
    app, answer, reindex = rag_app
    async with client(app) as http:
        assert (await http.post("/api/integracoes/n8n/reindexar")).status_code == 401
        wrong = {"X-N8N-Token": "x" * 44}
        assert (await http.post("/api/integracoes/n8n/reindexar", headers=wrong)).status_code == 401
        ok = {"X-N8N-Token": TOKEN}
        response = await http.post("/api/integracoes/n8n/reindexar", headers=ok)
        assert response.status_code == 200 and response.json()["products"]["embedded"] == 1
        response = await http.post(
            "/api/integracoes/n8n/perguntar", headers=ok, json={"question": "como comprar?"}
        )
        assert response.status_code == 200 and response.json()["answer"] == "ok [1]"


async def test_n8n_disabled_without_token():
    app = create_app(Settings(_env_file=None))
    async with client(app) as http:
        response = await http.post(
            "/api/integracoes/n8n/perguntar",
            headers={"X-N8N-Token": "a" * 40},
            json={"question": "oi?"},
        )
        assert response.status_code == 401


async def test_admin_reindex_requires_admin(rag_app):
    app, _, reindex = rag_app
    async with client(app) as http:
        assert (await http.post("/api/admin/rag/reindex")).status_code in {401, 403}
    reindex.assert_not_awaited()


async def test_page_explains_missing_configuration():
    app = create_app(Settings(_env_file=None, cookie_secret="test-only-" * 8))
    async with client(app) as http:
        page = await http.get("/assistente")
        assert page.status_code == 200 and "aguarda configuração" in page.text
