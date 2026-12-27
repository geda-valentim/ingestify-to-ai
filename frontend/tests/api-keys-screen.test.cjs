// Behind UTC: an API timestamp read as local time would keep a key alive for 3 more hours
process.env.TZ = "America/Sao_Paulo";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const Module = require("node:module");
const path = require("node:path");
const ts = require("typescript");

// The API keys components, rendered to HTML with the real code behind them ("@/" is the app root).
const root = path.join(__dirname, "..");
const resolve = Module._resolveFilename;
Module._resolveFilename = function (request, ...rest) {
  return resolve.call(this, request.startsWith("@/") ? path.join(root, request.slice(2)) : request, ...rest);
};
for (const extension of [".ts", ".tsx"]) {
  require.extensions[extension] = (module, file) => {
    const { outputText } = ts.transpileModule(fs.readFileSync(file, "utf8"), {
      fileName: file,
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true },
    });
    module._compile(outputText, file);
  };
}
const { createElement: h } = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const { QueryClient, QueryClientProvider } = require("@tanstack/react-query");
const { CreateApiKeyForm } = require("@/components/api-keys/create-api-key-form");
const { CreatedApiKey } = require("@/components/api-keys/created-api-key");
const { ApiKeyListItem } = require("@/components/api-keys/api-key-list-item");
const { EMPTY_API_KEY_DRAFT } = require("@/lib/api-key-create");
const { apiKeyCountLabel, apiKeyScopeLabel, isExpired } = require("@/lib/api-key-info");

const noop = () => {};
const client = new QueryClient();
const render = (type, props) =>
  renderToStaticMarkup(h(QueryClientProvider, { client }, h(type, props))).replaceAll("&#x27;", "'");
const form = (draft, props = {}) => render(CreateApiKeyForm, {
  draft: { ...EMPTY_API_KEY_DRAFT, name: "ci", ...draft },
  onChange: noop, projects: [], pending: false, error: null, onSubmit: noop, onCancel: noop, ...props,
});
const button = (html, label) => html.match(new RegExp(`<button[^>]*>${label}</button>`))[0];
const input = (html, id) => html.match(new RegExp(`<input[^>]*id="${id}"[^>]*>`))[0];
const disabled = (tag) => / disabled=""/.test(tag);

// Create: blocked, with the reason under the field, while the lifetime is invalid
const ERROR = "Enter a whole number of days from 1 to 365";
let html = form({});
assert.ok(!disabled(button(html, "Create Key")) && !html.includes(ERROR));
assert.match(input(html, "keyName"), /maxLength="100"/i);
for (const expiry of ["", "0", "366", "1.5"]) {
  html = form({ expiry });
  assert.ok(disabled(button(html, "Create Key")), expiry);
  assert.match(html, new RegExp(`id="expires-hint"[^>]*>${ERROR}<`));
  assert.match(input(html, "expires"), /aria-invalid="true"/);
  assert.doesNotMatch(html, /role="alert"/, "not announced at each key typed");
  assert.match(html, /<span role="status"[^>]*><\/span>/, "announced on leaving the field, not before");
}

// Access: full by default; transcription only warns who can read what and recommends a project
const SHARED = "Anyone who uses this key can read every transcription in your account.";
html = form({});
assert.equal((html.match(/type="radio"/g)).length, 2);
assert.ok(!html.includes(SHARED) && html.includes("Project (Optional)"));
// The option marked is the scope that goes in the request
const marked = (draft) => form(draft).match(/<input type="radio"[^>]*checked=""[^>]*\/><span[^>]*><span[^>]*>([^<]*)</)[1];
assert.equal(marked({ scope: null }), "Full access");
assert.equal(marked({ scope: "transcription" }), "Transcription only");
html = form({ scope: "transcription" });
assert.match(html, new RegExp(`<div role="status"><p[^>]*>${SHARED}[^<]*all of its members`));
assert.match(form({}), /<div role="status"><\/div>/);
assert.ok(html.includes("Project (Recommended)") && html.includes("We recommend a project"));
// Kept in place but hidden once there is a project, so that the button below does not move
const hint = (project) => form({ project }).match(/<p class="([^"]*)">Without a project/)[1].split(" ").includes("invisible");
assert.equal(hint(null), false);
assert.equal(hint({ id: null, name: "Calls" }), true);

