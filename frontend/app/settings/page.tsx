"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  Loader2, Plug, ToggleLeft, ToggleRight, Copy, Check, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogClose,
} from "@/components/ui/dialog";
import { useAuthState } from "@/lib/auth";
import { apiFetch } from "@/lib/api";
import { useToastHelpers } from "@/components/ui/toast";

interface McpSettings {
  config: string | Record<string, unknown> | null;
  enabled: boolean;
  tool_calling?: boolean;
  embeddings_synced?: boolean;
}

const SAMPLE_CONFIG = `{
  "mcpServers": {
    "my-server": {
      "url": "https://mcp.example.com/mcp",
      "headers": {
        "Authorization": "Bearer <token>"
      }
    }
  }
}`;

function pretty(config: McpSettings["config"]): string {
  if (!config) return "";
  if (typeof config === "string") return config;
  return JSON.stringify(config, null, 2);
}

/** Minimal client-side pre-check so obvious mistakes surface before the
 * round-trip; the server re-validates authoritatively. */
function clientValidate(text: string): string | null {
  if (!text.trim()) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch (e) {
    return `Not valid JSON: ${(e as Error).message}`;
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    return "Config must be a JSON object with an 'mcpServers' key.";
  }
  const servers = (parsed as Record<string, unknown>)["mcpServers"];
  if (typeof servers !== "object" || servers === null || Array.isArray(servers)) {
    return "'mcpServers' must be an object mapping server names to server definitions.";
  }
  for (const [name, def] of Object.entries(servers as Record<string, unknown>)) {
    if (typeof def !== "object" || def === null) return `Server "${name}" must be an object.`;
    const d = def as Record<string, unknown>;
    if (d.command !== undefined || d.args !== undefined) {
      return `Server "${name}" uses a stdio transport (command/args). DocuSama supports remote HTTP/SSE servers only — use "url" instead.`;
    }
    if (typeof d.url !== "string" || !/^https?:\/\//i.test(d.url)) {
      return `Server "${name}" must define a "url" starting with http:// or https://.`;
    }
  }
  return null;
}

