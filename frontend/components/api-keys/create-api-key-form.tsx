"use client";

import { useState } from "react";
import {
  buildApiKeyRequest,
  expiryError,
  MAX_EXPIRY_DAYS,
  MAX_KEY_NAME_LENGTH,
  MIN_EXPIRY_DAYS,
  type ApiKeyDraft,
} from "@/lib/api-key-create";
import { cn } from "@/lib/utils";
import type { Project } from "@/types/api";
import type { APIKeyCreate, APIKeyScope } from "@/types/api-key";
import { ApiKeyProjectHelp } from "@/components/projects/api-key-project";
import { ProjectCombobox } from "@/components/projects/project-combobox";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

const ACCESS_OPTIONS: { scope: APIKeyScope | null; label: string; help: string }[] = [
  {
    scope: null,
    label: "Full access",
    help: "Does what your account can do through the API: every document, job, project and API key.",
  },
  {
    scope: "transcription",
    label: "Transcription only",
    help: "Creates transcriptions and reads the transcriptions of your account. Nothing else.",
  },
];

/** The form of a new key. The page holds the draft and sends the request. */
export function CreateApiKeyForm({
  draft,
  onChange,
  projects,
  pending,
  error,
  onSubmit,
  onCancel,
}: {
  draft: ApiKeyDraft;
  /** Only the fields that changed: the project field may answer after another one was edited. */
  onChange: (patch: Partial<ApiKeyDraft>, projectFound?: boolean) => void;
  projects: Project[];
  pending: boolean;
  /** What the API answered to the last attempt, already formatted. */
  error: string | null;
  onSubmit: (request: APIKeyCreate) => void;
  onCancel: () => void;
}) {
  const request = buildApiKeyRequest(draft);
  const transcriptionOnly = draft.scope === "transcription";

  return (
    <Card>
      <CardHeader>
        <CardTitle>Create New API Key</CardTitle>
        <CardDescription>API keys are used for programmatic access to the API</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-2">
          <Label htmlFor="keyName">Key Name</Label>
          <Input
            id="keyName"
            placeholder="e.g., Production Server"
            maxLength={MAX_KEY_NAME_LENGTH}
            value={draft.name}
            onChange={(e) => onChange({ name: e.target.value })}
            disabled={pending}
          />
        </div>
        <fieldset className="space-y-2" disabled={pending}>
          <legend className="text-sm font-medium leading-none">Access</legend>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {ACCESS_OPTIONS.map(({ scope, label, help }) => (
              <label
                key={label}
                className={cn(
                  "flex cursor-pointer items-start gap-2 rounded-md border p-3 transition-colors",
                  draft.scope === scope ? "border-primary bg-primary/5 ring-1 ring-primary" : "hover:bg-muted/50",
                  pending && "cursor-not-allowed opacity-50"
                )}
              >
                <input
                  type="radio"
                  name="keyAccess"
                  className="mt-0.5 shrink-0 accent-primary"
                  checked={draft.scope === scope}
                  onChange={() => onChange({ scope })}
                />
                <span className="min-w-0">
                  <span className="block text-sm font-medium">{label}</span>
                  <span className="mt-1 block text-xs text-muted-foreground">{help}</span>
                </span>
              </label>
            ))}
          </div>
          <p className="text-xs text-muted-foreground">The access cannot be changed after the key is created.</p>
          {/* Always mounted, so a screen reader hears the warning when it appears */}
          <div role="status">
            {transcriptionOnly && (
              <p className="rounded-md border border-amber-500/50 bg-amber-500/5 p-3 text-xs text-amber-700 dark:text-amber-400">
                Anyone who uses this key can read every transcription in your account. If you share it with an
                organization, that includes all of its members.
              </p>
            )}
          </div>
        </fieldset>
        <ExpiryField
          value={draft.expiry}
          onChange={(expiry) => onChange({ expiry })}
          disabled={pending}
        />
        <div className="space-y-2">
          <Label htmlFor="keyProject">Project ({transcriptionOnly ? "Recommended" : "Optional"})</Label>
          <ProjectCombobox
            id="keyProject"
            projects={projects}
            value={draft.project}
            onChange={(project, found) => onChange({ project }, found)}
            disabled={pending}
          />
          <ApiKeyProjectHelp />
          {transcriptionOnly && (
            <p className="text-xs text-muted-foreground">
              The project is only where new transcriptions are saved. It does not limit what the key can read.
            </p>
          )}
          {/* Hidden, not removed: leaving the project field for the button would move the button away */}
          <p className={cn("text-xs text-amber-700 dark:text-amber-400", draft.project && "invisible")}>
            {transcriptionOnly
              ? "We recommend a project: without one, every new transcription must send a project that already exists, or it is rejected."
              : "Without a project, every upload with this key must send one, or it is rejected."}
          </p>
        </div>
        <div className="flex gap-2">
          <Button onClick={() => request && onSubmit(request)} disabled={!request || pending}>
            {pending ? "Creating..." : "Create Key"}
          </Button>
          <Button variant="outline" onClick={onCancel} disabled={pending}>
            Cancel
          </Button>
        </div>
        {/* Below the buttons: they stay in place when it goes away */}
        {error && (
          <p role="alert" className="text-sm text-destructive whitespace-pre-line">
            {error}
          </p>
        )}
      </CardContent>
    </Card>
  );
}

function ExpiryField({
  value,
  onChange,
  disabled,
}: {
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
}) {
  const error = expiryError(value);
  // Seen at once, but announced only on leaving the field: not at each key typed.
  const [announced, setAnnounced] = useState("");

  return (
    <div className="space-y-2">
      <Label htmlFor="expires">Expires In (days)</Label>
      <Input
        id="expires"
        type="number"
        min={MIN_EXPIRY_DAYS}
        max={MAX_EXPIRY_DAYS}
        step={1}
        value={value}
        onChange={(e) => {
          setAnnounced("");
          onChange(e.target.value);
        }}
        onBlur={() => setAnnounced(error ?? "")}
        disabled={disabled}
        aria-invalid={!!error || undefined}
        aria-describedby="expires-hint"
      />
      <p id="expires-hint" className={cn("text-xs", error ? "text-destructive" : "text-muted-foreground")}>
        {error ?? "Leave at 30 days or set to 365 for long-term keys"}
      </p>
      <span role="status" className="sr-only">
        {announced}
      </span>
    </div>
  );
}
