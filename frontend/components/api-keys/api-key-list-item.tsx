import { formatDistanceToNow } from "date-fns";
import { Trash2 } from "lucide-react";
import { apiKeyScopeLabel, isExpired, isScopeUnreadable } from "@/lib/api-key-info";
import { parseApiDate } from "@/lib/utils";
import type { Project } from "@/types/api";
import type { APIKeyInfo } from "@/types/api-key";
import { ApiKeyProject } from "@/components/projects/api-key-project";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

const ago = (value: string) => formatDistanceToNow(parseApiDate(value), { addSuffix: true });

export function ApiKeyListItem({
  apiKey,
  projects,
  onRevoke,
  revoking,
}: {
  apiKey: APIKeyInfo;
  projects: Project[];
  onRevoke: () => void;
  revoking: boolean;
}) {
  const unreadable = isScopeUnreadable(apiKey.scope);
  const expired = isExpired(apiKey.expires_at ? parseApiDate(apiKey.expires_at) : null, new Date());

  return (
    <div className="flex items-start justify-between gap-2 p-4 border rounded-lg">
      <div className="flex-1 min-w-0 space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <p className="min-w-0 break-words font-medium">{apiKey.name}</p>
          <Badge
            variant={unreadable ? "destructive" : apiKey.scope ? "secondary" : "outline"}
            className="min-w-0 break-all"
          >
            {apiKeyScopeLabel(apiKey.scope)}
          </Badge>
          {expired && <Badge variant="destructive">Expired</Badge>}
        </div>
        {unreadable && (
          <p className="text-sm text-destructive">
            The API could not read the access of this key and refuses it. This may be temporary: reload the page in a few
            minutes. If the message stays, revoke the key and create another one.
          </p>
        )}
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted-foreground">
          <span>Created {ago(apiKey.created_at)}</span>
          {apiKey.last_used_at && <span>Last used {ago(apiKey.last_used_at)}</span>}
          <span>
            {apiKey.expires_at ? `${expired ? "Expired" : "Expires"} ${ago(apiKey.expires_at)}` : "Never expires"}
          </span>
        </div>
        <ApiKeyProject apiKey={apiKey} projects={projects} />
      </div>
      <Button
        variant="ghost"
        size="icon"
        aria-label={`Revoke ${apiKey.name}`}
        onClick={onRevoke}
        disabled={revoking}
        className="text-destructive hover:text-destructive"
      >
        <Trash2 className="h-4 w-4" />
      </Button>
    </div>
  );
}
