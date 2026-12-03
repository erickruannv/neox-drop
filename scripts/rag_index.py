"""Indexa produtos ativos do MongoDB e os guias de knowledge/ no banco vetorial (pgvector).

Só gera embedding do que mudou (hash do conteúdo) e remove do índice o que não existe mais.
Uso: APP_ENV=test TEST_CONNECTIONS_ENABLED=true uv run --locked python -m scripts.rag_index
"""

import asyncio
import json

from pydantic import ValidationError

from app.core.config import Settings
from app.db.mongodb import mongodb_client
from app.services.rag import reindex_all


async def run(settings: Settings) -> dict:
    async with mongodb_client(settings) as client:
        return await reindex_all(settings, client[settings.mongodb_database]["products"])


def main() -> int:
    try:
        settings = Settings()
    except ValidationError:
        print("Configuração inválida; revise as variáveis sem expor seus valores.")
        return 2
    if not settings.rag_enabled or not settings.mongodb_uri:
        print(
            "Recusado: configure APP_ENV=test, TEST_CONNECTIONS_ENABLED=true, MONGODB_URI, "
            "SUPABASE_URL, SUPABASE_SECRET_KEY e GEMINI_API_KEY."
        )
        return 2
    print(json.dumps(asyncio.run(run(settings)), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
