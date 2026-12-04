# NEOX drop — E-commerce de tênis com banco poliglota + Assistente RAG

E-commerce/catálogo de tênis que usa três bancos de dados, cada um no caso de uso em que funciona
melhor, e um **assistente virtual com Banco de Dados Vetorial + RAG** (Retrieval-Augmented
Generation) que responde perguntas usando o catálogo e os guias da própria loja.

- **Vídeo da 3ª nota (Banco Vetorial + RAG):** _COLOQUE AQUI O LINK DO VÍDEO_
- Vídeo da entrega anterior (banco poliglota): https://youtu.be/koEEcLRoyHg
- **Repositório:** https://github.com/erickruannv/neox-drop

## Assistente RAG (3ª nota)

**Objetivo:** o cliente pergunta em linguagem natural ("tem tênis de camurça? como limpo?",
"qual o mais barato?", "como faço o pedido?") e recebe uma resposta gerada por IA **apenas com
base nos dados armazenados** da loja, com as fontes e a similaridade de cada trecho recuperado.

### Fluxo

```
INDEXAÇÃO (admin salva produto / script / n8n)
  MongoDB products ─┐                      Gemini gemini-embedding-001
  knowledge/*.md ───┴─► chunks de texto ──► (RETRIEVAL_DOCUMENT, 768 dim) ──► Supabase PostgreSQL
                                                                              pgvector: rag_documents
                                                                              índice HNSW (cosseno)
PERGUNTA (/assistente ou n8n)
  pergunta ─► embedding (RETRIEVAL_QUERY) ─► match_rag_documents: top-k por distância de cosseno
           ─► corta abaixo da similaridade mínima ─► produtos recuperados são RELIDOS no MongoDB
           ─► contexto numerado [1], [2]… ─► Gemini gera a resposta citando as fontes
           ─► tela mostra resposta + trechos recuperados + % de similaridade + tempos
```

### Requisitos do trabalho → onde estão

| Requisito | Implementação |
|---|---|
| 1. Banco de Dados Vetorial | PostgreSQL do Supabase com **pgvector**: tabela `rag_documents` (`vector(768)`), índice **HNSW** com `vector_cosine_ops` e função `match_rag_documents`. Migration: [`supabase/migrations/20261203190000_rag_pgvector.sql`](supabase/migrations/20261203190000_rag_pgvector.sql) |
| 2. Geração de embeddings | `gemini-embedding-001` com 768 dimensões, `taskType` diferente para documento e pergunta, vetores normalizados: [`app/services/llm.py`](app/services/llm.py) |
| 3. Recuperação semântica | Pergunta → embedding → top-k por similaridade de cosseno com corte mínimo: [`app/services/rag.py`](app/services/rag.py) (`retrieve`) e [`app/db/vector_store.py`](app/db/vector_store.py) |
| 4. RAG | Trechos recuperados viram o contexto numerado do prompt; o modelo só pode responder com ele e cita as fontes. Sem trecho acima do corte, a IA **não é chamada**: `rag.answer` |
| 5. Interface | Página **`/assistente`** (link "Assistente" no menu): resposta, fontes, barra de similaridade e o trecho exato usado como contexto |
| Bônus n8n | Workflow de exemplo incluído em [`n8n/`](n8n/neox-rag.workflow.json) (não demonstrado nesta entrega) |

### Base de conhecimento

- **Produtos ativos do MongoDB** (1 chunk por tênis: nome, marca, categoria, cor, preço, numerações
  em estoque e descrição).
- **Guias da loja** em [`knowledge/`](knowledge/): como comprar, numeração, cuidados e trocas
  (divididos por seção `##`, até 1.200 caracteres por chunk).

### Decisões de projeto

- **Vetor é índice, MongoDB é a fonte da verdade.** O texto indexado pode ficar velho; por isso,
  depois da busca vetorial, cada produto recuperado é relido no MongoDB (preço e estoque atuais).
  Produto excluído ou inativado depois da indexação é descartado do contexto.
- **pgvector separado da coleção `products`:** a coleção tem validação `additionalProperties: false`
  e o vetor de 768 números não faz parte do cadastro do produto. Também mantém o banco poliglota
  coerente: busca vetorial com SQL, índice HNSW e RLS no PostgreSQL.
- **Sincronização:** criar, editar ou excluir produto no painel atualiza o índice na hora (se a IA
  estiver fora, o produto é salvo do mesmo jeito e o script/n8n corrige depois). O hash do conteúdo
  evita gerar embedding de novo para o que não mudou.
