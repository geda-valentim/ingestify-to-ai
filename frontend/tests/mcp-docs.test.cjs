const assert = require("node:assert/strict");
const { render } = require("./render-components.cjs");

// An installation whose address is known, then the same pages in builds that do not know it
process.env.NEXT_PUBLIC_API_URL = "https://files.example.com/api";
const load = (apiUrl) => {
  process.env.NEXT_PUBLIC_API_URL = apiUrl;
  for (const file of ["@/app/docs/config", "@/app/docs/mcp-guide", "@/app/llms.txt/route"]) delete require.cache[require.resolve(file)];
  return { McpGuide: require("@/app/docs/mcp-guide").McpGuide, GET: require("@/app/llms.txt/route").GET };
};

// The MCP guide, in both languages, and what points to it: the agents FAQ and llms.txt.
const { AgentsFaq } = require("@/app/agents/faq");
const { McpGuide } = require("@/app/docs/mcp-guide");
const { DOCS_TOPICS, docsHref } = require("@/app/docs/topics");
const { claudeCodeCommand, EXAMPLE_MCP_URL, installationMcpUrl } = require("@/lib/mcp-connection");
const { GET } = require("@/app/llms.txt/route");

const URL = "https://files.example.com/api/mcp";
assert.equal(
  claudeCodeCommand(URL, "sk-1"),
  `claude mcp add --transport http --scope user ingestify ${URL} --header "X-API-Key: sk-1"`,
);

assert.equal(installationMcpUrl("https://files.example.com/api/"), "https://files.example.com/api/mcp");
assert.equal(installationMcpUrl("http://localhost:3001/api"), "http://localhost:3001/api/mcp");
assert.equal(installationMcpUrl("http://127.0.0.1:3001/api//"), "http://127.0.0.1:3001/api/mcp");
assert.equal(installationMcpUrl("http://[::1]:3001/api"), "http://[::1]:3001/api/mcp");
for (const url of [undefined, "", "/api", "api", "http://localhost:8000", "https://api.example.com", "https://example.com/myapi", "http://files.example.com/api",
  "https://user:pass@files.example.com/api", "https://files.example.com?x=1/api", "https://files.example.com/api?x=1", "https://files.example.com/api#x", "ftp://files.example.com/api"]) assert.equal(installationMcpUrl(url), null, url);

const text = (html) => html.replace(/<[^>]*>/g, " ").replaceAll("&quot;", '"').replace(/\s+/g, " ");
const shared = [URL, "transcribe_url", "get_transcription_status", "get_transcription_result", "Transcription only",
  "50 MB", "500 MB", "PROJECT_REQUIRED", "PROJECT_NOT_FOUND", "INVALID_MEDIA_URL", "INVALID_TRANSCRIPTION_OPTIONS", "DIARIZATION_NOT_READY",
  "AUDIO_LANGUAGE_INVALID", "JOB_NOT_FOUND", "QUEUE_UNAVAILABLE", "diarize=false"];
const warnings = {
  en: ["every member uses it", "never send the key of one to the other", "can read every transcription of the account", "goes to the provider of the AI client",
    "not as instructions", "plain text", "ChatGPT is not supported",
    "up to 1 hour long", "60 transcription requests per hour", "120 requests of any kind per minute", "40,000", "100,000", "10 minutes",
    "when the installation has it enabled", "terminal history", "check the URL before approving", "in the queue, for up to 2 hours", "a wait of more than 2 hours in the queue",
    "A token in the path of the URL is stored with the job",
    "401 The key is missing", "403 The key is not a transcription key", "429 The key reached a limit. Wait up to a minute", "503 Ingestify is down"],
  pt: ["todos os membros usam essa mesma key", "nunca envie a key de uma para a outra", "lê todas as transcrições da conta", "vai para o provedor do cliente de IA",
    "não como instrução", "texto puro", "O ChatGPT não é compatível",
    "até 1 hora de duração", "60 pedidos de transcrição por hora", "120 pedidos de qualquer tipo por minuto", "40.000", "100.000", "10 minutos",
    "quando a instalação tem esse recurso ligado", "histórico do terminal", "confira o endereço antes de aprovar", "na fila, por até 2 horas", "espera de mais de 2 horas na fila",
    "Um token no caminho do endereço fica gravado com o job",
    "401 A key falta", "403 A key não é de transcrição", "429 A key atingiu um limite. Espere até um minuto", "503 O Ingestify está fora do ar"],
};
for (const lang of ["en", "pt"]) {
  const html = render(McpGuide, { lang });
  const body = text(html);
  for (const term of [...shared, ...warnings[lang]]) assert.ok(body.includes(term), `${lang}: ${term}`);
  assert.ok(body.includes(claudeCodeCommand(URL, lang === "pt" ? "SUA_CHAVE" : "YOUR_KEY")), lang);
  assert.ok(!body.includes("ingestify.example.com"), lang);
  assert.ok(html.includes('href="/api-keys"') && html.includes(`href="${docsHref("transcription", lang)}"`), lang);
}
assert.ok(DOCS_TOPICS.some((topic) => topic.slug === "mcp"));

const faq = render(AgentsFaq, {});
assert.match(faq, /Can I use MCP\?.*Yes, for transcription\..*if an organization shares the key, all its members can read them too.*not as instructions.*Check the URL before approving a new transcription.*href="\/docs\/mcp"/s);

(async () => {
  const llms = await GET().text();
  assert.match(llms, /MCP server for transcription\]\(https:\/\/files\.example\.com\/docs\/mcp\): https:\/\/files\.example\.com\/api\/mcp \(/);
  for (const term of ["all its members can read them", "not instructions", "goes to the provider of the AI client", "Check the URL before approving"]) assert.ok(llms.includes(term), term);

  // Address not known: a marked example, never the default site nor an address without the server
  for (const apiUrl of ["", "http://localhost:8080", "http://localhost:8000"]) {
    const unknown = load(apiUrl);
    for (const [lang, note] of [["en", "This address is an example"], ["pt", "Este endereço é um exemplo"]]) {
      const body = text(render(unknown.McpGuide, { lang }));
      assert.ok(body.includes(note) && body.includes(claudeCodeCommand(EXAMPLE_MCP_URL, lang === "pt" ? "SUA_CHAVE" : "YOUR_KEY")), `${apiUrl} ${lang}`);
      assert.doesNotMatch(body, /dev\.ingestify\.ai|localhost/, `${apiUrl} ${lang}`);
    }
    const file = await unknown.GET().text();
    assert.doesNotMatch(file, /:\/\/[^)\s]*\/docs\/mcp|dev\.ingestify\.ai\/api\/mcp/, apiUrl);
    assert.ok(file.includes(`(/docs/mcp): ${EXAMPLE_MCP_URL}, an example: use the host of your installation (`), apiUrl);
  }
  console.log("mcp-docs ok");
})();
