"use client";

import { useState } from "react";
import { AlertTriangle, CheckCircle2, Copy } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { ConnectMcpClient } from "./connect-mcp-client";

/** The secret of a key just created, shown once. */
export function CreatedApiKey({
  apiKey,
  scope,
  scopeIgnored,
  onDismiss,
}: {
  apiKey: string;
  /** The access the API gave to the key. */
  scope?: string | null;
  /** The key was asked as transcription only and the API created it with full access. */
  scopeIgnored: boolean;
  onDismiss: () => void;
}) {
  const [copied, setCopied] = useState(false);

  const handleCopy = () => {
    navigator.clipboard.writeText(apiKey);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <Card className="border-green-500/50 bg-green-500/5">
      <CardHeader>
        <CardTitle className="text-green-600 dark:text-green-400 flex items-center gap-2">
          <CheckCircle2 className="h-5 w-5" />
          API Key Created Successfully
        </CardTitle>
        <CardDescription>
          Make sure to copy your API key now. You won&apos;t be able to see it again!
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {scopeIgnored && (
          <p
            role="alert"
            className="flex items-start gap-2 rounded-md border border-destructive/50 bg-destructive/5 p-3 text-sm text-destructive"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>
              This key was not limited to transcription: this server created it with full access to your account. Do not
              share it. Revoke it below if you need a limited key.
            </span>
          </p>
        )}
        <div className="flex gap-2">
          <Input value={apiKey} readOnly className="font-mono text-sm" />
          <Button onClick={handleCopy} variant="outline">
            {copied ? (
              <>
                <CheckCircle2 className="h-4 w-4 mr-2" />
                Copied
              </>
            ) : (
              <>
                <Copy className="h-4 w-4 mr-2" />
                Copy
              </>
            )}
          </Button>
        </div>
        {scope === "transcription" && <ConnectMcpClient apiKey={apiKey} />}
        <Button variant="outline" size="sm" onClick={onDismiss}>
          I&apos;ve saved my API key
        </Button>
      </CardContent>
    </Card>
  );
}
