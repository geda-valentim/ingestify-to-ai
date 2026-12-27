/** How an MCP client connects to the transcription server. */

/** The name the server gets in the client. */
export const MCP_SERVER_NAME = "ingestify";

/** The command that registers the server in Claude Code, for every project of this computer. */
export function claudeCodeCommand(url: string, apiKey: string): string {
  return `claude mcp add --transport http --scope user ${MCP_SERVER_NAME} ${url} --header "X-API-Key: ${apiKey}"`;
}
