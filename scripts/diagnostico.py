"""Diagnóstico de cada serviço com a causa provável. Somente leitura; nunca imprime chaves.

Uso: uv run --locked python -m scripts.diagnostico
"""

import asyncio
import sys

import httpx
from pydantic import ValidationError
from pymongo import AsyncMongoClient
from pymongo.errors import ConfigurationError, OperationFailure, ServerSelectionTimeoutError

from app.core.config import Settings

OK, FAIL = "OK  ", "ERRO"


def line(status: str, service: str, message: str) -> bool:
    print(f"[{status}] {service:<22} {message}")
    return status == OK


async def check_mongo(s: Settings) -> bool:
    name = "MongoDB Atlas"
    if not s.mongodb_uri:
        return line(FAIL, name, "MONGODB_URI vazio no .env")
    uri = s.mongodb_uri.get_secret_value()
    if "<db_password>" in uri or "<password>" in uri:
        return line(FAIL, name, "troque <db_password> pela senha do usuario do banco (sem < >)")
    try:
        client = AsyncMongoClient(uri, serverSelectionTimeoutMS=8000, connectTimeoutMS=8000)
        db = client[s.mongodb_database]
        await db.command("ping")
        count = await db["products"].count_documents({})
        await client.close()
    except OperationFailure as exc:
        if exc.code in {18, 8000}:
            return line(FAIL, name, "usuario ou senha errados (Atlas > Database Access)")
        return line(FAIL, name, f"sem permissao no banco {s.mongodb_database} (codigo {exc.code})")
    except ServerSelectionTimeoutError:
        return line(
            FAIL,
            name,
            "nao alcancou o cluster: libere seu IP (Atlas > Network Access > Add Current IP) "
            "ou o cluster esta pausado (Atlas > Clusters > Resume)",
        )
    except ConfigurationError:
        return line(FAIL, name, "URI mal formada: copie de novo em Connect > Drivers")
    if count == 0:
        return line(
            FAIL, name, f"conectou, mas {s.mongodb_database}.products esta vazia ou nao existe"
        )
    return line(OK, name, f"{count} produto(s) em {s.mongodb_database}.products")


async def check_supabase(s: Settings, http: httpx.AsyncClient) -> bool:
    name = "Supabase (Auth)"
    if not s.supabase_url or not s.supabase_key:
        return line(FAIL, name, "SUPABASE_URL ou SUPABASE_KEY vazio")
    base = s.supabase_url.get_secret_value().rstrip("/")
    try:
        r = await http.get(
            f"{base}/auth/v1/settings", headers={"apikey": s.supabase_key.get_secret_value()}
        )
    except httpx.HTTPError:
        return line(FAIL, name, "SUPABASE_URL errada (use https://xxxx.supabase.co)")
    if r.status_code in {401, 403}:
        return line(FAIL, name, "SUPABASE_KEY errada: use a chave publishable")
    if r.status_code != 200:
        return line(FAIL, name, f"resposta inesperada HTTP {r.status_code}")
    return line(OK, name, "URL e chave publishable validas")


async def check_pgvector(s: Settings, http: httpx.AsyncClient) -> bool:
    name = "Supabase pgvector"
    if not s.supabase_url or not s.supabase_secret_key:
        return line(FAIL, name, "SUPABASE_SECRET_KEY vazio")
    secret = s.supabase_secret_key.get_secret_value()
    headers = {"apikey": secret}
    if not secret.startswith("sb_secret_"):
        headers["Authorization"] = f"Bearer {secret}"
    base = s.supabase_url.get_secret_value().rstrip("/")
    try:
        r = await http.get(
            f"{base}/rest/v1/rag_documents",
            params={"select": "id", "limit": "1"},
            headers=headers,
        )
    except httpx.HTTPError:
        return line(FAIL, name, "SUPABASE_URL errada")
    if r.status_code in {401, 403}:
        return line(FAIL, name, "SUPABASE_SECRET_KEY errada: use a chave secret (sb_secret_...)")
    if r.status_code == 404:
        return line(FAIL, name, "tabela rag_documents nao existe: rode a migration rag_pgvector")
    if r.status_code != 200:
        return line(FAIL, name, f"resposta inesperada HTTP {r.status_code}")
    return line(OK, name, "tabela rag_documents acessivel")


