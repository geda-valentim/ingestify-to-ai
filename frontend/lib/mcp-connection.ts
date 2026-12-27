/** How an MCP client connects to the transcription server. */

/** The name the server gets in the client. */
export const MCP_SERVER_NAME = "ingestify";

/** The command that registers the server in Claude Code, for every project of this computer. */
export function claudeCodeCommand(url: string, apiKey: string): string {
  return `claude mcp add --transport http --scope user ${MCP_SERVER_NAME} ${url} --header "X-API-Key: ${apiKey}"`;
}

/** Shown where the address of this installation is not known. */
export const EXAMPLE_MCP_URL = "https://ingestify.example.com/api/mcp";

/**
 * The MCP server of the installation this build talks to, or null when it cannot be told.
 * Only the proxy that serves the API under `/api` also serves `/api/mcp`; a build with
 * another address, or none, gets no guess: a real key goes to this address. For the same
 * reason plain http is accepted only on this computer.
 */
export function installationMcpUrl(apiUrl: string | undefined): string | null {
  if (!apiUrl || !URL.canParse(apiUrl)) return null;
  const { protocol, hostname, origin, pathname, username, password, search, hash } = new URL(apiUrl);
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(hostname);
  if (protocol !== "https:" && !(protocol === "http:" && local)) return null;
  if (username || password || search || hash) return null;
  const path = pathname.replace(/\/+$/, "");
  return path.endsWith("/api") ? `${origin}${path}/mcp` : null;
}
