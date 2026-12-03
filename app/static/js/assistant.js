// Assistente RAG: POST /api/assistente e exibe resposta + trechos recuperados com a similaridade.
// Todo conteúdo vindo do servidor entra por textContent (nunca innerHTML).

const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content ?? "";
const MESSAGES = {
  403: "Sessão expirada. Recarregue a página e tente de novo.",
  422: "Escreva uma pergunta entre 3 e 500 caracteres.",
  429: "Muitas perguntas seguidas. Aguarde um minuto.",
  503: "Assistente indisponível no momento (banco vetorial ou IA não configurados).",
};

const root = document.querySelector("[data-assistant]");
if (root) {
  const $ = (s) => root.querySelector(s);
  const form = $("[data-assistant-form]");
  const input = form.querySelector("input");
  const submit = $("[data-assistant-submit]");
  const status = $("[data-assistant-status]");
  const result = $("[data-assistant-result]");
  const sourcesWrap = $("[data-assistant-sources-wrap]");
  const sources = $("[data-assistant-sources]");

  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };

  function renderSource(s) {
    const item = el("li", "rounded-2xl bg-white p-4 ring-1 ring-ink/10");
    const head = el("div", "flex flex-wrap items-center gap-2");
    head.append(
      el("span", "rounded-full bg-ink px-2.5 py-0.5 text-xs font-bold text-paper", `[${s.n}]`),
      el("span", "rounded-full bg-lime px-2.5 py-0.5 text-xs font-bold text-ink", s.type === "product" ? "Produto (MongoDB)" : "Guia da loja"),
      el("span", "text-xs font-semibold text-muted", `similaridade ${(s.similarity * 100).toFixed(1)}%`),
    );
    const title = s.url ? el("a", "mt-2 block font-bold underline", s.title) : el("p", "mt-2 font-bold", s.title);
    if (s.url) title.href = s.url;
    const meter = el("div", "mt-2 h-1.5 w-full rounded-full bg-ink/10");
    const bar = el("div", "h-1.5 rounded-full bg-coral");
    bar.style.width = `${Math.max(0, Math.min(1, s.similarity)) * 100}%`;
    meter.append(bar);
    const details = el("details", "mt-2 text-sm");
    details.append(el("summary", "cursor-pointer text-muted", "Ver trecho usado como contexto"), el("pre", "mt-2 whitespace-pre-wrap font-sans", s.content));
    item.append(head, title, meter, details);
    return item;
  }

  async function ask(question) {
    if (submit.disabled) return;
    submit.disabled = true;
    status.textContent = "Buscando no banco vetorial e gerando resposta…";
    result.hidden = true;
    sourcesWrap.hidden = true;
    try {
      const res = await fetch("/api/assistente", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf() },
        body: JSON.stringify({ question }),
      });
      if (!res.ok) throw new Error(MESSAGES[res.status] ?? "Não foi possível responder agora.");
      const data = await res.json();
      $("[data-assistant-answer]").textContent = data.answer;
      const t = data.timings ?? {};
      $("[data-assistant-timings]").textContent =
        `Embedding ${t.embeddingMs ?? "–"} ms · busca vetorial ${t.vectorSearchMs ?? "–"} ms · ` +
        (data.usedLlm ? `geração ${t.generationMs ?? "–"} ms · ${data.sources.length} trecho(s) no contexto` : "nenhum trecho acima da similaridade mínima: IA não foi chamada");
      sources.replaceChildren(...data.sources.map(renderSource));
      result.hidden = false;
      sourcesWrap.hidden = data.sources.length === 0;
      status.textContent = "";
    } catch (error) {
      status.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const question = input.value.trim();
    if (question.length >= 3) ask(question);
  });
  root.querySelectorAll("[data-assistant-suggestion]").forEach((button) =>
    button.addEventListener("click", () => {
      input.value = button.textContent.trim();
      ask(input.value);
    }),
  );
}
