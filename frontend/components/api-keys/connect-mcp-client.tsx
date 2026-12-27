import Link from "next/link";
import { CodeBlock } from "@/app/docs/code-block";
import { claudeCodeCommand, installationMcpUrl } from "@/lib/mcp-connection";

/** Next step after creating a transcription-only key: the command with the key in it. */
export function ConnectMcpClient({ apiKey }: { apiKey: string }) {
  const url = installationMcpUrl(process.env.NEXT_PUBLIC_API_URL);

  return (
    <div className="min-w-0 space-y-2">
      <p className="text-sm font-medium">{url ? "Connect Claude Code" : "Connect an AI client"}</p>
      {url && (
        <>
          <CodeBlock code={claudeCodeCommand(url, apiKey)} copyLabel="Copy connection command" />
          <p className="text-xs text-muted-foreground">
            The command contains your key: run it only on your own computer. It also stays in the terminal history.
          </p>
        </>
      )}
      <p className="text-xs text-muted-foreground">
        For claude.ai, limits and what the connection can read, see the{" "}
        <Link href="/docs/mcp" target="_blank" className="text-primary underline underline-offset-4">
          MCP guide (opens in a new tab)
        </Link>
        .
      </p>
    </div>
  );
}