async def check_redis(s: Settings, http: httpx.AsyncClient) -> bool:
    name = "Upstash Redis"
    if not s.upstash_redis_rest_url or not s.upstash_redis_rest_token:
        return line(FAIL, name, "UPSTASH_REDIS_REST_URL ou _TOKEN vazio")
    try:
        r = await http.get(
            s.upstash_redis_rest_url.get_secret_value().rstrip("/") + "/ping",
            headers={"Authorization": f"Bearer {s.upstash_redis_rest_token.get_secret_value()}"},
        )
    except httpx.HTTPError:
        return line(FAIL, name, "URL errada (use https://xxxx.upstash.io)")
    if r.status_code in {401, 403}:
        return line(FAIL, name, "token errado (use o token normal, nao o read-only)")
    if r.status_code != 200:
        return line(FAIL, name, f"resposta inesperada HTTP {r.status_code}")
    return line(OK, name, "PING respondeu")


async def check_gemini(s: Settings, http: httpx.AsyncClient) -> bool:
    name = "Gemini API"
    if not s.gemini_api_key:
        return line(FAIL, name, "GEMINI_API_KEY vazio")
    headers = {"x-goog-api-key": s.gemini_api_key.get_secret_value()}
    base = "https://generativelanguage.googleapis.com/v1beta/models"
    try:
        r = await http.post(
            f"{base}/{s.gemini_embedding_model}:embedContent",
            json={
                "content": {"parts": [{"text": "teste"}]},
                "outputDimensionality": s.rag_embedding_dimensions,
            },
            headers=headers,
        )
        if r.status_code in {400, 401, 403}:
            return line(
                FAIL, name, f"chave recusada (HTTP {r.status_code}): gere outra"
            )
        if r.status_code == 429:
            return line(FAIL, name, "cota esgotada (HTTP 429): espere 1 minuto")
        if r.status_code != 200:
            return line(FAIL, name, f"embedding: HTTP {r.status_code}")
        g = await http.post(
            f"{base}/{s.gemini_chat_model}:generateContent",
            json={"contents": [{"role": "user", "parts": [{"text": "Responda apenas: ok"}]}]},
            headers=headers,
        )
    except httpx.HTTPError:
        return line(FAIL, name, "sem conexao com generativelanguage.googleapis.com")
    if g.status_code == 404:
        return line(
            FAIL,
            name,
            f"modelo {s.gemini_chat_model} nao existe: troque GEMINI_CHAT_MODEL "
            "(ex.: gemini-flash-latest)",
        )
    if g.status_code != 200:
        return line(FAIL, name, f"geracao: HTTP {g.status_code}")
    return line(OK, name, f"embedding e {s.gemini_chat_model} respondendo")


async def main() -> int:
    try:
        s = Settings()
    except ValidationError as exc:
        fields = sorted({str(e["loc"][0]).upper() for e in exc.errors() if e["loc"]})
        print("[ERRO] .env invalido nestes campos: " + (", ".join(fields) or "(geral)"))
        print("       Dica: sem aspas, sem espaco depois do =, APP_ENV=test e")
        print("       TEST_CONNECTIONS_ENABLED=true, COOKIE_SECRET com 32+ caracteres.")
        return 2
    if s.app_env != "test" or not s.test_connections_enabled:
        print("[ERRO] .env precisa de APP_ENV=test e TEST_CONNECTIONS_ENABLED=true")
        return 2
    async with httpx.AsyncClient(timeout=15) as http:
        results = [
            await check_mongo(s),
            await check_supabase(s, http),
            await check_pgvector(s, http),
            await check_redis(s, http),
            await check_gemini(s, http),
        ]
    print("\nTudo certo!" if all(results) else "\nCorrija os itens [ERRO] e rode de novo.")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
