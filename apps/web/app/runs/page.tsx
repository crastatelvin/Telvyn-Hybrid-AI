"use client";

import { Activity, Brain, CalendarClock, FileText, Link2, Loader2, Play, Plus, ShieldCheck, Trash2, UserCog, X } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type {
  AgentApproval,
  AgentMemory,
  AgentProfile,
  AgentRun,
  AgentRunDetail,
  AgentSchedule,
  AgentToolInvocation,
  MeResponse,
  ProviderOption,
  Workspace,
} from "@/lib/types";
import { AppNav } from "@/components/AppNav";

function statusBadge(status: string) {
  const map: Record<string, string> = {
    pending: "bg-amber-500/10 text-amber-300 border-amber-500/30",
    running: "bg-blue-500/10 text-blue-300 border-blue-500/30 animate-pulse",
    waiting_approval: "bg-amber-500/10 text-amber-300 border-amber-500/30",
    approved: "bg-blue-500/10 text-blue-300 border-blue-500/30",
    completed: "bg-emerald-500/10 text-emerald-300 border-emerald-500/30",
    budget_exhausted: "bg-amber-500/10 text-amber-300 border-amber-500/30",
    failed: "bg-red-500/10 text-red-300 border-red-500/30",
    cancelled: "bg-zinc-500/10 text-zinc-300 border-zinc-500/30",
    rejected: "bg-red-500/10 text-red-300 border-red-500/30",
    paused: "bg-sky-500/10 text-sky-300 border-sky-500/30",
  };
  return map[status] ?? "border-zinc-500/30 text-zinc-400";
}

function formatTime(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString();
}

function preview(value: unknown): string {
  if (value === null || value === undefined) return "—";
  const text = typeof value === "string" ? value : JSON.stringify(value);
  return text.length > 220 ? text.slice(0, 220) + "…" : text;
}

function defaultScheduleTime(): string {
  const d = new Date(Date.now() + 60 * 60 * 1000);
  const offset = d.getTimezoneOffset();
  return new Date(d.getTime() - offset * 60000).toISOString().slice(0, 16);
}

function JsonCell({ value }: { value: unknown }) {
  const full = value === null || value === undefined ? "—" : typeof value === "string" ? value : JSON.stringify(value);
  return (
    <span className="block max-w-[260px] truncate font-mono text-[10px] text-zinc-500" title={full}>
      {preview(value)}
    </span>
  );
}