- **Segurança:** `rag_documents` tem RLS e nenhuma permissão para `anon`/`authenticated`; só o
  backend (chave secret) lê e grava. `/api/assistente` exige token CSRF e tem limite próprio de
  10 perguntas/min por IP. As rotas do n8n exigem o cabeçalho `X-N8N-Token`. O prompt trata
  contexto e pergunta como dados (mitigação de prompt injection) e a interface usa `textContent`.
- **Limite do RAG:** perguntas de agregação ou ordenação ("o mais barato", "quantos tênis") não são
  semânticas. A busca recupera só os top-k (5) trechos, então a resposta compara apenas esses. O
  correto para esse tipo de pergunta é uma consulta estruturada no MongoDB (sort por `priceCents`),
  que pode ser adicionada como roteamento de intenção numa próxima versão.

## Arquitetura dos dados

| Banco | Serviço | O que guarda | Por que esse banco |
|---|---|---|---|
| **PostgreSQL** | Supabase (Auth + Database) | Usuários e sessões do admin (`auth.users`), perfil do administrador (`admin_profiles`) e configurações da loja, como o WhatsApp de pedidos (`store_settings`) | Dados relacionais e sensíveis: autenticação pronta, chaves estrangeiras e Row Level Security |
| **MongoDB** | MongoDB Atlas | Produtos (coleção `products`): nome, marca, descrição, preço em centavos, imagens, cor, numerações com estoque, destaque e créditos | Documento flexível: cada tênis tem lista de tamanhos, galeria e atributos opcionais sem tabelas extras |
| **PostgreSQL + pgvector** | Supabase | Chunks de texto e embeddings do assistente (`rag_documents`) | Busca por similaridade de cosseno com índice HNSW, no mesmo PostgreSQL, com RLS |
| **Redis** | Upstash | Últimos 5 tênis vistos e últimas 3 pesquisas de cada visitante (TTL de 7 dias); cache dos produtos (TTL de 5 min) | Dados temporários e de leitura rápida, com expiração automática |

```
Navegador ──► FastAPI (Python 3.13, Jinja2, Tailwind, JS)
                ├─► Supabase/PostgreSQL ─ login do admin, perfil, WhatsApp da loja,
                │                         banco vetorial do RAG (pgvector)
                ├─► Gemini API ────────── embeddings e geração de respostas
                ├─► MongoDB Atlas ─────── cadastro e consulta de produtos
                └─► Upstash Redis ─────── vistos recentemente, pesquisas recentes, cache
```

Se o Redis cair, a loja continua funcionando: só o histórico recente e o cache param. Preço e
estoque sempre vêm do MongoDB.

## Funcionalidades da loja (entrega anterior)

| Exigência | Onde está |
|---|---|
| Login seguro do administrador (Supabase) | `/admin/login`. Sessão em cookie HttpOnly, proteção CSRF, limite de tentativas e logout. `/admin/produtos` exige admin ativo em `admin_profiles` |
| Cadastro de produtos no MongoDB (nome, descrição, preço, imagem…) | Painel `/admin/produtos`. Inclui envio da foto do tênis, numerações com estoque e opções para **editar** e **excluir** |
| Catálogo com os produtos do MongoDB | Home `/` e catálogo `/tenis`, com busca e filtros por marca, categoria, tamanho e ordem. Produto novo aparece na hora |
| Redis: itens vistos recentemente | Seção "Vistos recentemente" na home (link **Recentes** no menu) e "Pesquisas recentes" ao clicar na busca |
| Carrinho (adicionar, remover, total) | Botão do carrinho no cabeçalho: escolha de tamanho, quantidade, remoção e subtotal |
| Botão Comprar → WhatsApp | "Pedir pelo WhatsApp" revalida preço e estoque no MongoDB e abre `wa.me` com a mensagem pronta, por exemplo: `Olá, gostaria de pedir: 2x Nike Dunk Low — tamanho BR 41 — R$ 1.599,80` … `Total: R$ 1.599,80` |

Extras: página de produto com galeria e visualização 3D (Sketchfab) do Air Max 95, layout
responsivo e testes automatizados.

## Tecnologias

- **Backend:** Python 3.13, FastAPI, Uvicorn, Pydantic, PyMongo (async), cliente REST do Upstash
- **Frontend:** templates Jinja2, Tailwind CSS v4, JavaScript sem framework
- **Bancos:** Supabase (PostgreSQL + Auth + pgvector), MongoDB Atlas, Upstash Redis
- **IA:** Gemini API (`gemini-embedding-001` para embeddings, Gemini Flash para respostas), via REST
- **Automação:** n8n (reindexação agendada e canal de chat)
- **Testes:** pytest (backend e contrato OpenAPI) e Playwright (interface e acessibilidade)

