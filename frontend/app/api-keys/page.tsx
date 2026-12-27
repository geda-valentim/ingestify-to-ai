"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Key, Plus } from "lucide-react";
import { API_URL, apiKeysApi } from "@/lib/api";
import { EMPTY_API_KEY_DRAFT, isScopeIgnored, type ApiKeyDraft } from "@/lib/api-key-create";
import { apiKeyCountLabel } from "@/lib/api-key-info";
import { useAuthStore } from "@/lib/store/auth";
import { loginUrl } from "@/lib/session";
import { formatApiError, parseApiDate } from "@/lib/utils";
import { useToast } from "@/hooks/use-toast";
import { Button } from "@/components/ui/button";
import { AppHeader } from "@/components/app-header";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import type { APIKeyCreate } from "@/types/api-key";
import { ApiKeyListItem } from "@/components/api-keys/api-key-list-item";
import { CreateApiKeyForm } from "@/components/api-keys/create-api-key-form";
import { CreatedApiKey } from "@/components/api-keys/created-api-key";
import { useProjects } from "@/components/projects/use-projects";

export default function ApiKeysPage() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const token = useAuthStore((state) => state.token);
  const isAuthenticated = useAuthStore((state) => state.token !== null && state.user !== null);
  const hasHydrated = useAuthStore((state) => state._hasHydrated);
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [draft, setDraft] = useState<ApiKeyDraft>(EMPTY_API_KEY_DRAFT);
  const [createdKey, setCreatedKey] = useState<{
    apiKey: string;
    scope?: string | null;
    scopeIgnored: boolean;
  } | null>(null);

  const projectsQuery = useProjects();
  const projects = projectsQuery.data?.projects ?? [];

  useEffect(() => {
    if (hasHydrated && !isAuthenticated) {
      router.replace(loginUrl());
    }
  }, [isAuthenticated, hasHydrated, router]);

  const { data: apiKeys, isLoading } = useQuery({
    queryKey: ["api-keys", token],
    queryFn: () => apiKeysApi.list(),
    enabled: !!token,
  });

  const createMutation = useMutation({
    mutationFn: (data: APIKeyCreate) => apiKeysApi.create(data),
    onSuccess: (data, request) => {
      setCreatedKey({ apiKey: data.api_key, scope: data.scope, scopeIgnored: isScopeIgnored(request.scope, data) });
      setDraft(EMPTY_API_KEY_DRAFT);
      setShowCreateForm(false);
      queryClient.invalidateQueries({ queryKey: ["api-keys", token] });
      // A project typed by name may have just been created.
      queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });

  const revokeMutation = useMutation({
    mutationFn: (id: string) => apiKeysApi.revoke(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["api-keys", token] });
      toast({
        title: "API key revoked",
        description: "The key can no longer be used to access the API.",
      });
    },
    // Without this, a failure was swallowed entirely: the UI just sat there.
    onError: (error: unknown) => {
      toast({
        title: "Error revoking API key",
        description: formatApiError(error),
        variant: "destructive",
      });
    },
  });

  // The API error is about the request as it was sent: it goes once the form changes or closes.
  const clearCreateError = () => {
    if (createMutation.isError) createMutation.reset();
  };

  const handleRevokeKey = (keyId: string) => {
    if (confirm("Are you sure you want to revoke this API key? This action cannot be undone.")) {
      revokeMutation.mutate(keyId);
    }
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-background via-background to-muted">
      {/* Header */}
      <AppHeader />

      {/* Main Content */}
      <main className="container mx-auto px-4 py-12">
        <div className="max-w-4xl mx-auto space-y-6">
          <div className="flex items-center justify-between">
            <div>
              <h1 className="text-3xl font-bold flex items-center gap-2">
                <Key className="h-8 w-8" />
                API Keys
              </h1>
              <p className="text-muted-foreground mt-1">
                Manage API keys for programmatic access
              </p>
            </div>
            <Button
              onClick={() => {
                clearCreateError();
                setShowCreateForm(!showCreateForm);
              }}
              disabled={createMutation.isPending}
            >
              <Plus className="h-4 w-4 mr-2" />
              Create API Key
            </Button>
          </div>

          {/* Created Key Alert */}
          {createdKey && (
            <CreatedApiKey
              key={createdKey.apiKey}
              apiKey={createdKey.apiKey}
              scope={createdKey.scope}
              scopeIgnored={createdKey.scopeIgnored}
              onDismiss={() => setCreatedKey(null)}
            />
          )}

          {/* Create Form */}
          {showCreateForm && (
            <CreateApiKeyForm
              draft={draft}
              onChange={(patch, projectFound) => {
                if (!projectFound) clearCreateError();
                setDraft((current) => ({ ...current, ...patch }));
              }}
              projects={projects}
              pending={createMutation.isPending}
              error={createMutation.isError ? formatApiError(createMutation.error) : null}
              onSubmit={(request) => createMutation.mutate(request)}
              onCancel={() => {
                clearCreateError();
                setShowCreateForm(false);
              }}
            />
          )}

          {/* API Keys List */}
          <Card>
            <CardHeader>
              <CardTitle>Your API Keys</CardTitle>
              <CardDescription>
                {apiKeyCountLabel(apiKeys ?? [], new Date(), parseApiDate)}
              </CardDescription>
            </CardHeader>
            <CardContent>
              {isLoading ? (
                <div className="text-center py-8 text-muted-foreground">
                  Loading...
                </div>
              ) : apiKeys && apiKeys.length > 0 ? (
                <div className="space-y-4">
                  {apiKeys.map((key) => (
                    <ApiKeyListItem
                      key={key.id}
                      apiKey={key}
                      projects={projects}
                      onRevoke={() => handleRevokeKey(key.id)}
                      revoking={revokeMutation.isPending}
                    />
                  ))}
                </div>
              ) : (
                <div className="text-center py-8 text-muted-foreground">
                  <Key className="h-12 w-12 mx-auto mb-4 opacity-50" />
                  <p>No API keys yet</p>
                  <p className="text-sm mt-2">
                    Create one to start using the API programmatically
                  </p>
                </div>
              )}
            </CardContent>
          </Card>

          {/* Usage Info */}
          <Card>
            <CardHeader>
              <CardTitle>How to Use API Keys</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4 text-sm">
              <div>
                <p className="font-medium mb-2">Include the API key in your requests:</p>
                <pre className="bg-muted p-4 rounded-lg overflow-x-auto">
                  {`curl -X POST ${API_URL}/upload \\
  -H "X-API-Key: doc2md_sk_..." \\
  -F "file=@document.pdf" \\
  -F "project=Reports"`}
                </pre>
              </div>
              <div className="text-muted-foreground">
                <p>• A full-access key provides the same access as your user account</p>
                <p>• A transcription-only key sends audio and video to <code>/transcribe</code>, not <code>/upload</code>, and reads only transcriptions. The project it sends must already exist</p>
                <p>• Every upload needs a project: send <code>project</code> (a name, created if new) or <code>project_id</code>, or bind the key to a project above</p>
                <p>• Keep your API keys secret and never commit them to version control</p>
                <p>• Revoke any keys that may have been compromised</p>
                <p>• Use different keys for different environments (dev, staging, prod)</p>
              </div>
            </CardContent>
          </Card>
        </div>
      </main>
    </div>
  );
}