export default function RunsPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [me, setMe] = useState<MeResponse | null>(null);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspaceId, setWorkspaceId] = useState("");
  const [runs, setRuns] = useState<AgentRun[]>([]);
  const [schedules, setSchedules] = useState<AgentSchedule[]>([]);
  const [memories, setMemories] = useState<AgentMemory[]>([]);
  const [profiles, setProfiles] = useState<AgentProfile[]>([]);
  const [profileId, setProfileId] = useState("");
  const [providers, setProviders] = useState<ProviderOption[]>([]);
  const [detail, setDetail] = useState<AgentRunDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [goalInput, setGoalInput] = useState("");
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [maxSteps, setMaxSteps] = useState("20");
  const [maxTokens, setMaxTokens] = useState("100000");
  const [maxCost, setMaxCost] = useState("");
  const [requiresApproval, setRequiresApproval] = useState(false);
  const [planningEnabled, setPlanningEnabled] = useState(false);
  const [criticEnabled, setCriticEnabled] = useState(false);
  const activeRunId = searchParams.get("run") ?? "";
  const viewDetail = !!activeRunId;

  const loadDetail = useCallback(async (runId: string) => {
    if (!workspaceId) return;
    try {
      const d = await api.agentRun(runId, workspaceId);
      setDetail(d);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load run details.");
    }
  }, [workspaceId]);

  const load = useCallback(async () => {
    if (!workspaceId) return;
    setLoading(true);
    try {
      const [rows, scheduleRows, memoryRows, profileRows] = await Promise.all([
        api.agentRuns(workspaceId, { limit: 50 }),
        api.agentSchedules(workspaceId),
        api.agentMemories(workspaceId),
        api.agentProfiles(),
      ]);
      setRuns(rows);
      setSchedules(scheduleRows);
      setMemories(memoryRows);
      setProfiles(profileRows);
      if (viewDetail) {
        await loadDetail(activeRunId);
      } else {
        setDetail(null);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load runs.");
    } finally {
      setLoading(false);
    }
  }, [workspaceId, viewDetail, activeRunId, loadDetail]);

  useEffect(() => {
    (async () => {
      try {
        const profile = await api.me();
        setMe(profile);
        const ws = await api.workspaces();
        setWorkspaces(ws);
        const defaultWs = ws.find((w) => w.id === profile.active_org_id) ?? ws[0];
        if (defaultWs) {
          setWorkspaceId(defaultWs.id);
        }
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Failed to load session.");
      }
    })();
  }, []);

  useEffect(() => {
    if (!workspaceId) return;
    (async () => {
      try {
        const options = await api.providerOptions(workspaceId);
        setProviders(options);
        const first = options[0];
        setProvider(first?.provider ?? "");
        setModel(first?.default_model ?? "");
      } catch {
        // Provider list is optional; the backend falls back to configured defaults.
      }
    })();
  }, [workspaceId]);

  useEffect(() => {
    load();
  }, [load]);

  const detailStatus = detail?.status;
  useEffect(() => {
    if (!viewDetail || !detailStatus) return;
    if (!["pending", "running"].includes(detailStatus)) return;
    const controller = new AbortController();
    let closed = false;
    (async () => {
      try {
        await api.streamAgentRun(
          activeRunId,
          workspaceId,
          (event) => {
            if (closed) return;
            if (event.type === "status") {
              setDetail((prev) => (prev ? { ...prev, ...event.run } : prev));
            } else if (event.type === "step") {
              setDetail((prev) => {
                if (!prev) return prev;
                const steps = prev.steps.filter((s) => s.id !== event.step.id);
                return {
                  ...prev,
                  steps: [...steps, event.step].sort((a, b) => a.step_number - b.step_number),
                };
              });
            } else if (event.type === "done") {
              setDetail((prev) => (prev ? { ...prev, ...event.run } : prev));
              void load();
            }
          },
          controller.signal,
        );
      } catch {
        // Stream unavailable: the polling fallback below still refreshes.
      }
    })();
    const timer = setInterval(() => {
      void load();
    }, 5000);
    return () => {
      closed = true;
      controller.abort();
      clearInterval(timer);
    };
  }, [viewDetail, detailStatus, activeRunId, workspaceId, load]);

  const activeRole =
    me?.orgs.find((o) => o.id === me.active_org_id)?.role ?? me?.orgs[0]?.role ?? "viewer";
  const canWrite = activeRole !== "viewer";
  const selectedProvider = providers.find((p) => p.provider === provider);

  async function createRun() {
    if (!goalInput.trim()) return;
    setCreating(true);
    setError(null);
    try {
      await api.agentRunCreate(workspaceId, {
        agent_type: "general",
        goal: goalInput,
        provider: provider || null,
        model: model || null,
        max_steps: Number(maxSteps) || 20,
        max_tokens: Number(maxTokens) || 100000,
        max_cost_usd: maxCost.trim() ? Number(maxCost) : null,
        requires_approval: requiresApproval,
        planning_enabled: planningEnabled,
        critic_enabled: criticEnabled,
        profile_id: profileId || null,
      });
      setGoalInput("");
      setRequiresApproval(false);
      setPlanningEnabled(false);
      setCriticEnabled(false);
      setNotice("Agent run created.");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create run.");
    } finally {
      setCreating(false);
    }
  }

  async function executeRun(runId: string) {
    setError(null);
    try {
      await api.agentRunExecute(runId, workspaceId);
      setNotice("Run executed.");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to execute run.");
    }
  }

  async function resumeRun(runId: string, action: "allow" | "deny", reason?: string, approvalId?: string) {
    setError(null);
    try {
      await api.agentRunResume(runId, workspaceId, {
        ...(approvalId ? { approval_id: approvalId } : {}),
        action,
        reason,
      });
      setNotice(`Run ${action === "allow" ? "allowed" : "denied"}.`);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : `Failed to ${action} run.`);
    }
  }

  async function cancelRun(runId: string, reason?: string) {
    if (!confirm("Cancel this agent run?")) return;
    setError(null);
    try {
      await api.agentRunCancel(runId, workspaceId, { reason });
      setNotice("Run cancelled.");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to cancel run.");
    }
  }

  async function pauseRun(runId: string, reason?: string) {
    setError(null);
    try {
      await api.agentRunPause(runId, workspaceId, reason ? { reason } : undefined);
      setNotice("Run paused.");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to pause run.");
    }
  }

  async function continueRun(runId: string) {
    setError(null);
    try {
      await api.agentRunContinue(runId, workspaceId);
      setNotice("Run continued.");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to continue run.");
    }
  }

  async function replayRun(runId: string, reason?: string, fromCheckpoint?: number) {
    setError(null);
    try {
      await api.agentRunReplay(runId, workspaceId, {
        reason,
        from_checkpoint: fromCheckpoint ?? null,
      });
      setNotice(
        fromCheckpoint ? `Run branched from checkpoint ${fromCheckpoint}.` : "Run replayed.",
      );
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to replay run.");
    }
  }

  if (loading && !me) return <Loader2 className="w-8 h-8" />;

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-200">
      <AppNav me={me as MeResponse} />
      <main className="max-w-6xl mx-auto p-4 sm:p-6">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 mb-6">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">Agent Runs</h1>
            <p className="text-zinc-500 text-sm">
              Inspector for agent runs, tool invocations, approvals, and schedules.
            </p>
          </div>
          {!viewDetail && canWrite && (
            <div className="flex flex-col gap-2 sm:items-end">
              <div className="flex items-end gap-2">
                <input
                  className="flex-1 rounded-lg border border-zinc-800 bg-zinc-900 p-2 text-sm focus:outline-none focus:border-brand-500"
                  placeholder="Run goal…"
                  value={goalInput}
                  onChange={(e) => setGoalInput(e.target.value)}
                />
                <button
                  onClick={createRun}
                  disabled={creating || !goalInput.trim() || !workspaceId}
                  className="btn disabled:opacity-50"
                >
                  {creating ? <Loader2 className="w-4 h-4" /> : <Play size={14} />} Create run
                </button>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <select
                  aria-label="Agent profile"
                  value={profileId}
                  onChange={(e) => setProfileId(e.target.value)}
                  className="rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5"
                >
                  <option value="">No profile</option>
                  {profiles
                    .filter((p) => p.enabled)
                    .map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                </select>
                <select
                  aria-label="Provider"
                  value={provider}
                  onChange={(e) => {
                    const next = e.target.value;
                    setProvider(next);
                    const option = providers.find((p) => p.provider === next);
                    setModel(option?.default_model ?? "");
                  }}
                  className="rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5"
                >
                  <option value="">Default provider</option>
                  {providers.map((p) => (
                    <option key={p.provider} value={p.provider}>
                      {p.label}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="Model"
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  className="rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5"
                >
                  {(selectedProvider?.models ?? []).map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                  {!selectedProvider && model && <option value={model}>{model}</option>}
                </select>
                <label className="flex items-center gap-1 text-zinc-400">
                  Steps
                  <input
                    type="number"
                    min={1}
                    max={100}
                    value={maxSteps}
                    onChange={(e) => setMaxSteps(e.target.value)}
                    className="w-16 rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5"
                  />
                </label>
                <label className="flex items-center gap-1 text-zinc-400">
                  Tokens
                  <input
                    type="number"
                    min={1000}
                    max={1000000}
                    step={1000}
                    value={maxTokens}
                    onChange={(e) => setMaxTokens(e.target.value)}
                    className="w-24 rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5"
                  />
                </label>
                <label className="flex items-center gap-1 text-zinc-400">
                  Max $
                  <input
                    type="number"
                    min={0.01}
                    step={0.01}
                    placeholder="none"
                    value={maxCost}
                    onChange={(e) => setMaxCost(e.target.value)}
                    className="w-20 rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5"
                  />
                </label>
                <label className="flex items-center gap-1 text-zinc-400">
                  <input
                    type="checkbox"
                    checked={requiresApproval}
                    onChange={(e) => setRequiresApproval(e.target.checked)}
                  />
                  Require approval
                </label>
                <label className="flex items-center gap-1 text-zinc-400">
                  <input
                    type="checkbox"
                    checked={planningEnabled}
                    onChange={(e) => setPlanningEnabled(e.target.checked)}
                  />
                  Plan + reflect
                </label>
                <label className="flex items-center gap-1 text-zinc-400">
                  <input
                    type="checkbox"
                    checked={criticEnabled}
                    onChange={(e) => setCriticEnabled(e.target.checked)}
                  />
                  Critic
                </label>
              </div>
            </div>
          )}
        </div>

        {error && (
          <div className="mb-4 flex items-start justify-between gap-3 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300">
            <span>{error}</span>
            <button onClick={() => setError(null)} aria-label="Dismiss error">
              <X size={14} />
            </button>
          </div>
        )}
        {notice && (
          <div className="mb-4 flex items-start justify-between gap-3 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-sm text-emerald-300">
            <span>{notice}</span>
            <button onClick={() => setNotice(null)} aria-label="Dismiss notice">
              <X size={14} />
            </button>
          </div>
        )}

        {viewDetail && detail ? (
          <div className="mb-4 flex items-center gap-2">
            <Link2 size={16} className="cursor-pointer text-zinc-400 hover:text-white" onClick={() => router.push("/runs")} />
            <h2 className="text-lg font-semibold">Run {detail.id.slice(0, 8)}</h2>
            {detail.parent_run_id && (
              <button
                onClick={() => router.push(`/runs?run=${detail.parent_run_id}`)}
                className="ml-1 rounded border border-violet-500/30 px-1.5 py-0.5 text-[10px] text-violet-300 hover:bg-violet-500/10"
              >
                sub-run of {detail.parent_run_id.slice(0, 8)}
              </button>
            )}
            <span className={`ml-2 px-2 py-0.5 rounded text-xs border ${statusBadge(detail.status)}`}>
              {detail.status}
            </span>
          </div>
        ) : (
          <div className="flex items-center gap-2 mb-6">
            <label className="text-sm text-zinc-400">Workspace</label>
            <select
              value={workspaceId}
              onChange={(e) => setWorkspaceId(e.target.value)}
              className="rounded-lg border border-zinc-800 bg-zinc-900 p-2 text-sm focus:outline-none focus:border-brand-500"
            >
              {workspaces.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name}
                </option>
              ))}
            </select>
          </div>
        )}

        {viewDetail && detail ? (
          <RunDetail
            run={detail}
            workspaceId={workspaceId}
            onExecute={() => executeRun(detail.id)}
            onResume={(action, reason, approvalId) => resumeRun(detail.id, action, reason, approvalId)}
            onCancel={(reason) => cancelRun(detail.id, reason)}
            onPause={(reason) => pauseRun(detail.id, reason)}
            onContinue={() => continueRun(detail.id)}
            onReplay={(reason, fromCheckpoint) => replayRun(detail.id, reason, fromCheckpoint)}
            canWrite={canWrite}
          />
        ) : (
          <>
            <RunList
              runs={runs}
              onExecute={executeRun}
              onResume={(runId, action, reason) => resumeRun(runId, action, reason)}
              onCancel={cancelRun}
              onReplay={replayRun}
              canWrite={canWrite}
            />
            <MemoriesPanel
              memories={memories}
              workspaceId={workspaceId}
              canWrite={canWrite}
              currentUserId={me?.user.id ?? ""}
              canAdmin={["owner", "admin"].includes(activeRole)}
              onChanged={load}
              onError={setError}
              onNotice={setNotice}
            />
            <ProfilesPanel
              profiles={profiles}
              canAdmin={["owner", "admin"].includes(activeRole)}
              onChanged={load}
              onError={setError}
              onNotice={setNotice}
            />
            <SchedulesPanel
              schedules={schedules}
              workspaceId={workspaceId}
              canWrite={canWrite}
              onChanged={load}
              onError={setError}
              onNotice={setNotice}
            />
          </>
        )}
      </main>
    </div>
  );
}

