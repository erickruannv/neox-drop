"""Formato das chamadas HTTP ao PostgREST (pgvector) e à API Gemini, sem rede."""

import json

import httpx
import pytest

from app.core.config import Settings
from app.core.exceptions import ServiceUnavailable
from app.db import vector_store
from app.services import llm


def settings():
    return Settings(
        _env_file=None,
        app_env="test",
        test_connections_enabled=True,
        supabase_url="https://proj.supabase.co",
        supabase_secret_key="sb_secret_abc",
        gemini_api_key="g-key",
    )


@pytest.fixture
def capture(monkeypatch):
    calls = []
    replies = []

    def handler(request):
        calls.append(request)
        return replies.pop(0) if replies else httpx.Response(204)

    original = httpx.AsyncClient

    def client(**kwargs):
        return original(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(vector_store, "AsyncClient", client)
    monkeypatch.setattr(llm, "AsyncClient", client)
    return calls, replies


async def test_match_calls_rpc_with_settings(capture):
    calls, replies = capture
    replies.append(httpx.Response(200, json=[{"id": "guide:a:0", "similarity": 0.9}]))
    rows = await vector_store.match_documents(settings(), [0.1, 0.2])
    request = calls[0]
    assert request.url.path == "/rest/v1/rpc/match_rag_documents"
    assert request.headers["apikey"] == "sb_secret_abc"
    assert "authorization" not in request.headers
    assert json.loads(request.content) == {
        "query_embedding": [0.1, 0.2],
        "match_count": 5,
        "min_similarity": 0.6,
    }
    assert rows[0]["id"] == "guide:a:0"


async def test_upsert_and_delete_shapes(capture):
    calls, _ = capture
    await vector_store.upsert_documents(settings(), [{"id": "guide:a:0"}])
    await vector_store.delete_documents(settings(), ["product:abc:0", "guide:x:1"])
    assert calls[0].url.params["on_conflict"] == "id"
    assert "merge-duplicates" in calls[0].headers["prefer"]
    assert calls[1].method == "DELETE"
    assert calls[1].url.params["id"] == 'in.("product:abc:0","guide:x:1")'
    with pytest.raises(ValueError):
        await vector_store.delete_documents(settings(), ['a"b'])


async def test_vector_store_refuses_without_config():
    with pytest.raises(ServiceUnavailable):
        await vector_store.match_documents(Settings(_env_file=None), [0.1])


async def test_embed_batches_and_normalizes(capture):
    calls, replies = capture
    replies.append(httpx.Response(200, json={"embeddings": [{"values": [3.0, 4.0] + [0.0] * 766}]}))
    [vector] = await llm.embed(settings(), ["tênis verde"], task_type="RETRIEVAL_QUERY")
    body = json.loads(calls[0].content)
    assert calls[0].url.path.endswith("/gemini-embedding-001:batchEmbedContents")
    assert calls[0].headers["x-goog-api-key"] == "g-key"
    assert body["requests"][0]["taskType"] == "RETRIEVAL_QUERY"
    assert body["requests"][0]["outputDimensionality"] == 768
    assert vector[:2] == [0.6, 0.8]


async def test_embed_rejects_wrong_dimension(capture):
    _, replies = capture
    replies.append(httpx.Response(200, json={"embeddings": [{"values": [1.0] * 10}]}))
    with pytest.raises(ServiceUnavailable):
        await llm.embed(settings(), ["x"], task_type="RETRIEVAL_QUERY")


async def test_generate_ignores_thoughts(capture):
    calls, replies = capture
    replies.append(
        httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "pensando", "thought": True},
                                {"text": "Resposta [1]"},
                            ]
                        }
                    }
                ]
            },
        )
    )
    text = await llm.generate(settings(), "sistema", "pergunta")
    body = json.loads(calls[0].content)
    assert body["systemInstruction"]["parts"][0]["text"] == "sistema"
    assert text == "Resposta [1]"
    replies.append(httpx.Response(200, json={"candidates": []}))
    with pytest.raises(ServiceUnavailable):
        await llm.generate(settings(), "s", "p")
