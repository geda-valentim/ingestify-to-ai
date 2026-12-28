// Loads .ts/.tsx files as they are ("@/" is the app root) and renders components to HTML.
// The public addresses are the ones of an installation that sets none.
delete process.env.NEXT_PUBLIC_API_URL;
delete process.env.NEXT_PUBLIC_SITE_URL;
const fs = require("node:fs");
const Module = require("node:module");
const path = require("node:path");
const ts = require("typescript");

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
require.extensions[".css"] = (module) => {
  module.exports = new Proxy({}, { get: (_, name) => String(name) });
};
const { createElement: h } = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const { QueryClient, QueryClientProvider } = require("@tanstack/react-query");

const client = new QueryClient();
exports.render = (type, props) =>
  renderToStaticMarkup(h(QueryClientProvider, { client }, h(type, props))).replaceAll("&#x27;", "'");
