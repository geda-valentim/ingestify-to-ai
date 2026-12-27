/** How an MCP client connects to the transcription server. */

/** The name the server gets in the client. */
export const MCP_SERVER_NAME = "ingestify";

/** The command that registers the server in Claude Code, for every project of this computer. */
export function claudeCodeCommand(url: string, apiKey: string): string {
  return `claude mcp add --transport http --scope user ${MCP_SERVER_NAME} ${url} --header "X-API-Key: ${apiKey}"`;
}

/**
 * The MCP server of the installation this build talks to, or null when it cannot be told.
 * Only the proxy that serves the API under `/api` also serves `/api/mcp`; a build with
 * another address, or none, gets no guess: the command carries a real key.
 */
export function installationMcpUrl(apiUrl: string | undefined): string | null {
  const base = (apiUrl ?? "").replace(/\/+$/, "");
  return /^https?:\/\/[^/]+(\/[^/]+)*\/api$/.test(base) ? `${base}/mcp` : null;
}