function RunList({
  runs,
  onExecute,
  onResume,
  onCancel,
  onReplay,
  canWrite,
}: {
  runs: AgentRun[];
  onExecute: (runId: string) => void;
  onResume: (runId: string, action: "allow" | "deny", reason?: string) => void;
  onCancel: (runId: string, reason?: string) => void;
  onReplay: (runId: string, reason?: string) => void;
  canWrite: boolean;
}) {
  if (runs.length === 0) {
    return (
      <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-8 text-center">
        <p className="text-zinc-500">No agent runs yet. Create your first run above.</p>
      </div>
    );
  }
  return (
    <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-zinc-800 bg-zinc-900">
            <th className="p-3 font-medium text-zinc-400">ID</th>
            <th className="p-3 font-medium text-zinc-400">Type</th>
            <th className="p-3 font-medium text-zinc-400">Goal</th>
            <th className="p-3 font-medium text-zinc-400">Model</th>
            <th className="p-3 font-medium text-zinc-400">Status</th>
            <th className="p-3 font-medium text-zinc-400">Steps</th>
            <th className="p-3 font-medium text-zinc-400">Tokens</th>
            <th className="p-3 font-medium text-zinc-400">Cost</th>
            <th className="p-3 font-medium text-zinc-400">Created</th>
            <th className="p-3 font-medium text-zinc-400">Actions</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-zinc-800">
          {runs.map((run) => (
            <tr key={run.id}>
              <td className="p-3 font-mono text-xs text-zinc-400">{run.id.slice(0, 8)}</td>
              <td className="p-3 text-zinc-300">{run.agent_type}</td>
              <td className="p-3 truncate max-w-xs" title={run.goal}>{run.goal}</td>
              <td className="p-3 text-xs text-zinc-400">
                {run.provider || "default"}
                {run.model ? ` · ${run.model}` : ""}
              </td>
              <td className="p-3">
                <span className={`px-2 py-0.5 rounded text-xs border ${statusBadge(run.status)}`}>
                  {run.status.replace("_", " ")}
                </span>
              </td>
              <td className="p-3 text-zinc-400">{run.step_count}</td>
              <td className="p-3 text-zinc-400">{run.tokens_used}</td>
              <td className="p-3 font-mono text-xs text-zinc-400">${run.cost_usd.toFixed(4)}</td>
              <td className="p-3 text-zinc-400">{formatTime(run.created_at)}</td>
              <td className="p-3">
                <div className="flex items-center gap-1">
                  <button
                    onClick={() => onExecute(run.id)}
                    disabled={!canWrite || !["pending", "running", "approved"].includes(run.status)}
                    className="btn-xs px-2 py-1 text-xs border border-zinc-700 hover:border-zinc-500 disabled:opacity-40"
                  >
                    Execute
                  </button>
                  {run.status === "waiting_approval" && canWrite && (
                    <>
                      <button
                        onClick={() => onResume(run.id, "allow")}
                        className="btn-xs px-2 py-1 text-xs border border-emerald-500/30 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20"
                      >
                        Allow
                      </button>
                      <button
                        onClick={() => onResume(run.id, "deny")}
                        className="btn-xs px-2 py-1 text-xs border border-red-500/30 bg-red-500/10 text-red-300 hover:bg-red-500/20"
                      >
                        Deny
                      </button>
                    </>
                  )}
                  <button
                    onClick={() => onCancel(run.id)}
                    disabled={!canWrite || ["completed", "failed", "cancelled", "rejected", "budget_exhausted"].includes(run.status)}
                    className="btn-xs px-2 py-1 text-xs border border-zinc-700 hover:border-zinc-500 disabled:opacity-40"
                  >
                    Cancel
                  </button>
                  <button
                    onClick={() => onReplay(run.id)}
                    disabled={!canWrite}
                    className="btn-xs px-2 py-1 text-xs border border-zinc-700 hover:border-zinc-500 disabled:opacity-40"
                  >
                    Replay
                  </button>
                  <button
                    onClick={() => (window.location.search = `?run=${run.id}`)}
                    className="btn-xs px-2 py-1 text-xs border border-zinc-700 hover:border-zinc-500"
                  >
                    View
                  </button>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function MemoriesPanel({
  memories,
  workspaceId,
  canWrite,
  currentUserId,
  canAdmin,
  onChanged,
  onError,
  onNotice,
}: {
  memories: AgentMemory[];
  workspaceId: string;
  canWrite: boolean;
  currentUserId: string;
  canAdmin: boolean;
  onChanged: () => Promise<void>;
  onError: (message: string) => void;
  onNotice: (message: string) => void;
}) {
  const [content, setContent] = useState("");
  const [scope, setScope] = useState<"user" | "workspace">("workspace");
  const [kind, setKind] = useState<"fact" | "preference" | "entity">("fact");
  const [key, setKey] = useState("");
  const [ttlDays, setTtlDays] = useState("");
  const [busy, setBusy] = useState(false);

  async function createMemory() {
    if (!content.trim() || !workspaceId) return;
    setBusy(true);
    try {
      await api.agentMemoryCreate(workspaceId, {
        content: content.trim(),
        scope,
        kind,
        key: key.trim() || null,
        ttl_days: ttlDays.trim() ? Number(ttlDays) : null,
      });
      setContent("");
      setKey("");
      setTtlDays("");
      onNotice("Memory saved with your consent.");
      await onChanged();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : "Failed to save memory.");
    } finally {
      setBusy(false);
    }
  }

  async function removeMemory(memory: AgentMemory) {
    if (!confirm("Delete this memory permanently?")) return;
    try {
      await api.agentMemoryDelete(memory.id, workspaceId);
      onNotice("Memory deleted.");
      await onChanged();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : "Failed to delete memory.");
    }
  }

  function canDelete(memory: AgentMemory): boolean {
    if (!canWrite) return false;
    if (memory.scope === "user" && memory.user_id !== currentUserId && !canAdmin) return false;
    return true;
  }

  return (
    <section className="mt-8">
      <div className="mb-3 flex items-center gap-2">
        <Brain size={16} className="text-zinc-400" />
        <h2 className="text-lg font-semibold">Memories ({memories.length})</h2>
      </div>
      <p className="mb-3 text-xs text-zinc-500">
        Memories are only saved when you add one here or approve a remember tool call. Agents recall
        visible memories as untrusted context; deleting a memory removes it immediately. Conversation
        summaries are created automatically every few messages.
      </p>
      {canWrite && (
        <div className="mb-3 flex flex-wrap items-end gap-2 rounded-lg border border-zinc-800 bg-zinc-900/50 p-3">
          <input
            className="min-w-[220px] flex-1 rounded-lg border border-zinc-800 bg-zinc-900 p-2 text-sm focus:outline-none focus:border-brand-500"
            placeholder="Fact, preference, or entity note to remember…"
            value={content}
            onChange={(e) => setContent(e.target.value)}
          />
          <select
            aria-label="Memory scope"
            value={scope}
            onChange={(e) => setScope(e.target.value as "user" | "workspace")}
            className="rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5 text-xs"
          >
            <option value="workspace">Workspace</option>
            <option value="user">Only me</option>
          </select>
          <select
            aria-label="Memory kind"
            value={kind}
            onChange={(e) => setKind(e.target.value as "fact" | "preference" | "entity")}
            className="rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5 text-xs"
          >
            <option value="fact">Fact</option>
            <option value="preference">Preference</option>
            <option value="entity">Entity</option>
          </select>
          <input
            className="w-32 rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5 text-xs"
            placeholder="Key (optional)"
            value={key}
            onChange={(e) => setKey(e.target.value)}
          />
          <label className="text-xs text-zinc-400">
            TTL days
            <input
              type="number"
              min={1}
              max={3650}
              placeholder="default"
              value={ttlDays}
              onChange={(e) => setTtlDays(e.target.value)}
              className="ml-1 w-20 rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5"
            />
          </label>
          <button
            onClick={createMemory}
            disabled={busy || !content.trim() || !workspaceId}
            className="btn disabled:opacity-50"
          >
            {busy ? <Loader2 className="w-4 h-4" /> : <Plus size={14} />} Save memory
          </button>
        </div>
      )}
      {memories.length === 0 ? (
        <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-6 text-center text-sm text-zinc-500">
          No memories stored yet.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-zinc-800 bg-zinc-900/50">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-zinc-800 bg-zinc-900">
                <th className="p-2 font-medium text-zinc-400">Content</th>
                <th className="p-2 font-medium text-zinc-400">Scope</th>
                <th className="p-2 font-medium text-zinc-400">Kind</th>
                <th className="p-2 font-medium text-zinc-400">Key</th>
                <th className="p-2 font-medium text-zinc-400">Source</th>
                <th className="p-2 font-medium text-zinc-400">Expires</th>
                <th className="p-2 font-medium text-zinc-400">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800">
              {memories.map((memory) => (
                <tr key={memory.id}>
                  <td className="max-w-md whitespace-pre-wrap break-words p-2 text-zinc-200">
                    {memory.content.length > 400 ? memory.content.slice(0, 400) + "…" : memory.content}
                  </td>
                  <td className="p-2 text-zinc-400">{memory.scope}</td>
                  <td className="p-2 text-zinc-400">{memory.kind}</td>
                  <td className="p-2 font-mono text-zinc-500">{memory.key ?? "—"}</td>
                  <td className="p-2 text-zinc-500">{memory.source}</td>
                  <td className="p-2 text-zinc-500">{formatTime(memory.expires_at)}</td>
                  <td className="p-2">
                    {canDelete(memory) ? (
                      <button
                        onClick={() => removeMemory(memory)}
                        aria-label="Delete memory"
                        className="rounded border border-red-500/30 p-1 text-red-300 hover:bg-red-500/10"
                      >
                        <Trash2 size={12} />
                      </button>
                    ) : (
                      <span className="text-zinc-600">—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function ProfilesPanel({
  profiles,
  canAdmin,
  onChanged,
  onError,
  onNotice,
}: {
  profiles: AgentProfile[];
  canAdmin: boolean;
  onChanged: () => Promise<void>;
  onError: (message: string) => void;
  onNotice: (message: string) => void;
}) {
  const [name, setName] = useState("");
  const [instructions, setInstructions] = useState("");
  const [allowedTools, setAllowedTools] = useState("");
  const [agentType, setAgentType] = useState("general");
  const [maxSteps, setMaxSteps] = useState("20");
  const [planning, setPlanning] = useState(false);
  const [critic, setCritic] = useState(false);
  const [busy, setBusy] = useState(false);

  async function createProfile() {
    if (!name.trim()) return;
    setBusy(true);
    try {
      await api.agentProfileCreate({
        name: name.trim(),
        instructions: instructions.trim() || null,
        allowed_tools: allowedTools.trim()
          ? allowedTools
              .split(",")
              .map((item) => item.trim())
              .filter(Boolean)
          : null,
        agent_type: agentType,
        max_steps: Number(maxSteps) || 20,
        planning_enabled: planning,
        critic_enabled: critic,
      });
      setName("");
      setInstructions("");
      setAllowedTools("");
      setMaxSteps("20");
      setPlanning(false);
      setCritic(false);
      onNotice("Profile created.");
      await onChanged();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : "Failed to create profile.");
    } finally {
      setBusy(false);
    }
  }

  async function toggle(profile: AgentProfile) {
    try {
      await api.agentProfileUpdate(profile.id, { enabled: !profile.enabled });
      onNotice(profile.enabled ? "Profile disabled." : "Profile enabled.");
      await onChanged();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : "Failed to update profile.");
    }
  }

  async function remove(profile: AgentProfile) {
    if (!confirm(`Delete profile "${profile.name}"? Existing runs keep their snapshot.`)) return;
    try {
      await api.agentProfileDelete(profile.id);
      onNotice("Profile deleted.");
      await onChanged();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : "Failed to delete profile.");
    }
  }

  return (
    <section className="mt-8">
      <div className="mb-3 flex items-center gap-2">
        <UserCog size={16} className="text-zinc-400" />
        <h2 className="text-lg font-semibold">Profiles ({profiles.length})</h2>
      </div>
      <p className="mb-3 text-xs text-zinc-500">
        A profile bundles instructions, a tool allowlist, model defaults, budgets, and planning/critic
        flags. Selecting one when creating a run snapshots it into that run, so later edits do not
        change existing runs.
      </p>
      {canAdmin && (
        <div className="mb-3 flex flex-wrap items-end gap-2 rounded-lg border border-zinc-800 bg-zinc-900/50 p-3">
          <input
            className="w-40 rounded-lg border border-zinc-800 bg-zinc-900 p-2 text-sm focus:outline-none focus:border-brand-500"
            placeholder="Profile name"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <input
            className="min-w-[220px] flex-1 rounded-lg border border-zinc-800 bg-zinc-900 p-2 text-sm focus:outline-none focus:border-brand-500"
            placeholder="Instructions (optional)"
            value={instructions}
            onChange={(e) => setInstructions(e.target.value)}
          />
          <input
            className="w-56 rounded-lg border border-zinc-800 bg-zinc-900 p-2 text-xs"
            placeholder="Allowed tools, comma separated"
            value={allowedTools}
            onChange={(e) => setAllowedTools(e.target.value)}
          />
          <select
            aria-label="Profile agent type"
            value={agentType}
            onChange={(e) => setAgentType(e.target.value)}
            className="rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5 text-xs"
          >
            {["general", "researcher", "coder", "analyst"].map((type) => (
              <option key={type} value={type}>
                {type}
              </option>
            ))}
          </select>
          <label className="text-xs text-zinc-400">
            Steps
            <input
              type="number"
              min={1}
              max={100}
              value={maxSteps}
              onChange={(e) => setMaxSteps(e.target.value)}
              className="ml-1 w-16 rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5"
            />
          </label>
          <label className="flex items-center gap-1 text-zinc-400">
            <input type="checkbox" checked={planning} onChange={(e) => setPlanning(e.target.checked)} />
            Plan
          </label>
          <label className="flex items-center gap-1 text-zinc-400">
            <input type="checkbox" checked={critic} onChange={(e) => setCritic(e.target.checked)} />
            Critic
          </label>
          <button
            onClick={createProfile}
            disabled={busy || !name.trim()}
            className="btn disabled:opacity-50"
          >
            {busy ? <Loader2 className="w-4 h-4" /> : <Plus size={14} />} Add profile
          </button>
        </div>
      )}
      {profiles.length === 0 ? (
        <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-6 text-center text-sm text-zinc-500">
          No profiles yet.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-zinc-800 bg-zinc-900/50">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-zinc-800 bg-zinc-900">
                <th className="p-2 font-medium text-zinc-400">Name</th>
                <th className="p-2 font-medium text-zinc-400">Type</th>
                <th className="p-2 font-medium text-zinc-400">Allowed tools</th>
                <th className="p-2 font-medium text-zinc-400">Model</th>
                <th className="p-2 font-medium text-zinc-400">Steps</th>
                <th className="p-2 font-medium text-zinc-400">Flags</th>
                <th className="p-2 font-medium text-zinc-400">Status</th>
                <th className="p-2 font-medium text-zinc-400">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800">
              {profiles.map((profile) => (
                <tr key={profile.id}>
                  <td className="p-2 text-zinc-200">
                    {profile.name}
                    {profile.instructions && (
                      <span className="block max-w-xs truncate text-[10px] text-zinc-500" title={profile.instructions}>
                        {profile.instructions}
                      </span>
                    )}
                  </td>
                  <td className="p-2 text-zinc-400">{profile.agent_type}</td>
                  <td className="p-2 font-mono text-zinc-500">
                    {profile.allowed_tools ? profile.allowed_tools.join(", ") : "all"}
                  </td>
                  <td className="p-2 text-zinc-400">{profile.model ?? "default"}</td>
                  <td className="p-2 text-zinc-400">{profile.max_steps}</td>
                  <td className="p-2 text-zinc-500">
                    {[profile.planning_enabled ? "plan" : null, profile.critic_enabled ? "critic" : null]
                      .filter(Boolean)
                      .join(" · ") || "—"}
                  </td>
                  <td className="p-2">
                    <span
                      className={`px-1.5 py-0.5 rounded border text-[10px] ${
                        profile.enabled
                          ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                          : "border-zinc-600 text-zinc-400"
                      }`}
                    >
                      {profile.enabled ? "enabled" : "disabled"}
                    </span>
                  </td>
                  <td className="p-2">
                    {canAdmin ? (
                      <div className="flex gap-1">
                        <button
                          onClick={() => toggle(profile)}
                          className="rounded border border-zinc-700 px-1.5 py-0.5 text-[10px] text-zinc-300 hover:bg-zinc-800"
                        >
                          {profile.enabled ? "Disable" : "Enable"}
                        </button>
                        <button
                          onClick={() => remove(profile)}
                          aria-label="Delete profile"
                          className="rounded border border-red-500/30 p-1 text-red-300 hover:bg-red-500/10"
                        >
                          <Trash2 size={12} />
                        </button>
                      </div>
                    ) : (
                      <span className="text-zinc-600">—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function SchedulesPanel({
  schedules,
  workspaceId,
  canWrite,
  onChanged,
  onError,
  onNotice,
}: {
  schedules: AgentSchedule[];
  workspaceId: string;
  canWrite: boolean;
  onChanged: () => Promise<void>;
  onError: (message: string) => void;
  onNotice: (message: string) => void;
}) {
  const [goal, setGoal] = useState("");
  const [intervalMinutes, setIntervalMinutes] = useState("");
  const [nextRunAt, setNextRunAt] = useState(defaultScheduleTime);
  const [busy, setBusy] = useState(false);

  async function createSchedule() {
    if (!goal.trim() || !workspaceId) return;
    setBusy(true);
    try {
      await api.agentScheduleCreate(workspaceId, {
        agent_type: "general",
        goal: goal.trim(),
        interval_seconds: intervalMinutes.trim() ? Math.round(Number(intervalMinutes) * 60) : null,
        next_run_at: new Date(nextRunAt).toISOString(),
        enabled: true,
        requires_approval: false,
      });
      setGoal("");
      setIntervalMinutes("");
      setNextRunAt(defaultScheduleTime());
      onNotice("Schedule created.");
      await onChanged();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : "Failed to create schedule.");
    } finally {
      setBusy(false);
    }
  }

  async function toggle(schedule: AgentSchedule) {
    try {
      if (schedule.enabled) {
        await api.agentScheduleDisable(schedule.id, workspaceId);
        onNotice("Schedule disabled.");
      } else {
        await api.agentScheduleEnable(schedule.id, workspaceId);
        onNotice("Schedule enabled.");
      }
      await onChanged();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : "Failed to update schedule.");
    }
  }

  async function remove(schedule: AgentSchedule) {
    if (!confirm("Delete this schedule?")) return;
    try {
      await api.agentScheduleDelete(schedule.id, workspaceId);
      onNotice("Schedule deleted.");
      await onChanged();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : "Failed to delete schedule.");
    }
  }

  return (
    <section className="mt-8">
      <div className="mb-3 flex items-center gap-2">
        <CalendarClock size={16} className="text-zinc-400" />
        <h2 className="text-lg font-semibold">Schedules ({schedules.length})</h2>
      </div>
      {canWrite && (
        <div className="mb-3 flex flex-wrap items-end gap-2 rounded-lg border border-zinc-800 bg-zinc-900/50 p-3">
          <input
            className="min-w-[200px] flex-1 rounded-lg border border-zinc-800 bg-zinc-900 p-2 text-sm focus:outline-none focus:border-brand-500"
            placeholder="Scheduled goal…"
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
          />
          <label className="text-xs text-zinc-400">
            Repeat (min)
            <input
              type="number"
              min={1}
              max={43200}
              placeholder="one-shot"
              value={intervalMinutes}
              onChange={(e) => setIntervalMinutes(e.target.value)}
              className="ml-1 w-24 rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5"
            />
          </label>
          <label className="text-xs text-zinc-400">
            Next run
            <input
              type="datetime-local"
              value={nextRunAt}
              onChange={(e) => setNextRunAt(e.target.value)}
              className="ml-1 rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5"
            />
          </label>
          <button
            onClick={createSchedule}
            disabled={busy || !goal.trim() || !workspaceId}
            className="btn disabled:opacity-50"
          >
            {busy ? <Loader2 className="w-4 h-4" /> : <Plus size={14} />} Add schedule
          </button>
        </div>
      )}
      {schedules.length === 0 ? (
        <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-6 text-center text-sm text-zinc-500">
          No schedules yet.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-zinc-800 bg-zinc-900/50">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-zinc-800 bg-zinc-900">
                <th className="p-2 font-medium text-zinc-400">Goal</th>
                <th className="p-2 font-medium text-zinc-400">Repeat</th>
                <th className="p-2 font-medium text-zinc-400">Next run</th>
                <th className="p-2 font-medium text-zinc-400">Last run</th>
                <th className="p-2 font-medium text-zinc-400">Status</th>
                <th className="p-2 font-medium text-zinc-400">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800">
              {schedules.map((schedule) => (
                <tr key={schedule.id}>
                  <td className="max-w-xs truncate p-2 text-zinc-200" title={schedule.goal}>{schedule.goal}</td>
                  <td className="p-2 text-zinc-400">
                    {schedule.interval_seconds ? `${Math.round(schedule.interval_seconds / 60)} min` : "One-shot"}
                  </td>
                  <td className="p-2 text-zinc-400">{formatTime(schedule.next_run_at)}</td>
                  <td className="p-2 text-zinc-400">{formatTime(schedule.last_run_at)}</td>
                  <td className="p-2">
                    <span className={`px-1.5 py-0.5 rounded border text-[10px] ${schedule.enabled ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300" : "border-zinc-600 text-zinc-400"}`}>
                      {schedule.enabled ? "enabled" : "disabled"}
                    </span>
                  </td>
                  <td className="p-2">
                    {canWrite && (
                      <div className="flex items-center gap-1">
                        <button
                          onClick={() => toggle(schedule)}
                          className="rounded border border-zinc-700 px-2 py-1 hover:border-zinc-500"
                        >
                          {schedule.enabled ? "Disable" : "Enable"}
                        </button>
                        <button
                          onClick={() => remove(schedule)}
                          aria-label="Delete schedule"
                          className="rounded border border-red-500/30 p-1 text-red-300 hover:bg-red-500/10"
                        >
                          <Trash2 size={12} />
                        </button>
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function RunDetail({
  run,
  workspaceId,
  onExecute,
  onResume,
  onCancel,
  onPause,
  onContinue,
  onReplay,
  canWrite,
}: {
  run: AgentRunDetail;
  workspaceId: string;
  onExecute: () => void;
  onResume: (action: "allow" | "deny", reason?: string, approvalId?: string) => void;
  onCancel: (reason?: string) => void;
  onPause: (reason?: string) => void;
  onContinue: () => void;
  onReplay: (reason?: string, fromCheckpoint?: number) => void;
  canWrite: boolean;
}) {
  const [approvals, setApprovals] = useState<AgentApproval[]>([]);
  const [invocations, setInvocations] = useState<AgentToolInvocation[]>([]);
  const [branchCheckpoint, setBranchCheckpoint] = useState("");

  useEffect(() => {
    (async () => {
      try {
        const [a, i] = await Promise.all([
          api.agentApprovals(run.id, workspaceId),
          api.agentInvocations(run.id, workspaceId),
        ]);
        setApprovals(a);
        setInvocations(i);
      } catch {
        // Non-fatal: detail page still shows steps.
      }
    })();
  }, [run.id, workspaceId, run.status, run.step_count]);

  const isWaiting = run.status === "waiting_approval";
  const pendingApproval = approvals.find((a) => a.action === "pending");
  const approvalStep = pendingApproval
    ? run.steps.find((step) => step.id === pendingApproval.step_id)
    : undefined;
  const approvalPreview = approvalStep?.output?.preview as
    | { kind?: string; object_key?: string; diff?: string; truncated?: boolean }
    | undefined;
  const resultContent = run.result && typeof run.result.content === "string" ? run.result.content : null;
  const resultSummary = run.result && typeof run.result.summary === "string" ? run.result.summary : null;

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <div className="rounded-lg border border-zinc-800 bg-zinc-900 p-4">
          <p className="text-xs text-zinc-500 mb-1">Goal</p>
          <p className="text-sm">{run.goal}</p>
        </div>
        <div className="rounded-lg border border-zinc-800 bg-zinc-900 p-4">
          <p className="text-xs text-zinc-500 mb-1">Status</p>
          <span className={`inline-block px-2 py-0.5 rounded text-xs border ${statusBadge(run.status)}`}>
            {run.status.replace("_", " ")}
          </span>
          <div className="mt-2 flex flex-wrap gap-1">
            {run.planning_enabled && (
              <span className="rounded border border-violet-500/30 px-1.5 py-0.5 text-[10px] text-violet-300">
                planning
              </span>
            )}
            {run.critic_enabled && (
              <span className="rounded border border-sky-500/30 px-1.5 py-0.5 text-[10px] text-sky-300">
                critic
              </span>
            )}
          </div>
        </div>
        <div className="rounded-lg border border-zinc-800 bg-zinc-900 p-4">
          <p className="text-xs text-zinc-500 mb-1">Provider / Model</p>
          <p className="text-sm">{run.provider || "default"} · {run.model || "default"}</p>
        </div>
        <div className="rounded-lg border border-zinc-800 bg-zinc-900 p-4">
          <p className="text-xs text-zinc-500 mb-1">Budget</p>
          <p className="text-xs text-zinc-300">
            {run.step_count}/{run.max_steps} steps · {run.tokens_used}/{run.max_tokens} tokens
            {run.max_cost_usd != null ? ` · $${run.cost_usd.toFixed(4)}/$${run.max_cost_usd.toFixed(2)}` : ` · $${run.cost_usd.toFixed(4)}`}
          </p>
          <p className="mt-1 text-[10px] text-zinc-500">
            attempt {run.attempt}/{run.max_attempts}
            {run.next_attempt_at ? ` · retry ${formatTime(run.next_attempt_at)}` : ""}
            {run.status === "running" && run.lease_expires_at
              ? ` · lease until ${formatTime(run.lease_expires_at)}`
              : ""}
          </p>
        </div>
      </div>

      {(run.error || resultSummary || resultContent) && (
        <div className={`rounded-lg border p-4 text-sm ${run.error && run.status !== "completed" ? "border-red-500/30 bg-red-500/10 text-red-300" : "border-zinc-800 bg-zinc-900 text-zinc-200"}`}>
          <p className="mb-1 text-xs uppercase tracking-wide text-zinc-500">Result</p>
          {run.error && <p className="mb-2">{run.error}</p>}
          {resultSummary && <p className="mb-2 text-xs text-zinc-400">{resultSummary}</p>}
          {resultContent ? (
            <pre className="whitespace-pre-wrap break-words font-sans text-sm">{resultContent}</pre>
          ) : run.result && !resultContent ? (
            <JsonCell value={run.result} />
          ) : null}
        </div>
      )}

      {isWaiting && pendingApproval && canWrite && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-4">
          <p className="text-xs text-amber-400 mb-2">Pending tool approval</p>
          <p className="text-sm mb-2">
            Tool: <strong>{pendingApproval.tool_name}</strong>
          </p>
          {pendingApproval.expires_at && (
            <p className="mb-2 text-xs text-amber-200/80">
              Expires {formatTime(pendingApproval.expires_at)}
            </p>
          )}
          <div className="mb-3 rounded bg-black/20 p-2 font-mono text-xs text-amber-100">
            {preview(pendingApproval.tool_args)}
          </div>
          {approvalPreview?.diff && (
            <div className="mb-3 rounded bg-black/30 p-2 font-mono text-[10px] leading-relaxed">
              <p className="mb-1 text-amber-300">
                Proposed change to {approvalPreview.object_key}
                {approvalPreview.truncated ? " (truncated)" : ""}
              </p>
              <pre className="max-h-60 overflow-auto whitespace-pre-wrap break-words">
                {approvalPreview.diff.split("\n").map((line, index) => (
                  <span
                    key={index}
                    className={
                      line.startsWith("+") && !line.startsWith("+++")
                        ? "block text-emerald-300"
                        : line.startsWith("-") && !line.startsWith("---")
                          ? "block text-red-300"
                          : line.startsWith("@@")
                            ? "block text-sky-300"
                            : "block text-zinc-400"
                    }
                  >
                    {line}
                  </span>
                ))}
              </pre>
            </div>
          )}
          <div className="flex gap-2">
            <button
              onClick={() => onResume("allow", undefined, pendingApproval.id)}
              className="btn px-3 py-2 text-sm border border-emerald-500/30 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20"
            >
              Allow
            </button>
            <button
              onClick={() => onResume("deny", undefined, pendingApproval.id)}
              className="btn px-3 py-2 text-sm border border-red-500/30 bg-red-500/10 text-red-300 hover:bg-red-500/20"
            >
              Deny
            </button>
          </div>
        </div>
      )}

      <div className="rounded-lg border border-zinc-800 bg-zinc-900 overflow-hidden">
        <div className="border-b border-zinc-800 bg-zinc-900/50 p-3">
          <h3 className="text-sm font-semibold flex items-center gap-1.5">
            <Activity size={14} /> Steps ({run.steps.length})
          </h3>
        </div>
        <div className="max-h-96 overflow-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-zinc-800">
                <th className="p-2 text-left text-zinc-400">#</th>
                <th className="p-2 text-left text-zinc-400">Kind</th>
                <th className="p-2 text-left text-zinc-400">Name</th>
                <th className="p-2 text-left text-zinc-400">Status</th>
                <th className="p-2 text-left text-zinc-400">Input</th>
                <th className="p-2 text-left text-zinc-400">Tokens / Cost</th>
                <th className="p-2 text-left text-zinc-400">Latency</th>
                <th className="p-2 text-left text-zinc-400">Error</th>
              </tr>
            </thead>
            <tbody>
              {run.steps.map((step) => (
                <tr key={step.id} className="border-b border-zinc-800/50 align-top">
                  <td className="p-2 font-mono text-zinc-500">{step.step_number}</td>
                  <td className="p-2 text-zinc-300">{step.kind}</td>
                  <td className="p-2 truncate max-w-xs text-zinc-200" title={step.name}>{step.name}</td>
                  <td className="p-2">
                    <span className={`px-1 py-0.5 rounded text-[10px] border ${statusBadge(step.status)}`}>
                      {step.status}
                    </span>
                  </td>
                  <td className="p-2"><JsonCell value={step.input} /></td>
                  <td className="p-2 whitespace-nowrap font-mono text-zinc-500">
                    {step.tokens_used} / ${step.cost_usd.toFixed(4)}
                  </td>
                  <td className="p-2 text-zinc-500">
                    {step.latency_ms != null ? step.latency_ms + "ms" : "—"}
                  </td>
                  <td className="p-2 text-red-400">
                    {step.error ? <JsonCell value={step.error} /> : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="rounded-lg border border-zinc-800 bg-zinc-900 overflow-hidden">
        <div className="border-b border-zinc-800 bg-zinc-900/50 p-3">
          <h3 className="text-sm font-semibold flex items-center gap-1.5">
            <ShieldCheck size={14} /> Approvals ({approvals.length})
          </h3>
        </div>
        <div className="max-h-64 overflow-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-zinc-800">
                <th className="p-2 text-left text-zinc-400">Tool</th>
                <th className="p-2 text-left text-zinc-400">Args</th>
                <th className="p-2 text-left text-zinc-400">Action</th>
                <th className="p-2 text-left text-zinc-400">Reason</th>
                <th className="p-2 text-left text-zinc-400">Decided</th>
              </tr>
            </thead>
            <tbody>
              {approvals.map((a) => (
                <tr key={a.id} className="border-b border-zinc-800/50 align-top">
                  <td className="p-2 text-zinc-200">{a.tool_name}</td>
                  <td className="p-2"><JsonCell value={a.tool_args} /></td>
                  <td className="p-2 text-zinc-400">{a.action}</td>
                  <td className="p-2 text-zinc-500">{a.reason ?? "—"}</td>
                  <td className="p-2 text-zinc-500">{formatTime(a.decided_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="rounded-lg border border-zinc-800 bg-zinc-900 overflow-hidden">
        <div className="border-b border-zinc-800 bg-zinc-900/50 p-3">
          <h3 className="text-sm font-semibold flex items-center gap-1.5">
            <FileText size={14} /> Tool Invocations ({invocations.length})
          </h3>
        </div>
        <div className="max-h-64 overflow-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-zinc-800">
                <th className="p-2 text-left text-zinc-400">Tool</th>
                <th className="p-2 text-left text-zinc-400">Args</th>
                <th className="p-2 text-left text-zinc-400">Result</th>
                <th className="p-2 text-left text-zinc-400">Approved</th>
                <th className="p-2 text-left text-zinc-400">Latency</th>
                <th className="p-2 text-left text-zinc-400">Error</th>
              </tr>
            </thead>
            <tbody>
              {invocations.map((inv) => (
                <tr key={inv.id} className="border-b border-zinc-800/50 align-top">
                  <td className="p-2 text-zinc-200">{inv.tool_name}</td>
                  <td className="p-2"><JsonCell value={inv.tool_args} /></td>
                  <td className="p-2"><JsonCell value={inv.tool_result} /></td>
                  <td className="p-2 text-zinc-400">{String(inv.approved)}</td>
                  <td className="p-2 text-zinc-500">
                    {inv.latency_ms != null ? inv.latency_ms + "ms" : "—"}
                  </td>
                  <td className="p-2 text-red-400">{inv.error ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="flex gap-2">
        <button
          onClick={onExecute}
          disabled={!canWrite || !["pending", "running", "approved"].includes(run.status)}
          className="btn disabled:opacity-50"
        >
          <Play size={14} />
          Execute Run
        </button>
        {isWaiting && canWrite && (
          <>
            <button
              onClick={() => onResume("allow", undefined, pendingApproval?.id)}
              className="btn border border-emerald-500/30 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20"
            >
              Allow Approval
            </button>
            <button
              onClick={() => onResume("deny", undefined, pendingApproval?.id)}
              className="btn border border-red-500/30 bg-red-500/10 text-red-300 hover:bg-red-500/20"
            >
              Deny Approval
            </button>
          </>
        )}
        <button
          onClick={() => onPause()}
          disabled={!canWrite || ["completed", "failed", "cancelled", "rejected", "budget_exhausted", "paused"].includes(run.status)}
          className="btn border border-sky-500/30 bg-sky-500/10 text-sky-300 hover:bg-sky-500/20 disabled:opacity-40"
        >
          Pause
        </button>
        <button
          onClick={onContinue}
          disabled={!canWrite || run.status !== "paused"}
          className="btn border border-emerald-500/30 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-40"
        >
          Continue
        </button>
        <button
          onClick={() => onCancel()}
          disabled={!canWrite || ["completed", "failed", "cancelled", "rejected", "budget_exhausted"].includes(run.status)}
          className="btn border border-zinc-700 hover:border-zinc-500 disabled:opacity-40"
        >
          Cancel
        </button>
        <input
          type="number"
          min={1}
          placeholder="cp #"
          aria-label="Branch from checkpoint"
          value={branchCheckpoint}
          onChange={(e) => setBranchCheckpoint(e.target.value)}
          className="w-20 rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1.5 text-xs"
        />
        <button
          onClick={() =>
            onReplay(
              undefined,
              branchCheckpoint.trim() ? Number(branchCheckpoint) : undefined,
            )
          }
          disabled={!canWrite}
          className="btn border border-zinc-700 hover:border-zinc-500 disabled:opacity-40"
        >
          Replay
        </button>
        <X size={16} className="cursor-pointer text-zinc-400 hover:text-white ml-auto" onClick={() => (window.location.search = "")} />
      </div>
    </div>
  );
}
