import Link from "next/link";
import { CodeBlock } from "@/app/docs/code-block";
import { DOCS_MCP_URL } from "@/app/docs/config";
import { claudeCodeCommand } from "@/lib/mcp-connection";

/** Next step after creating a transcription-only key: the command with the key in it. */
export function ConnectMcpClient({ apiKey }: { apiKey: string }) {
  return (
    <div className="min-w-0 space-y-2">
      <p className="text-sm font-medium">Connect Claude Code</p>
      <CodeBlock code={claudeCodeCommand(DOCS_MCP_URL, apiKey)} copyLabel="Copy connection command" />
      <p className="text-xs text-muted-foreground">
        The command contains your key: run it only on your own computer. For claude.ai and what the connection can do,{" "}
        <Link href="/docs/mcp" target="_blank" className="text-primary underline underline-offset-4">
          read the MCP guide
        </Link>
        .
      </p>
    </div>
  );
}
