-- NEOX drop: banco vetorial do assistente (RAG) com pgvector no PostgreSQL do Supabase.
-- Executar integralmente, uma vez, no SQL Editor, DEPOIS de 20261119105020_admin_profiles_rls.sql
-- (reaproveita neox_private.set_updated_at).
--
-- MongoDB continua sendo a fonte da verdade dos produtos. Esta tabela é só o ÍNDICE SEMÂNTICO:
-- texto do chunk + embedding (768 dimensões, gemini-embedding-001) + metadados.
begin;
create extension if not exists vector with schema extensions;

create table public.rag_documents (
  id text primary key check (id ~ '^(product|guide):[A-Za-z0-9-]+:[0-9]+$'),
  source_type text not null check (source_type in ('product', 'guide')),
  source_id text not null check (length(source_id) between 1 and 200),
  chunk_index integer not null check (chunk_index >= 0),
  title text not null check (length(btrim(title)) >= 1),
  content text not null check (length(content) between 1 and 8000),
  content_hash text not null check (content_hash ~ '^[0-9a-f]{64}$'),
  metadata jsonb not null default '{}'::jsonb,
  embedding extensions.vector(768) not null,
  updated_at timestamptz not null default now(),
  unique (source_type, source_id, chunk_index)
);

-- HNSW: índice de vizinhos aproximados (ANN) para distância de cosseno.
create index rag_documents_embedding_hnsw on public.rag_documents
  using hnsw (embedding extensions.vector_cosine_ops);
create index rag_documents_source on public.rag_documents (source_type, source_id);

create trigger rag_documents_updated before update on public.rag_documents
  for each row execute function neox_private.set_updated_at();

-- Sem política para anon/authenticated: só o backend (service_role / chave secret) acessa.
alter table public.rag_documents enable row level security;
revoke all on public.rag_documents from public, anon, authenticated, service_role;
grant select, insert, update, delete on public.rag_documents to service_role;

-- Busca semântica: os k vizinhos mais próximos (ORDER BY <=> LIMIT usa o HNSW) e,
-- depois, corte por similaridade mínima. similaridade = 1 - distância de cosseno.
create function public.match_rag_documents(
  query_embedding extensions.vector(768),
  match_count integer default 5,
  min_similarity double precision default 0.5
)
returns table (
  id text,
  source_type text,
  source_id text,
  chunk_index integer,
  title text,
  content text,
  metadata jsonb,
  similarity double precision
)
language sql stable security invoker set search_path = '' as $$
  select top.id, top.source_type, top.source_id, top.chunk_index, top.title, top.content,
         top.metadata, 1 - top.distance as similarity
  from (
    select d.id, d.source_type, d.source_id, d.chunk_index, d.title, d.content, d.metadata,
           d.embedding operator(extensions.<=>) query_embedding as distance
    from public.rag_documents d
    order by d.embedding operator(extensions.<=>) query_embedding
    limit least(greatest(match_count, 1), 20)
  ) top
  where 1 - top.distance >= min_similarity
  order by top.distance;
$$;
revoke all on function public.match_rag_documents(extensions.vector, integer, double precision)
  from public, anon, authenticated;
grant execute on function public.match_rag_documents(extensions.vector, integer, double precision)
  to service_role;
commit;

-- Conferência rápida depois de indexar (scripts.rag_index):
--   select source_type, count(*), vector_dims(min(embedding)) from public.rag_documents group by 1;