export default function SettingsPage() {
  const { user, ready } = useAuthState();
  const router = useRouter();
  const { success, error: toastError } = useToastHelpers();

  const [text, setText] = useState("");
  // True only after a successful load: guards Save so a failed first
  // load can never submit {config: null} over the stored config.
  const [loadedOk, setLoadedOk] = useState(false);
  // True when the server has a stored (non-null) config — clearing it is
  // destructive and needs an explicit confirmation.
  const [hadConfig, setHadConfig] = useState(false);
  const [confirmClearOpen, setConfirmClearOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [toolCalling, setToolCalling] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (ready && !user) router.replace("/login");
  }, [ready, user, router]);

  const load = useCallback(() => {
    if (!user) return Promise.resolve();
    return apiFetch<McpSettings>("/user/mcp/config")
      .then((res) => {
        setText(pretty(res.config));
        setHadConfig(Boolean(res.config));
        setLoadedOk(true);
        setError(null);
        setToolCalling(res.tool_calling ?? true);
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : "Failed to load MCP settings");
      })
      .finally(() => setLoading(false));
  }, [user]);

  useEffect(() => {
    load();
  }, [load]);

  const save = async () => {
    // Clearing a stored configuration is destructive — confirm first.
    if (!text.trim() && hadConfig) {
      setConfirmClearOpen(true);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const body = text.trim() ? { config: text } : { config: null };
      const res = await apiFetch<McpSettings>("/user/mcp/config", {
        method: "PUT",
        body: JSON.stringify(body),
      });
      setText(pretty(res.config));
      setHadConfig(Boolean(res.config));
      setLoadedOk(true);
      setToolCalling(res.tool_calling ?? true);
      if (res.config && res.embeddings_synced === false) {
        toastError(
          "Saved, but tool preparation failed",
          "Your configuration is stored. Re-toggle Tool Calling to retry preparing the tools.",
        );
      } else {
        success("MCP configuration saved", res.config ? "Servers will be available in your conversations." : undefined);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save MCP config");
    } finally {
      setSaving(false);
    }
  };

  const confirmClear = async () => {
    setConfirmClearOpen(false);
    setSaving(true);
    setError(null);
    try {
      const res = await apiFetch<McpSettings>("/user/mcp/config", {
        method: "PUT",
        body: JSON.stringify({ config: null }),
      });
      setText("");
      setHadConfig(false);
      setLoadedOk(true);
      setToolCalling(res.tool_calling ?? true);
      success("Configuration removed", "All MCP servers were disconnected.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save MCP config");
    } finally {
      setSaving(false);
    }
  };

  const [togglingToolCalling, setTogglingToolCalling] = useState(false);
  const toggleToolCalling = async (next: boolean) => {
    setTogglingToolCalling(true);
    try {
      const res = await apiFetch<McpSettings>("/user/mcp/tool-calling", {
        method: "PUT",
        body: JSON.stringify({ enabled: next }),
      });
      setToolCalling(res.tool_calling ?? next);
      success(
        next
          ? "Tool calling enabled — enhanced answers with tools."
          : "Tool calling disabled — fast pipeline answers.",
      );
    } catch (err) {
      // Toast only: the inline error slot belongs to the config section,
      // and a toggle failure is not a config problem.
      toastError("Failed to update tool calling", err instanceof Error ? err.message : "Unknown error");
    } finally {
      setTogglingToolCalling(false);
    }
  };


  const clientError = useMemo(() => clientValidate(text), [text]);
  const copiedTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (copiedTimer.current) clearTimeout(copiedTimer.current);
    },
    []
  );

  if (!ready || !user) {
    return (
      <main className="flex flex-1 items-center justify-center">
        <Loader2 className="size-6 animate-spin text-zinc-400" />
      </main>
    );
  }

  return (
    <main className="mx-auto w-full max-w-3xl flex-1 px-4 py-10">
      <div className="flex items-center gap-2.5">
        <h1 className="text-2xl font-semibold tracking-tight">Settings</h1>
      </div>
      <p className="mt-1 text-sm text-zinc-500">
        Tool calling and personal integrations for your account.
      </p>

      <section className="mt-6 rounded-2xl border border-zinc-200/70 bg-white p-5 shadow-sm dark:border-zinc-800/70 dark:bg-zinc-800">
        <h2 className="flex items-center gap-2 text-base font-semibold">
          <Sparkles className="size-4 text-zinc-400" />
          Tool calling
        </h2>
        <p className="mt-1 text-xs leading-relaxed text-zinc-600 dark:text-zinc-400">
          {toolCalling
            ? "Enhanced answers: Dox decides when to search, query workspace records, compare versions, or use your integrations. Slower but smarter."
            : "Fast answers: direct retrieval and generation. Document search still works; tool-based features (integrations, records, version comparison) are unavailable."}
        </p>
        <button
          onClick={() => toggleToolCalling(!toolCalling)}
          disabled={togglingToolCalling || saving}
          aria-pressed={toolCalling}
          className={`mt-3 flex cursor-pointer items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-medium motion-safe:transition-colors disabled:cursor-not-allowed ${
            toolCalling
              ? "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-900/60 dark:bg-emerald-950/40 dark:text-emerald-400"
              : "border-zinc-200 bg-zinc-50 text-zinc-500 hover:bg-zinc-100 dark:border-zinc-700/60 dark:hover:bg-zinc-800 dark:bg-zinc-800/50"
          }`}
        >
          {togglingToolCalling ? (
            <Loader2 className="size-3.5 animate-spin" />
          ) : toolCalling ? (
            <ToggleRight className="size-4" />
          ) : (
            <ToggleLeft className="size-4" />
          )}
          {togglingToolCalling ? "Switching…" : toolCalling ? "Tool calling on" : "Tool calling off"}
        </button>
      </section>

      {toolCalling && (
      <section className="mt-8 overflow-hidden rounded-2xl border border-zinc-200/70 bg-white shadow-sm dark:border-zinc-800/70 dark:bg-zinc-800">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-100 px-5 py-4 dark:border-zinc-800/70">
          <div>
            <h2 className="flex items-center gap-2 text-base font-semibold">
              <Plug className="size-4 text-zinc-400" />
              Integrations (MCP servers)
            </h2>
            <p className="mt-0.5 text-xs text-zinc-500">
              Connect remote MCP (Model Context Protocol) servers. Their tools become
              available to Dox in all your conversations, across every workspace.
              Saving or toggling prepares the tool catalogue (a brief spinner —
              stay on this page until it completes).
            </p>
          </div>
        </div>

        <div className="space-y-3 px-5 py-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label htmlFor="mcp-config" className="text-sm font-medium">
              Configuration
              <span className="ml-2 text-xs font-normal text-zinc-400">
                Claude-style · one config per account · HTTP/SSE servers only
              </span>
            </label>
            <button
              type="button"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(SAMPLE_CONFIG);
                  setCopied(true);
                  if (copiedTimer.current) clearTimeout(copiedTimer.current);
                  copiedTimer.current = setTimeout(() => setCopied(false), 1500);
                } catch {
                  toastError("Could not copy sample", "Copy the sample from the placeholder text instead.");
                }
              }}
              className="flex cursor-pointer items-center gap-1 rounded-md px-2 py-1 text-xs text-zinc-500 motion-safe:transition-colors hover:bg-zinc-100 hover:text-zinc-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-950/30 dark:hover:bg-zinc-800 dark:hover:text-zinc-200/70 dark:focus-visible:ring-zinc-300/30"
            >
              {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
              {copied ? "Copied" : "Copy sample"}
            </button>
          </div>
          <textarea
            id="mcp-config"
            aria-describedby={(clientError || error) ? "mcp-config-error" : undefined}
            aria-invalid={!!clientError || !!error}
            value={text}
            onChange={(e) => setText(e.target.value)}
            spellCheck={false}
            rows={12}
            placeholder={SAMPLE_CONFIG}
            // Read-only while a load/reset round-trip runs: its response
            // replaces the text, so anything typed mid-flight would be
            // silently discarded.
            disabled={loading || saving}
            className="w-full resize-y rounded-xl border border-zinc-200 bg-zinc-50/50 p-3.5 font-mono text-xs leading-relaxed outline-none motion-safe:transition-colors focus:border-zinc-400 disabled:cursor-not-allowed disabled:opacity-60 dark:border-zinc-700 dark:bg-zinc-950/40 dark:focus:border-zinc-500"
          />
          {(clientError || error) && (
            <p
              id="mcp-config-error"
              role="alert"
              className="rounded-lg bg-red-50 px-3 py-2 font-mono text-xs text-red-700 dark:bg-red-950/40 dark:text-red-300"
            >
              {clientError ?? error}
            </p>
          )}
          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <p className="min-w-[200px] flex-1 text-[11px] text-zinc-400">
              Saving replaces your previous configuration. Use the toggle to turn MCP
              tool access on or off account-wide without deleting the config.
            </p>
            <div className="flex shrink-0 gap-2">
              <Button
                variant="outline"
                onClick={() => {
                  setLoading(true);
                  void load();
                }}
                disabled={saving || loading || togglingToolCalling}
                className="cursor-pointer disabled:cursor-not-allowed"
              >
                Reset
              </Button>
              <Button onClick={save} disabled={saving || loading || togglingToolCalling || !loadedOk || !!clientError} className="cursor-pointer disabled:cursor-not-allowed">
                {saving && <Loader2 className="size-4 animate-spin" />}
                {saving ? "Saving…" : "Save configuration"}
              </Button>
            </div>
          </div>
        </div>
      </section>
      )}

      <Dialog open={confirmClearOpen} onOpenChange={(o) => !o && setConfirmClearOpen(false)}>
        <DialogHeader>
          <DialogTitle>Remove all MCP servers?</DialogTitle>
          <DialogDescription>
            Saving an empty configuration disconnects every configured server.
            This cannot be undone — you would need to re-enter the config.
          </DialogDescription>
        </DialogHeader>
        <DialogClose onClose={() => setConfirmClearOpen(false)} />
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={() => setConfirmClearOpen(false)} className="cursor-pointer">
            Cancel
          </Button>
          <Button variant="destructive" onClick={confirmClear} className="cursor-pointer">
            Remove configuration
          </Button>
        </div>
      </Dialog>

    </main>
  );
}