## Como executar

### 1. Pré-requisitos

- Python 3.13 e [uv](https://docs.astral.sh/uv/)
- Node.js 20+ e pnpm 10, usados só para compilar o CSS e rodar os testes de interface
- Contas gratuitas no Supabase, no MongoDB Atlas e no Upstash
- Chave gratuita da Gemini API no [Google AI Studio](https://aistudio.google.com/apikey)
- (Bônus) n8n, por exemplo `docker run -it --rm -p 5678:5678 n8nio/n8n`

### 2. Configurar os bancos

**Supabase (PostgreSQL + Auth)**
1. Crie um projeto e execute no SQL Editor a migration
   [`supabase/migrations/20261119105020_admin_profiles_rls.sql`](supabase/migrations/20261119105020_admin_profiles_rls.sql).
   Ela cria `admin_profiles` e `store_settings`, com RLS e permissões mínimas.
2. Em **Authentication → Users**, crie o usuário administrador.
3. Promova esse usuário (troque pelo UUID dele):
   ```sql
   insert into public.admin_profiles (user_id, display_name, role, is_active)
   values ('UUID-DO-USUARIO', 'Administrador', 'admin', true);
   ```
4. Configure o WhatsApp que recebe os pedidos (DDI + DDD + número, só dígitos):
   ```sql
   update public.store_settings set whatsapp_e164_digits = '5589999999999' where id = 1;
   ```
5. Em **Settings → API Keys**, copie a URL do projeto, a chave *publishable* e a chave *secret*.
   A secret é usada só no backend.

**MongoDB Atlas**
1. Crie um cluster gratuito (M0), um banco cujo nome termine em `_test` (ex.: `neox_drop_test`)
   e um usuário com acesso só a esse banco.
2. Em **Network Access**, libere apenas o IP da sua máquina.
3. Crie a coleção `products` com validação e os 6 índices definidos em
   [`mongo/products_schema.json`](mongo/products_schema.json):
   ```sh
   APP_ENV=test TEST_CONNECTIONS_ENABLED=true uv run --locked python -m scripts.seed_products --initialize --verify
   ```
   Também é possível criar pelo mongosh com [`mongo/products_schema.mongodb.js`](mongo/products_schema.mongodb.js).
4. Cadastre os produtos pelo painel admin. Os 9 tênis do catálogo apresentado estão em
   [`mongo/catalogo-academico.json`](mongo/catalogo-academico.json).

**Upstash Redis**
1. Crie um banco Redis gratuito e copie a **REST URL** e o **token de leitura e escrita**.
   Não há migration: as chaves são criadas pela aplicação.

**Banco vetorial (pgvector no Supabase)**
1. No SQL Editor, execute
   [`supabase/migrations/20261203190000_rag_pgvector.sql`](supabase/migrations/20261203190000_rag_pgvector.sql)
   (depois da migration anterior). Ela ativa a extensão `vector` e cria `rag_documents`, o índice
   HNSW e a função `match_rag_documents`.

### 3. Variáveis de ambiente

Copie [`.env.example`](.env.example) para `.env` e preencha:

```dotenv
APP_ENV=test
TEST_CONNECTIONS_ENABLED=true
ALLOWED_ORIGIN=http://127.0.0.1:8000
COOKIE_SECRET=            # gere com: python -c "import secrets; print(secrets.token_urlsafe(48))"
SUPABASE_URL=
SUPABASE_KEY=             # chave publishable
SUPABASE_SECRET_KEY=      # chave secret, só backend (lê o WhatsApp da loja)
MONGODB_URI=              # mongodb+srv://… (com TLS)
MONGODB_DATABASE=neox_drop_test
UPSTASH_REDIS_REST_URL=
UPSTASH_REDIS_REST_TOKEN=
GEMINI_API_KEY=           # Google AI Studio, só backend
GEMINI_CHAT_MODEL=gemini-3.8-flash   # troque se o modelo sair de linha
RAG_MIN_SIMILARITY=0.6    # corte de similaridade; calibre olhando a tela /assistente
N8N_WEBHOOK_TOKEN=        # opcional, 32+ caracteres: python -c "import secrets; print(secrets.token_urlsafe(32))"
```

O `.env` está no `.gitignore` e nunca deve ser enviado ao Git.

### 4. Instalar e rodar

```sh
uv sync --locked
pnpm install --frozen-lockfile
pnpm build
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Antes da primeira pergunta, indexe o catálogo e os guias no banco vetorial:

```sh
uv run --locked python -m scripts.rag_index
# {"products": {"embedded": 10, "unchanged": 0, "removed": 0}, "guides": {"embedded": 16, ...}}
```

Rodar de novo só gera embedding do que mudou. Abra http://127.0.0.1:8000/assistente para
perguntar. Painel admin: http://127.0.0.1:8000/admin/login.

Conferência no SQL Editor:

```sql
select source_type, count(*), vector_dims(min(embedding)) from public.rag_documents group by 1;
```

### 5. n8n (bônus)

Opcional, não demonstrado no vídeo.

1. Defina `N8N_WEBHOOK_TOKEN` no `.env` e reinicie a aplicação.
2. No n8n, **Import from file** → [`n8n/neox-rag.workflow.json`](n8n/neox-rag.workflow.json).
3. Crie uma credencial **Header Auth** com Name = `X-N8N-Token` e Value = o mesmo token, e selecione-a
   nos dois nós HTTP Request.
4. Ajuste a URL dos nós: `http://host.docker.internal:8000` (n8n em Docker) ou
   `http://127.0.0.1:8000` (n8n instalado na máquina). Com Docker no Linux, rode a aplicação com
   `--host 0.0.0.0` e o n8n com `--add-host=host.docker.internal:host-gateway`.
5. **Chat:** abra o chat do nó "Pergunta no chat" e pergunte; a resposta vem do RAG com as fontes.
   **Agendamento:** ative o workflow para reindexar a cada hora (ou execute o nó manualmente).
Para conferir as conexões sem alterar dados: `uv run --locked python -m scripts.check_connections`.

## Testes

```sh
uv run --locked pytest -q --ignore=tests/real   # backend, regras de negócio e contrato OpenAPI
pnpm test:ui                                     # interface (Playwright), sem acessar os bancos reais
```

Os testes em `tests/real` usam os bancos de verdade e só rodam com `RUN_REAL_INTEGRATION=1`.

## Estrutura

```
app/
  api/          rotas (páginas, catálogo, admin, checkout, recentes, assistente/n8n)
  services/     regras: catálogo/MongoDB, admin/Supabase, recentes/Redis, carrinho/WhatsApp,
                rag (indexação e resposta) e llm (Gemini)
  db/           conexões, incluindo vector_store (pgvector via PostgREST)
  schemas/      modelos Pydantic (validação de entrada e saída)
  templates/    páginas Jinja2
  static/       CSS, JS e imagens
supabase/       migration SQL (tabelas, RLS e permissões) e consultas de verificação
mongo/          validação e índices da coleção products, catálogo acadêmico
knowledge/      guias da loja usados como base de conhecimento do RAG
n8n/            workflow importável (reindexação agendada + chat)
scripts/        seed, diagnóstico e rag_index (indexação no banco vetorial)
docs/contracts/ contrato da API (openapi.json)
tests/          pytest (unit, integration, contract, real) e Playwright (e2e)
```

## Segurança e limites

- **IA e privacidade:** as perguntas são enviadas à API Gemini. No plano gratuito o Google pode
  usá-las para melhorar seus modelos; por isso o assistente avisa para não enviar dados pessoais.
- **Limites do RAG:** o assistente só sabe o que está no catálogo e em `knowledge/`. Perguntas fora
  disso recebem "não encontrei". O corte de similaridade (`RAG_MIN_SIMILARITY=0.6`) foi definido de
  forma empírica: perguntas fora do assunto ("Qual a capital da França?") davam ~0.51 e passavam
  no corte antigo de 0.5, enquanto as legítimas ficaram entre 0.62 e 0.74. Deve ser recalibrado se
  o modelo de embedding mudar.

- Não existe cadastro público de administrador: o acesso depende de uma linha ativa em `admin_profiles`.
- Senhas e tokens ficam só no Supabase e em cookies HttpOnly. Chaves ficam só no `.env` do servidor.
- O checkout não processa pagamento, não reserva estoque e não envia mensagem sozinho: ele gera o
  link do WhatsApp com o pedido e o cliente confirma o envio.
- Preços e estoques são fictícios, para fins acadêmicos. As fotos têm crédito e licença na página de cada produto.

Créditos e licenças das fotos e do modelo 3D: [docs/assets-licenses.md](docs/assets-licenses.md).