// While sending, nothing changes and the form cannot be closed
html = form({}, { pending: true });
for (const tag of [button(html, "Creating..."), button(html, "Cancel"), input(html, "keyName"), input(html, "expires"), input(html, "keyProject"),
  html.match(/<fieldset[^>]*>/)[0]]) assert.ok(disabled(tag), tag);
assert.match(form({}, { error: "Nope" }), />Cancel<\/button><\/div><p role="alert"[^>]*>Nope</);

// Created: a key the API did not limit says so
const created = (scopeIgnored) => render(CreatedApiKey, { apiKey: "sk", scopeIgnored, onDismiss: noop });
assert.doesNotMatch(created(false), /full access/);
assert.match(created(true), /role="alert".*created it with full access/);

// List: scope badge and lifetime
const day = 86_400_000;
const at = (days) => new Date(Date.now() + days * day).toISOString().slice(0, 19); // naive UTC, as the API answers
const key = (fields) => ({ id: "k", name: "ci", is_active: true, created_at: at(-9), ...fields });
const item = (fields) => render(ApiKeyListItem, { apiKey: key(fields), projects: [], onRevoke: noop, revoking: false });
for (const fields of [{}, { scope: null }]) assert.match(item(fields), />Full access</);
assert.match(item({ scope: "transcription" }), />Transcription only</);
assert.doesNotMatch(item({ scope: "transcription" }), /Full access/);
assert.match(item({ scope: "unknown" }), />Unusable<.*and refuses it\. This may be temporary: reload the page.*If the message stays, revoke the key.*aria-label="Revoke ci"/);
assert.doesNotMatch(item({ scope: "unknown" }), /Full access/);
for (const scope of [undefined, null, "transcription", "search"]) assert.doesNotMatch(item({ scope }), /Unusable|refuses it/);
assert.equal(apiKeyScopeLabel("search"), "Scope: search");
assert.equal(apiKeyScopeLabel(""), "Scope: ");
assert.match(item({}), />Never expires</);
assert.match(item({ expires_at: at(5) }), />Expires in [45] days</);
assert.match(item({ expires_at: at(-1 / 24) }), />Expired<.*>Expired about 1 hour ago</);
assert.match(item({ expires_at: at(-2) }), />Expired<.*>Expired 2 days ago</);

const now = new Date("2026-01-10T00:00:00Z");
const parse = (value) => new Date(`${value}Z`);
assert.equal(isExpired(null, now), false);
assert.equal(apiKeyCountLabel([], now, parse), "0 active API key(s)");
assert.equal(
  apiKeyCountLabel([key({}), key({ expires_at: "2026-01-10T00:00:01" }), key({ expires_at: "2026-01-09T23:59:59" })], now, parse),
  "2 active API key(s), 1 expired",
);
assert.equal(apiKeyCountLabel([key({ scope: "transcription" }), key({ scope: "unknown" })], now, parse), "1 active API key(s), 1 unusable");
assert.equal(apiKeyCountLabel([key({ scope: "unknown", expires_at: "2026-01-09T23:59:59" })], now, parse), "0 active API key(s), 1 expired");

// Page wiring that only the browser runs
const page = fs.readFileSync(path.join(root, "app/api-keys/page.tsx"), "utf8");
assert.match(page, /isScopeIgnored\(request\.scope, data\)/);
assert.match(page, /\n\s*setDraft\(EMPTY_API_KEY_DRAFT\);/);
assert.match(page, /if \(createMutation\.isError\) createMutation\.reset\(\);/);
assert.match(page, /if \(!projectFound\) clearCreateError\(\);/);
assert.match(page, /setDraft\(\(current\) => \(\{ \.\.\.current, \.\.\.patch \}\)\);/);
assert.equal(page.match(/ clearCreateError\(\);/g).length, 3, "the API error goes on edit, on Cancel and on the header button");
assert.match(page, /disabled=\{createMutation\.isPending\}\s*>\s*<Plus/, "the header button cannot close the form while sending");
const formSource = fs.readFileSync(path.join(root, "components/api-keys/create-api-key-form.tsx"), "utf8");
assert.match(formSource, /onBlur=\{\(\) => setAnnounced\(error \?\? ""\)\}/);
console.log("api-keys-screen ok");
