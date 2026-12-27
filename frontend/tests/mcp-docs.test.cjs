const assert = require("node:assert/strict");
const { render } = require("./render-components.cjs");

// The MCP guide, in both languages, and what points to it: the agents FAQ and llms.txt.
const { AgentsFaq } = require("@/app/agents/faq");
const { McpGuide } = require("@/app/docs/mcp-guide");
const { DOCS_TOPICS, docsHref } = require("@/app/docs/topics");
const { claudeCodeCommand, installationMcpUrl } = require("@/lib/mcp-connection");
const { GET } = require("@/app/llms.txt/route");

const URL = "https://dev.ingestify.ai/api/mcp";
assert.equal(
  claudeCodeCommand(URL, "sk-1"),
  `claude mcp add --transport http --scope user ingestify ${URL} --header "X-API-Key: sk-1"`,
);

assert.equal(installationMcpUrl("https://files.example.com/api/"), "https://files.example.com/api/mcp");
for (const url of [undefined, "", "/api", "http://localhost:8000", "https://api.example.com"]) assert.equal(installationMcpUrl(url), null, url);

const text = (html) => html.replace(/<[^>]*>/g, " ").replaceAll("&quot;", '"').replace(/\s+/g, " ");
const shared = [URL, "transcribe_url", "get_transcription_status", "get_transcription_result", "Transcription only",
  "50 MB", "500 MB", "PROJECT_REQUIRED", "PROJECT_NOT_FOUND", "INVALID_MEDIA_URL", "INVALID_TRANSCRIPTION_OPTIONS", "DIARIZATION_NOT_READY", "Retry-After"];
const warnings = {
  en: ["every member uses it", "never send the key of one to the other", "can read every transcription of the account", "goes to the provider of the AI client",
    "not as instructions", "plain text", "ChatGPT is not supported",
    "up to 1 hour long", "60 transcription requests per hour", "120 requests of any kind per minute", "40,000", "100,000", "10 minutes",
    "when the installation has it enabled", "terminal history"],
  pt: ["todos os membros usam essa mesma key", "nunca envie a key de uma para a outra", "lê todas as transcrições da conta", "vai para o provedor do cliente de IA",
    "não como instrução", "texto puro", "O ChatGPT não é compatível",
    "até 1 hora de duração", "60 pedidos de transcrição por hora", "120 pedidos de qualquer tipo por minuto", "40.000", "100.000", "10 minutos",
    "quando a instalação tem esse recurso ligado", "histórico do terminal"],
};
for (const lang of ["en", "pt"]) {
  const html = render(McpGuide, { lang });
  const body = text(html);
  for (const term of [...shared, ...warnings[lang]]) assert.ok(body.includes(term), `${lang}: ${term}`);
  assert.ok(body.includes(claudeCodeCommand(URL, lang === "pt" ? "SUA_CHAVE" : "YOUR_KEY")), lang);
  assert.ok(html.includes('href="/api-keys"') && html.includes(`href="${docsHref("transcription", lang)}"`), lang);
}
assert.ok(DOCS_TOPICS.some((topic) => topic.slug === "mcp"));

const faq = render(AgentsFaq, {});
assert.match(faq, /Can I use MCP\?.*Yes, for transcription\..*if an organization shares the key, all its members can read them too.*not as instructions.*href="\/docs\/mcp"/s);

(async () => {
  const llms = await GET().text();
  assert.match(llms, /MCP server for transcription\]\(https:\/\/dev\.ingestify\.ai\/docs\/mcp\): https:\/\/dev\.ingestify\.ai\/api\/mcp /);
  console.log("mcp-docs ok");
})();
