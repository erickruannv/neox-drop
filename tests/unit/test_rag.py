from unittest.mock import AsyncMock, MagicMock

import pytest
from bson import ObjectId

from app.core.config import Settings
from app.core.exceptions import ServiceUnavailable
from app.services import llm, rag


def settings(**extra):
    values = {
        "app_env": "test",
        "test_connections_enabled": True,
        "supabase_url": "https://example.supabase.co",
        "supabase_secret_key": "sb_secret_test",
        "gemini_api_key": "test-key",
        **extra,
    }
    return Settings(_env_file=None, **values)


def product(**extra):
    return {
        "_id": ObjectId(),
        "sku": "NEOX-1",
        "slug": "samba-og",
        "name": "Adidas Samba OG",
        "brand": "Adidas",
        "category": "Classics",
        "colorName": "Branco",
        "priceCents": 59990,
        "description": "Cabedal de couro e biqueira de camurça.",
        "active": True,
        "sizes": [
            {"sizeBR": 41, "stock": 0},
            {"sizeBR": 39, "stock": 2},
            {"sizeBR": 40, "stock": 1},
        ],
        **extra,
    }


def cursor(docs):
    found = MagicMock()
    found.to_list = AsyncMock(return_value=docs)
    return found


def test_rag_disabled_without_all_keys():
    assert settings().rag_enabled
    assert not Settings(_env_file=None).rag_enabled
    assert not settings(test_connections_enabled=False, app_env="local").rag_enabled


def test_product_text_uses_only_sizes_in_stock_and_brl():
    text = rag.product_text(product())
    assert "R$ 599,90" in text
    assert "Numerações em estoque (BR): 39, 40" in text
    assert "41" not in text.split("Numerações")[1].split("\n")[0]
    assert "esgotado" in rag.product_text(product(sizes=[{"sizeBR": 40, "stock": 0}]))


def test_markdown_split_by_section_and_size():
    text = "# Guia\n\n## A\nprimeiro\n\n## B\n" + ("x" * 700 + "\n\n") * 3
    chunks = rag.split_markdown(text, max_chars=1000)
    assert chunks[0] == ("Guia — A", "primeiro")
    assert [h for h, _ in chunks[1:]] == ["Guia — B"] * 3
    assert all(len(body) <= 1000 for _, body in chunks)


def test_knowledge_base_chunks_have_valid_ids():
    chunks = rag.guide_chunks()
    assert len(chunks) >= 8
    assert all(c["id"].startswith("guide:") and c["content"] for c in chunks)
    assert len({c["id"] for c in chunks}) == len(chunks)


def test_hash_changes_with_model():
    assert rag.content_hash(settings(), "a") != rag.content_hash(
        settings(gemini_embedding_model="outro-modelo"), "a"
    )


async def test_sync_only_embeds_changed_and_removes_stale(monkeypatch):
    s = settings()
    chunks = [
        {"id": "guide:a:0", "content": "igual"},
        {"id": "guide:a:1", "content": "novo"},
    ]
    stored = {"guide:a:0": rag.content_hash(s, "igual"), "guide:a:9": "f" * 64}
    embed = AsyncMock(return_value=[[1.0] * 768])
    upsert, delete = AsyncMock(), AsyncMock()
    monkeypatch.setattr(llm, "embed", embed)
    monkeypatch.setattr(rag.vector_store, "upsert_documents", upsert)
    monkeypatch.setattr(rag.vector_store, "delete_documents", delete)
    stats = await rag.sync_chunks(s, chunks, stored)
    assert stats == {"embedded": 1, "unchanged": 1, "removed": 1}
    assert embed.await_args.args[1] == ["novo"]
    assert embed.await_args.kwargs["task_type"] == "RETRIEVAL_DOCUMENT"
    assert [r["id"] for r in upsert.await_args.args[1]] == ["guide:a:1"]
    delete.assert_awaited_once_with(s, ["guide:a:9"])


async def test_answer_rereads_live_product_and_drops_inactive(monkeypatch):
    s = settings()
    live = product(priceCents=49990)
    gone = ObjectId()
    monkeypatch.setattr(llm, "embed", AsyncMock(return_value=[[0.1] * 768]))
    monkeypatch.setattr(
        rag.vector_store,
        "match_documents",
        AsyncMock(
            return_value=[
                {"source_type": "product", "source_id": str(live["_id"]), "similarity": 0.81},
                {"source_type": "product", "source_id": str(gone), "similarity": 0.7},
                {
                    "source_type": "guide",
                    "source_id": "x",
                    "title": "Guia",
                    "content": "c",
                    "similarity": 0.6,
                },
            ]
        ),
    )
    generate = AsyncMock(return_value="O Samba custa R$ 499,90 [1].")
    monkeypatch.setattr(llm, "generate", generate)
    collection = MagicMock(find=MagicMock(return_value=cursor([live])))
    result = await rag.answer(s, collection, "quanto custa o samba?\x00")
    assert result["usedLlm"] is True
    assert [h["n"] for h in result["sources"]] == [1, 2]
    assert result["sources"][0]["url"] == "/tenis/samba-og"
    prompt = generate.await_args.args[2]
    assert "R$ 499,90" in prompt  # preço atual do MongoDB, não o do índice
    assert "<pergunta>\nquanto custa o samba?\n</pergunta>" in prompt
    assert collection.find.call_args.args[0]["active"] is True


async def test_answer_without_hits_does_not_call_llm(monkeypatch):
    monkeypatch.setattr(llm, "embed", AsyncMock(return_value=[[0.1] * 768]))
    monkeypatch.setattr(rag.vector_store, "match_documents", AsyncMock(return_value=[]))
    generate = AsyncMock()
    monkeypatch.setattr(llm, "generate", generate)
    result = await rag.answer(settings(), MagicMock(), "qual a capital da França?")
    assert result == {
        "answer": rag.NO_CONTEXT_ANSWER,
        "sources": [],
        "timings": result["timings"],
        "usedLlm": False,
    }
    generate.assert_not_awaited()


async def test_answer_refuses_when_not_configured():
    with pytest.raises(ServiceUnavailable):
        await rag.answer(Settings(_env_file=None), MagicMock(), "oi tudo bem")


async def test_sync_product_failure_is_logged_not_raised(monkeypatch):
    monkeypatch.setattr(
        rag.vector_store, "stored_hashes", AsyncMock(side_effect=RuntimeError("down"))
    )
    await rag.sync_product(settings(), product())  # não deve levantar


def test_normalize():
    assert llm.normalize([3.0, 4.0]) == [0.6, 0.8]
    with pytest.raises(ServiceUnavailable):
        llm.normalize([0.0, 0.0])
