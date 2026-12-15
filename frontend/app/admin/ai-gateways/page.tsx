"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  Loader2, Server, Plus, Save, Building2, ChevronDown, ChevronRight, Plug, Pencil, Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogHeader, DialogTitle, DialogDescription, DialogClose } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { useAuthState } from "@/lib/auth";
import { useToastHelpers } from "@/components/ui/toast";
import { RateLimitError } from "@/lib/rate-limit";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import {
  GatewayEntry, ModelCatalogEntry, TaskChainEntry,
  fetchGateways, upsertGateway, fetchModels, upsertModel, updateModel, deleteModel, setModelAllowed,
  fetchOrganizations, fetchOrgTaskChains, setOrgTaskChain, deleteOrgTaskChain,
  deleteGateway,
} from "@/lib/ai-model-config";

/** Platform super admin: manage AI gateways, their models/prices, and
  *  each organization's task chains (primary + 2 fallbacks per task). */
export default function AiGatewaysPage() {
  const { user, ready } = useAuthState();
  const router = useRouter();
  const { success, error: toastError } = useToastHelpers();

  const [gateways, setGateways] = useState<GatewayEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [models, setModels] = useState<Record<string, ModelCatalogEntry[]>>({});
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [saving, setSaving] = useState<string | null>(null);
  // per-org model config
  const [orgs, setOrgs] = useState<{ id: string; name: string }[]>([]);
  const [selectedOrg, setSelectedOrg] = useState<string>("");
  const selectedOrgRef = useRef<string | null>(null);
  // Chains keyed by org id: the picker can never render org A's rows under
  // org B's name — a missing key just means "loading / not loaded yet".
  const [chainsByOrg, setChainsByOrg] = useState<Record<string, TaskChainEntry[]>>({});
  const [allModels, setAllModels] = useState<
    (ModelCatalogEntry & { gatewayName?: string; gatewayKey?: string })[]
  >([]);
  // Ordering guard: a slow response for org A must never overwrite org B's
  // chains after the picker has moved on.
  const orgChainsSeqRef = useRef(0);
  // One gateway-detail fetch at a time (rapid expand/collapse must not
  // leave an out-of-order response displayed).
  const detailInflightRef = useRef<Set<string>>(new Set());

  const isSuperAdmin = user?.role === "super_admin";

  useEffect(() => {
    if (ready && !user) {
      router.replace(`/login?next=${encodeURIComponent(window.location.pathname)}`);
    }
  }, [ready, user, router]);

  const load = useCallback(async () => {
    try {
      const gws = await fetchGateways();
      setGateways(gws.gateways ?? []);
    } catch (e) {
      toastError("Failed to load gateways", e instanceof Error ? e.message : "Unknown error");
    } finally {
      setLoading(false);
    }
  }, [toastError]);

  useEffect(() => {
    if (!isSuperAdmin) return;
    let alive = true;
    (async () => {
      try {
        const [gws, res] = await Promise.all([fetchGateways(), fetchOrganizations()]);
        if (!alive) return;
        setGateways(gws.gateways ?? []);
        const list = res.organizations ?? [];
        setOrgs(list.map((o) => ({ id: String(o.id), name: o.name })));
        if (list.length && !selectedOrgRef.current) {
          selectedOrgRef.current = String(list[0].id);
          setSelectedOrg(String(list[0].id));
        }
      } catch (e) {
        if (!alive) return;
        toastError("Failed to load gateways", e instanceof Error ? e.message : "Unknown error");
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => { alive = false; };
  }, [isSuperAdmin, toastError]);

  const loadGatewayDetail = async (gatewayId: string) => {
    if (detailInflightRef.current.has(gatewayId)) return;
    detailInflightRef.current.add(gatewayId);
    try {
      const m = await fetchModels(gatewayId, true);
      setModels((prev) => ({ ...prev, [gatewayId]: m.models ?? [] }));
    } catch (e) {
      toastError("Failed to load gateway detail", e instanceof Error ? e.message : "Unknown error");
    } finally {
      detailInflightRef.current.delete(gatewayId);
    }
  };

  const loadOrgChains = useCallback(async (orgId: string) => {
    if (!orgId) return;
    const seq = ++orgChainsSeqRef.current;
    try {
      const [t, gws] = await Promise.all([fetchOrgTaskChains(orgId), fetchGateways()]);
      const modelLists = await Promise.all(
        (gws.gateways ?? []).map((g) => fetchModels(g.id).then((r) =>
          // gatewayName is the display label; gatewayKey is the registry
          // name — the value org/global chain entries carry on the wire,
          // so chain resolution can match by name OR id.
          (r.models ?? []).map((m) => ({ ...m, gatewayName: g.displayName, gatewayKey: g.name })))));
      if (seq !== orgChainsSeqRef.current) return; // a newer org load superseded this
      setAllModels(modelLists.flat());
      setChainsByOrg((prev) => ({ ...prev, [orgId]: t.tasks ?? [] }));
    } catch (e) {
      if (seq !== orgChainsSeqRef.current) return;
      toastError("Failed to load org config", e instanceof Error ? e.message : "Unknown error");
    }
  }, [toastError]);

  useEffect(() => {
    if (!isSuperAdmin || !selectedOrg) return;
    // Scheduled rather than called inline: the fetch and its state updates
    // must not begin synchronously inside the effect body
    // (react-hooks/set-state-in-effect). The timeout is cleared whenever
    // the org changes, so only the latest selection ever loads.
    // chainsByOrg is keyed by org, so the previous org's rows can never
    // leak into the new selection — no synchronous state clear needed.
    const t = setTimeout(() => void loadOrgChains(selectedOrg), 0);
    return () => clearTimeout(t);
  }, [isSuperAdmin, selectedOrg, loadOrgChains]);

  const toggleGateway = (gatewayId: string) => {
    const next = !expanded[gatewayId];
    setExpanded((prev) => ({ ...prev, [gatewayId]: next }));
    if (next) loadGatewayDetail(gatewayId);
  };

  const run = async (key: string, fn: () => Promise<unknown>, done: string) => {
    setSaving(key);
    try {
      await fn();
      success(done);
      await load();
    } catch (e) {
      if (e instanceof RateLimitError) {
        toastError("Rate limited", `Try again in ${e.retryAfterSeconds}s`);
      } else {
        toastError("Failed", e instanceof Error ? e.message : "Unknown error");
      }
    } finally {
      // Only clear our own key: a concurrent run's indicator must survive
      // this run finishing.
      setSaving((prev) => (prev === key ? null : prev));
    }
  };

  if (!ready || !user) {
    return <main className="flex flex-1 items-center justify-center"><Loader2 className="size-6 animate-spin text-zinc-400" /></main>;
  }
  if (!isSuperAdmin) {
    return (
      <main className="mx-auto w-full max-w-3xl flex-1 px-4 py-10">
        <div className="rounded-lg border border-zinc-200 bg-white p-6 dark:border-zinc-800 dark:bg-zinc-800">
          <h1 className="text-lg font-semibold">AI Gateways</h1>
          <p className="mt-2 text-sm text-zinc-500">
            Only platform super admins can manage AI gateways and model configuration.
          </p>
        </div>
      </main>
    );
  }

  return (
    <main className="mx-auto w-full max-w-5xl flex-1 px-4 py-10">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2.5 text-2xl font-semibold tracking-tight">
            <Plug className="size-6 text-zinc-400" />
            AI Gateways
          </h1>
          <p className="mt-1 text-sm text-zinc-500">
            Configure gateways (URL + API key) and their model catalogs and prices.
            Global task chains follow the default gateway&apos;s allowed chat
            models; per-organization overrides are configured below.
          </p>
          <div className="mt-2 rounded-md border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-800 dark:border-sky-800 dark:bg-sky-950 dark:text-sky-200">
            Only <strong>OpenAI-compatible</strong> gateways should be configured.
            Embedding model used: <code>Qwen/Qwen3-Embedding-8B</code>.
          </div>
        </div>
        <NewGatewayButton onSaved={load} run={run} saving={saving} />
      </div>

      {loading ? (
        <div className="flex justify-center py-24"><Loader2 className="size-6 animate-spin text-zinc-400" /></div>
      ) : (
        <div className="mt-8 space-y-4">
          {gateways.map((g) => (
            <div key={g.id} className="overflow-hidden rounded-lg border border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-800">
              <button
                type="button"
                className="flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-zinc-50/50 dark:hover:bg-zinc-800/50"
                onClick={() => toggleGateway(g.id)}
                aria-expanded={!!expanded[g.id]}
              >
                {expanded[g.id] ? <ChevronDown className="size-4 text-zinc-400" /> : <ChevronRight className="size-4 text-zinc-400" />}
                <Server className="size-4 text-zinc-400" />
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-medium">{g.displayName} <span className="text-xs text-zinc-500">({g.name})</span></div>
                  <div className="truncate text-xs text-zinc-500">{g.baseUrl ?? "no base URL"}</div>
                </div>
                {g.isDefault && <Badge>default</Badge>}
                <Badge className={g.hasApiKey ? "" : "opacity-70"}>
                  {g.hasApiKey ? "key configured" : "no API key"}
                </Badge>
              </button>
              {expanded[g.id] && (
                <GatewayDetail key={`${g.id}:${g.displayName}:${g.baseUrl ?? ""}:${g.isDefault}:${g.hasApiKey}`} gateway={g} detail={models[g.id]}
                               onRefresh={load}
                               onDetailChanged={async () => {
                                 await loadGatewayDetail(g.id);
                                 if (selectedOrg) await loadOrgChains(selectedOrg);
                               }}
                               run={run} saving={saving} />
              )}
            </div>
          ))}
        </div>
      )}

      <OrgModelConfigSection
        orgs={orgs}
        selectedOrg={selectedOrg}
        onSelectOrg={(id) => { selectedOrgRef.current = id; setSelectedOrg(id); }}
        chains={chainsByOrg[selectedOrg] ?? []}
        allModels={allModels}
        run={run}
        saving={saving}
        onChanged={() => loadOrgChains(selectedOrg)}
      />
    </main>
  );
}

// ---------------------------------------------------------------- org model config

function OrgModelConfigSection({ orgs, selectedOrg, onSelectOrg, chains, allModels, run, saving, onChanged }: {
  orgs: { id: string; name: string }[];
  selectedOrg: string;
  onSelectOrg: (id: string) => void;
  chains: TaskChainEntry[];
  allModels: (ModelCatalogEntry & { gatewayName?: string; gatewayKey?: string })[];
  run: (key: string, fn: () => Promise<unknown>, done: string) => Promise<void>;
  saving: string | null;
  onChanged: () => Promise<void>;
}) {
  return (
    <section className="mt-10">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-semibold tracking-tight">
            <Building2 className="size-4.5 text-zinc-400" />
            Organization model config
          </h2>
          <p className="mt-0.5 text-sm text-zinc-500">
            Per-org task chains · orgs without an override use the global chains.
          </p>
        </div>
        <DropdownSelect
          className="w-56"
          ariaLabel="Select organization"
          value={selectedOrg}
          options={orgs.map((o) => ({ value: o.id, label: o.name }))}
          onChange={onSelectOrg}
          placeholder="Select organization…"
        />
      </div>
      {!selectedOrg ? (
        <p className="text-sm text-zinc-500">No organizations yet.</p>
      ) : (
        <div className="space-y-3">
          {(chains.length ? chains : [
            { task: "generation", source: "global" as const, chain: [] },
            { task: "routing", source: "global" as const, chain: [] },
            { task: "light", source: "global" as const, chain: [] },
          ]).map((t) => (
            <OrgTaskChainRow key={t.task} orgId={selectedOrg} task={t} allModels={allModels}
                             run={run} saving={saving} onChanged={onChanged} />
          ))}
        </div>
      )}
    </section>
  );
}

function OrgTaskChainRow({ orgId, task, allModels, run, saving, onChanged }: {
  orgId: string;
  task: TaskChainEntry;
  allModels: (ModelCatalogEntry & { gatewayName?: string; gatewayKey?: string })[];
  run: (key: string, fn: () => Promise<unknown>, done: string) => Promise<void>;
  saving: string | null;
  onChanged: () => Promise<void>;
}) {
  const key = `orgtask:${orgId}:${task.task}`;
  // Org entries carry the gateway's registry name as `gatewayName`; global
  // entries carry it as `gateway` — one union type for both wire shapes.
  const chain = task.chain.filter(Boolean) as {
    model: string;
    gateway?: string | null;
    gatewayName?: string | null;
  }[];
  // Models served by MORE than one gateway get the gateway appended to their
  // label — so two entries with the same model name are distinguishable.
  const byModel = new Map<string, Set<string>>();
  for (const m of allModels) {
    if (!byModel.has(m.model)) byModel.set(m.model, new Set());
    byModel.get(m.model)!.add(m.gatewayName ?? "unknown");
  }
  const duplicated = new Set([...byModel.entries()].filter(([, gws]) => gws.size > 1).map(([m]) => m));
  // Resolve a chain entry to a model id matching BOTH model name and
  // gateway (the same model name can exist on several gateways).
  const idAt = (j: number) => {
    const current = chain[j];
    if (!current) return null;
    // Org rows: gatewayName (the gateway's registry name). Global rows:
    // gateway (also the registry name). allModels carries that name as
    // gatewayKey — so match on it, or directly on the gateway id.
    const gw = current.gatewayName ?? current.gateway;
    const byGateway = gw
      ? allModels.find(
          (m) =>
            m.model === current.model &&
            (m.gatewayKey === gw || m.gatewayId === gw)
        )
      : undefined;
    return byGateway?.id ?? allModels.find((m) => m.model === current.model)?.id ?? null;
  };
  const pickFor = (layerIndex: number, modelId: string) => {
    const ids = [idAt(0), idAt(1), idAt(2)];
    if (layerIndex > 0 && !ids[0]) {
      // No primary yet: the pick becomes the primary instead of silently
      // duplicating the same model into primary + fallback.
      ids[0] = modelId;
      ids[layerIndex] = null;
    } else {
      ids[layerIndex] = modelId;
    }
    run(key, async () => {
      await setOrgTaskChain(orgId, {
        task: task.task,
        primaryModelId: ids[0] ?? modelId,
        fallback1ModelId: ids[1],
        fallback2ModelId: ids[2],
      });
      await onChanged();
    }, "Org task chain saved");
  };

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border border-zinc-200 bg-white px-3 py-2.5 dark:border-zinc-800 dark:bg-zinc-800">
      <Badge>{task.task}</Badge>
      <Badge className={task.source === "org" ? "" : "opacity-70"}>
        {task.source === "org" ? "org override" : "global default"}
      </Badge>
      {(["primary", "fallback 1", "fallback 2"] as const).map((label, i) => {
        const current = chain[i];
        return (
          <DropdownSelect
            key={label}
            className="w-52"
            ariaLabel={`${label} model for ${task.task}`}
            value={idAt(i) ?? ""}
            placeholder={`${label}: ${current?.model ?? "—"}`}
            disabled={saving !== null}
            options={allModels
              .filter((m) => {
                const other = chain[(i + 1) % 3]?.model === m.model
                  || chain[(i + 2) % 3]?.model === m.model;
                return !other || m.model === current?.model;
              })
              .map((m) => ({
                value: m.id,
                label: duplicated.has(m.model) ? `${m.displayName} · ${m.gatewayName}` : m.displayName,
                hint: `${m.model} · ${m.gatewayName ?? "unknown gateway"}`,
              }))}
            onChange={(modelId) => pickFor(i, modelId)}
          />
        );
      })}
      {task.source === "org" && (
        <Button size="sm" variant="ghost" disabled={saving !== null}
                className="cursor-pointer disabled:cursor-not-allowed"
                onClick={() => run(`rm:${key}`, async () => {
                  await deleteOrgTaskChain(orgId, task.task);
                  await onChanged();
                }, "Reverted to global chain")}>
          Use global
        </Button>
      )}
      {saving === key && <Loader2 className="size-4 animate-spin text-zinc-400" />}
    </div>
  );
}

// ---------------------------------------------------------------- gateway detail

function GatewayDetail({ gateway, detail, onRefresh, onDetailChanged, run, saving }: {
  gateway: GatewayEntry;
  detail?: ModelCatalogEntry[];
  onRefresh: () => Promise<void>;
  onDetailChanged: () => Promise<void>;
  run: (key: string, fn: () => Promise<unknown>, done: string) => Promise<void>;
  saving: string | null;
}) {
  const [editing, setEditing] = useState(false);
  const [editingModel, setEditingModel] = useState<ModelCatalogEntry | null>(null);
  const [modelForm, setModelForm] = useState<{
    model: string;
    displayName: string;
    modality: "chat" | "embedding";
    inputPerM: string;
    outputPerM: string;
    allowed: boolean;
    active: boolean;
  }>({
    model: "",
    displayName: "",
    modality: "chat",
    inputPerM: "",
    outputPerM: "",
    allowed: true,
    active: true,
  });
  const [form, setForm] = useState({
    displayName: gateway.displayName,
    baseUrl: gateway.baseUrl ?? "",
    apiKey: "",
    isDefault: gateway.isDefault,
  });
  const [confirmDeleteGateway, setConfirmDeleteGateway] = useState(false);
  const [confirmDeleteModel, setConfirmDeleteModel] = useState<ModelCatalogEntry | null>(null);
  const editKey = `gateway-edit:${gateway.id}`;
  const modelEditKey = editingModel ? `model-edit:${editingModel.id}` : "";
  const inputPrice = Number(modelForm.inputPerM);
  const outputPrice = Number(modelForm.outputPerM);
  const modelFormValid = Boolean(
    modelForm.model.trim()
    && modelForm.displayName.trim()
    && modelForm.inputPerM !== ""
    && modelForm.outputPerM !== ""
    && Number.isFinite(inputPrice)
    && inputPrice >= 0
    && Number.isFinite(outputPrice)
    && outputPrice >= 0,
  );

  const startEditingModel = (model: ModelCatalogEntry) => {
    setEditingModel(model);
    setModelForm({
      model: model.model,
      displayName: model.displayName,
      modality: model.modality === "embedding" ? "embedding" : "chat",
      inputPerM: String(model.inputPerM ?? 0),
      outputPerM: String(model.outputPerM ?? 0),
      allowed: model.allowed,
      active: model.active,
    });
  };

  const saveModel = async () => {
    if (!editingModel || !modelFormValid) return;
    const current = editingModel;
    await run(modelEditKey, async () => {
      await updateModel(gateway.id, current.id, {
        model: modelForm.model.trim(),
        displayName: modelForm.displayName.trim(),
        modality: modelForm.modality,
        inputPerM: inputPrice,
        outputPerM: outputPrice,
        allowed: modelForm.allowed,
        active: modelForm.active,
      });
      setEditingModel(null);
      await onDetailChanged();
    }, "Model updated");
  };

  const removeModel = async (model: ModelCatalogEntry) => {
    await run(`model-delete:${model.id}`, async () => {
      await deleteModel(gateway.id, model.id);
      await onDetailChanged();
    }, "Model deleted");
  };

  const saveGateway = async () => {
    await run(editKey, async () => {
      await upsertGateway({
        name: gateway.name,
        displayName: form.displayName.trim(),
        baseUrl: form.baseUrl.trim() || undefined,
        apiKey: form.apiKey.trim() || undefined,   // omitted → keeps the stored key
        isDefault: form.isDefault,
      });
      setEditing(false);
      await onRefresh();
    }, "Gateway updated");
  };

  return (
    <div className="border-t border-zinc-100 px-4 py-4 dark:border-zinc-800">
      {/* gateway settings */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-xs font-medium uppercase tracking-wide text-zinc-500">Gateway settings</h3>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="ghost" onClick={() => setEditing((v) => !v)}>
            {editing ? "Cancel" : "Edit"}
          </Button>
          <Button size="sm" variant="ghost"
                  className="text-red-600 hover:text-red-700 dark:text-red-400"
                  onClick={() => setConfirmDeleteGateway(true)}>
            Delete
          </Button>
        </div>
      </div>
      {editing ? (
        <form
          className="flex flex-wrap items-end gap-2 rounded-lg border border-zinc-200 p-3 dark:border-zinc-800"
          onSubmit={(e) => {
            e.preventDefault();
            if (saving !== editKey) void saveGateway();
          }}
        >
          <div><Label htmlFor={`gw-${gateway.id}-display-name`} className="text-[11px]">Display name</Label><Input id={`gw-${gateway.id}-display-name`} className="w-40" value={form.displayName} onChange={(e) => setForm({ ...form, displayName: e.target.value })} /></div>
          <div><Label htmlFor={`gw-${gateway.id}-base-url`} className="text-[11px]">Base URL</Label><Input id={`gw-${gateway.id}-base-url`} className="w-56" value={form.baseUrl} onChange={(e) => setForm({ ...form, baseUrl: e.target.value })} placeholder="https://api.example.com/v1" /></div>
          <div><Label htmlFor={`gw-${gateway.id}-api-key`} className="text-[11px]">API key {gateway.hasApiKey ? "(leave blank to keep)" : ""}</Label><Input id={`gw-${gateway.id}-api-key`} className="w-48" type="password" autoComplete="off" value={form.apiKey} onChange={(e) => setForm({ ...form, apiKey: e.target.value })} placeholder={gateway.hasApiKey ? "•••••• stored" : "sk-…"} /></div>
          <label className="flex items-center gap-1.5 pb-2 text-xs text-zinc-600 dark:text-zinc-400">
            <input type="checkbox" checked={form.isDefault} onChange={(e) => setForm({ ...form, isDefault: e.target.checked })} />
            Default gateway
          </label>
          <Button type="submit" size="sm" disabled={saving === editKey} className="cursor-pointer disabled:cursor-not-allowed">
            {saving === editKey ? <Loader2 className="size-4 animate-spin" /> : <Save className="size-4" />} Save
          </Button>
        </form>
      ) : null}

      {/* models table */}
      <h3 className="mb-2 text-xs font-medium uppercase tracking-wide text-zinc-500">Models &amp; prices (USD per 1M tokens)</h3>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[640px] text-xs">
          <thead className="text-left text-zinc-500">
            <tr>
              <th scope="col" className="py-1">Model</th><th scope="col" className="py-1">Type</th>
              <th scope="col" className="py-1 text-right">Input $/1M</th><th scope="col" className="py-1 text-right">Output $/1M</th>
              <th scope="col" className="py-1 text-center">Allowed</th><th scope="col" className="py-1 text-center">Active</th>
              <th scope="col" className="py-1 text-right">Actions</th>
            </tr>
          </thead>
          <tbody>
            {detail === undefined ? (
              <tr className="border-t border-zinc-100 dark:border-zinc-800">
                <td colSpan={7} className="py-6 text-center">
                  <Loader2 className="inline size-4 animate-spin text-zinc-400" aria-hidden />
                  <span className="sr-only" role="status">Loading models…</span>
                </td>
              </tr>
            ) : (
              <>
            {(detail ?? []).map((m) => (
              <tr key={m.id} className="border-t border-zinc-100 dark:border-zinc-800">
                {editingModel?.id === m.id ? (
                  <>
                    <td className="py-1.5">
                      <Input aria-label="Model ID" className="min-w-40" value={modelForm.model}
                             onChange={(e) => setModelForm({ ...modelForm, model: e.target.value })} />
                      <Input aria-label="Display name" className="mt-1 min-w-40" value={modelForm.displayName}
                             onChange={(e) => setModelForm({ ...modelForm, displayName: e.target.value })} />
                    </td>
                    <td className="py-1.5">
                      <select aria-label="Model type" className="rounded-md border border-zinc-200 bg-white px-2 py-1 dark:border-zinc-700 dark:bg-zinc-800"
                              value={modelForm.modality}
                              onChange={(e) => {
                                const value = e.target.value;
                                if (value === "chat" || value === "embedding") {
                                  setModelForm({ ...modelForm, modality: value });
                                }
                              }}>
                        <option value="chat">chat</option>
                        <option value="embedding">embedding</option>
                      </select>
                    </td>
                    <td className="py-1.5">
                      <Input aria-label="Input price per million" className="ml-auto w-24 text-right"
                             type="number" min="0" step="any" value={modelForm.inputPerM}
                             onChange={(e) => setModelForm({ ...modelForm, inputPerM: e.target.value })} />
                    </td>
                    <td className="py-1.5">
                      <Input aria-label="Output price per million" className="ml-auto w-24 text-right"
                             type="number" min="0" step="any" value={modelForm.outputPerM}
                             onChange={(e) => setModelForm({ ...modelForm, outputPerM: e.target.value })} />
                    </td>
                    <td className="py-1.5 text-center">
                      <input aria-label="Model allowed" type="checkbox" checked={modelForm.allowed}
                             onChange={(e) => setModelForm({ ...modelForm, allowed: e.target.checked })} />
                    </td>
                    <td className="py-1.5 text-center">
                      <input aria-label="Model active" type="checkbox" checked={modelForm.active}
                             onChange={(e) => setModelForm({ ...modelForm, active: e.target.checked })} />
                    </td>
                    <td className="py-1.5 text-right">
                      <div className="flex justify-end gap-1">
                        <Button size="sm" disabled={!modelFormValid || saving === modelEditKey}
                                onClick={saveModel}>
                          {saving === modelEditKey ? <Loader2 className="size-4 animate-spin" /> : <Save className="size-4" />}
                          Save
                        </Button>
                        <Button size="sm" variant="ghost" disabled={saving === modelEditKey}
                                onClick={() => setEditingModel(null)}>Cancel</Button>
                      </div>
                    </td>
                  </>
                ) : (
                  <>
                    <td className="py-1.5"><span className="font-medium">{m.displayName}</span> <span className="text-zinc-500">{m.model}</span></td>
                    <td className="py-1.5">{m.modality}</td>
                    <td className="py-1.5 text-right tabular-nums">{m.inputPerM?.toFixed(2)}</td>
                    <td className="py-1.5 text-right tabular-nums">{m.outputPerM?.toFixed(2)}</td>
                    <td className="py-1.5 text-center">
                      <button
                        type="button"
                        className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${m.allowed ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-900/50 dark:text-emerald-300" : "bg-zinc-200 text-zinc-600 dark:text-zinc-400"}`}
                        onClick={() => run(`allowed:${m.id}`, async () => {
                          await setModelAllowed(m.id, !m.allowed);
                          // Refresh models + org chains only on success —
                          // run() swallows errors, so a .then() here would
                          // refetch even when the toggle failed.
                          await onDetailChanged();
                        }, m.allowed ? "Model disallowed" : "Model allowed")}
                      >
                        {m.allowed ? "allowed" : "blocked"}
                      </button>
                    </td>
                    <td className="py-1.5 text-center">
                      <Badge className={m.active ? "" : "opacity-60"}>{m.active ? "active" : "inactive"}</Badge>
                    </td>
                    <td className="py-1.5 text-right">
                      <div className="flex justify-end gap-1">
                        <Button type="button" size="sm" variant="ghost" title={`Edit ${m.displayName}`}
                                aria-label={`Edit ${m.displayName}`} disabled={saving !== null}
                                onClick={() => startEditingModel(m)}>
                          <Pencil className="size-3.5" />
                        </Button>
                        <Button type="button" size="sm" variant="ghost" title={`Delete ${m.displayName}`}
                                aria-label={`Delete ${m.displayName}`} disabled={saving !== null}
                                className="text-red-600 hover:text-red-700 dark:text-red-400"
                                onClick={() => setConfirmDeleteModel(m)}>
                          <Trash2 className="size-3.5" />
                        </Button>
                      </div>
                    </td>
                  </>
                )}
              </tr>
            ))}
            {(detail ?? []).length === 0 && (
              <tr className="border-t border-zinc-100 dark:border-zinc-800">
                <td colSpan={7} className="py-6 text-center text-zinc-500">
                  No models yet. Add one below.
                </td>
              </tr>
            )}
              </>
            )}
          </tbody>
        </table>
      </div>

      <AddModelRow gatewayId={gateway.id} run={run} saving={saving} onDetailChanged={onDetailChanged} />

      <Dialog open={confirmDeleteGateway} onOpenChange={(o) => !o && setConfirmDeleteGateway(false)}>
        <DialogHeader>
          <DialogTitle>Delete gateway?</DialogTitle>
          <DialogDescription>
            Delete &quot;{gateway.displayName}&quot; and all its models? Task chains referencing its models will break. This cannot be undone.
          </DialogDescription>
        </DialogHeader>
        <DialogClose onClose={() => setConfirmDeleteGateway(false)} />
        <div className="flex justify-end gap-2 pt-1">
          <Button variant="outline" onClick={() => setConfirmDeleteGateway(false)} className="cursor-pointer">Cancel</Button>
          <Button
            variant="destructive"
            disabled={saving !== null}
            onClick={async () => {
              setConfirmDeleteGateway(false);
              await run(`gw-del:${gateway.id}`, async () => {
                await deleteGateway(gateway.id);
                await onRefresh();
              }, "Gateway deleted");
            }}
            className="cursor-pointer disabled:cursor-not-allowed"
          >
            Delete gateway
          </Button>
        </div>
      </Dialog>

      <Dialog open={confirmDeleteModel !== null} onOpenChange={(o) => !o && setConfirmDeleteModel(null)}>
        <DialogHeader>
          <DialogTitle>Delete model?</DialogTitle>
          <DialogDescription>
            Delete &quot;{confirmDeleteModel?.displayName}&quot; from {gateway.displayName}? This cannot be undone.
          </DialogDescription>
        </DialogHeader>
        <DialogClose onClose={() => setConfirmDeleteModel(null)} />
        <div className="flex justify-end gap-2 pt-1">
          <Button variant="outline" onClick={() => setConfirmDeleteModel(null)} className="cursor-pointer">Cancel</Button>
          <Button
            variant="destructive"
            disabled={saving !== null}
            onClick={async () => {
              const model = confirmDeleteModel;
              setConfirmDeleteModel(null);
              if (model) await removeModel(model);
            }}
            className="cursor-pointer disabled:cursor-not-allowed"
          >
            Delete model
          </Button>
        </div>
      </Dialog>

    </div>
  );
}

// ---------------------------------------------------------------- add model row

function AddModelRow({ gatewayId, run, saving, onDetailChanged }: {
  gatewayId: string;
  run: (key: string, fn: () => Promise<unknown>, done: string) => Promise<void>;
  saving: string | null;
  onDetailChanged: () => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ model: "", displayName: "", modality: "chat" as "chat" | "embedding", inputPerM: "", outputPerM: "" });
  const inputPrice = Number(form.inputPerM);
  const outputPrice = Number(form.outputPerM);
  const valid =
    form.model.trim() !== "" &&
    form.inputPerM !== "" &&
    form.outputPerM !== "" &&
    Number.isFinite(inputPrice) &&
    inputPrice >= 0 &&
    Number.isFinite(outputPrice) &&
    outputPrice >= 0;

  const submit = async () => {
    if (!valid) return;
    await run(`model:${gatewayId}`, async () => {
      await upsertModel(gatewayId, {
        model: form.model.trim(),
        displayName: form.displayName.trim() || form.model.trim(),
        modality: form.modality,
        inputPerM: inputPrice,
        outputPerM: outputPrice,
        allowed: true,
      });
      setForm({ model: "", displayName: "", modality: "chat", inputPerM: "", outputPerM: "" });
      setOpen(false);
      await onDetailChanged();
    }, "Model added");
  };

  if (!open) {
    return (
      <Button variant="outline" size="sm" className="mt-2" onClick={() => setOpen(true)}>
        <Plus className="size-3.5" /> Add model
      </Button>
    );
  }
  return (
    <form
      className="mt-2 flex flex-wrap items-end gap-2 rounded-lg border border-zinc-200 p-3 dark:border-zinc-800"
      onSubmit={(e) => {
        e.preventDefault();
        if (valid && saving !== `model:${gatewayId}`) void submit();
      }}
    >
      <div><Label htmlFor={`am-${gatewayId}-model`} className="text-[11px]">Model ID</Label><Input id={`am-${gatewayId}-model`} className="w-48" value={form.model} onChange={(e) => setForm({ ...form, model: e.target.value })} placeholder="vendor/model-name" /></div>
      <div><Label htmlFor={`am-${gatewayId}-display`} className="text-[11px]">Display name</Label><Input id={`am-${gatewayId}-display`} className="w-40" value={form.displayName} onChange={(e) => setForm({ ...form, displayName: e.target.value })} placeholder="Shown in UI" /></div>
      <div>
        <Label htmlFor={`am-${gatewayId}-modality`} className="text-[11px]">Type</Label>
        <select
          id={`am-${gatewayId}-modality`}
          value={form.modality}
          onChange={(e) => setForm({ ...form, modality: e.target.value as "chat" | "embedding" })}
          className="flex h-10 w-36 rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm text-zinc-950 shadow-xs motion-safe:transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-950/25 focus-visible:border-zinc-400 dark:border-zinc-800/60 dark:bg-zinc-800/60 dark:text-zinc-50"
        >
          <option value="chat">chat</option>
          <option value="embedding">embedding</option>
        </select>
      </div>
      <div><Label htmlFor={`am-${gatewayId}-input`} className="text-[11px]">Input $/1M</Label><Input id={`am-${gatewayId}-input`} className="w-24" inputMode="decimal" value={form.inputPerM} onChange={(e) => setForm({ ...form, inputPerM: e.target.value })} placeholder="0.10" /></div>
      <div><Label htmlFor={`am-${gatewayId}-output`} className="text-[11px]">Output $/1M</Label><Input id={`am-${gatewayId}-output`} className="w-24" inputMode="decimal" value={form.outputPerM} onChange={(e) => setForm({ ...form, outputPerM: e.target.value })} placeholder="0.30" /></div>
      <Button type="submit" size="sm" disabled={!valid || saving === `model:${gatewayId}`} className="cursor-pointer disabled:cursor-not-allowed">
        {saving === `model:${gatewayId}` ? <Loader2 className="size-4 animate-spin" /> : <Save className="size-4" />} Save
      </Button>
      <Button size="sm" variant="ghost" type="button" onClick={() => setOpen(false)}>Cancel</Button>
    </form>
  );
}

// ---------------------------------------------------------------- new gateway dialog

function NewGatewayButton({ onSaved, run, saving }: {
  onSaved: () => Promise<void>;
  run: (key: string, fn: () => Promise<unknown>, done: string) => Promise<void>;
  saving: string | null;
}) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ name: "", displayName: "", baseUrl: "", apiKey: "" });
  const key = "gateway:new";

  return open ? (
    <form
      className="flex flex-wrap items-end gap-2 rounded-lg border border-zinc-200 p-3 dark:border-zinc-800"
      onSubmit={(e) => {
        e.preventDefault();
        if (!form.name.trim() || saving === key) return;
        void run(key, async () => {
          await upsertGateway({
            name: form.name.trim(), displayName: form.displayName.trim() || form.name.trim(),
            baseUrl: form.baseUrl.trim() || undefined,
            apiKey: form.apiKey.trim() || undefined,
          });
          setForm({ name: "", displayName: "", baseUrl: "", apiKey: "" });
          setOpen(false);
          await onSaved();
        }, "Gateway saved");
      }}
    >
      <div><Label htmlFor="ng-name" className="text-[11px]">Name (id)</Label><Input id="ng-name" className="w-36" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="openrouter" /></div>
      <div><Label htmlFor="ng-display" className="text-[11px]">Display name</Label><Input id="ng-display" className="w-40" value={form.displayName} onChange={(e) => setForm({ ...form, displayName: e.target.value })} placeholder="OpenRouter" /></div>
      <div><Label htmlFor="ng-base-url" className="text-[11px]">Base URL</Label><Input id="ng-base-url" className="w-56" value={form.baseUrl} onChange={(e) => setForm({ ...form, baseUrl: e.target.value })} placeholder="https://openrouter.ai/api/v1" /></div>
      <div><Label htmlFor="ng-api-key" className="text-[11px]">API key</Label><Input id="ng-api-key" className="w-48" type="password" autoComplete="off" value={form.apiKey} onChange={(e) => setForm({ ...form, apiKey: e.target.value })} placeholder="sk-or-…" /></div>
      <Button type="submit" size="sm" disabled={!form.name.trim() || saving === key} className="cursor-pointer disabled:cursor-not-allowed">
        {saving === key ? <Loader2 className="size-4 animate-spin" /> : <Save className="size-4" />} Save
      </Button>
      <Button size="sm" variant="ghost" type="button" onClick={() => setOpen(false)}>Cancel</Button>
    </form>
  ) : (
    <Button onClick={() => setOpen(true)}><Plus className="size-4" /> Add gateway</Button>
  );
}
