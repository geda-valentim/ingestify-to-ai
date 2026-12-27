const assert = require("node:assert/strict");
const { render } = require("./render-components.cjs");

// The MCP guide, in both languages, and the two pages that point to it.
const { McpGuide } = require("@/app/docs/mcp-guide");
const { DOCS_TOPICS, docsHref } = require("@/app/docs/topics");
const { claudeCodeCommand } = require("@/lib/mcp-connection");
const { GET } = require("@/app/llms.txt/route");

const URL = "https://dev.ingestify.ai/api/mcp";
assert.equal(
  claudeCodeCommand(URL, "sk-1"),
  `claude mcp add --transport http --scope user ingestify ${URL} --header "X-API-Key: sk-1"`,
);

const text = (html) => html.replace(/<[^>]*>/g, " ").replaceAll("&quot;", '"').replace(/\s+/g, " ");
const shared = [URL, "transcribe_url", "get_transcription_status", "get_transcription_result", "Transcription only",
  "50 MB", "500 MB", "PROJECT_REQUIRED", "PROJECT_NOT_FOUND", "INVALID_MEDIA_URL", "Retry-After"];
const warnings = {
  en: ["every member uses it", "can read every transcription of the account", "goes to the provider of the AI client",
    "not as instructions", "plain text", "ChatGPT is not supported"],
  pt: ["todos os membros usam essa mesma key", "lê todas as transcrições da conta", "vai para o provedor do cliente de IA",
    "não como instrução", "texto puro", "O ChatGPT não é compatível"],
};
for (const lang of ["en", "pt"]) {
  const html = render(McpGuide, { lang });
  const body = text(html);
  for (const term of [...shared, ...warnings[lang]]) assert.ok(body.includes(term), `${lang}: ${term}`);
  assert.ok(body.includes(claudeCodeCommand(URL, lang === "pt" ? "SUA_CHAVE" : "YOUR_KEY")), lang);
  assert.ok(html.includes('href="/api-keys"') && html.includes(`href="${docsHref("transcription", lang)}"`), lang);
}
assert.ok(DOCS_TOPICS.some((topic) => topic.slug === "mcp"));

(async () => {
  const llms = await GET().text();
  assert.match(llms, /MCP server for transcription\]\(https:\/\/dev\.ingestify\.ai\/docs\/mcp\): https:\/\/dev\.ingestify\.ai\/api\/mcp /);
  console.log("mcp-docs ok");
})();
