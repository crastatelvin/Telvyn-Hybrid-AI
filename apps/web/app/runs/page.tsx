"use client";

import { Activity, FileText, Link2, Loader2, Play, ShieldCheck, X } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type {
  AgentApproval,
  AgentRun,
  AgentRunDetail,
  AgentToolInvocation,
  MeResponse,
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
  };
  return map[status] ?? "border-zinc-500/30 text-zinc-400";
}

function formatTime(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString();
}

export default function RunsPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [me, setMe] = useState<MeResponse | null>(null);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspaceId, setWorkspaceId] = useState("");
  const [runs, setRuns] = useState<AgentRun[]>([]);
  const [detail, setDetail] = useState<AgentRunDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [goalInput, setGoalInput] = useState("");
  const [requiresApproval, setRequiresApproval] = useState(false);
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
      const rows = await api.agentRuns(workspaceId, { limit: 50 });
      setRuns(rows);
      if (viewDetail) {
        await loadDetail(activeRunId);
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
    load();
  }, [load]);

  const canWrite = (me?.orgs[0]?.role ?? "viewer") !== "viewer";

  async function createRun() {
    if (!goalInput.trim()) return;
    setCreating(true);
    try {
      await api.agentRunCreate(workspaceId, {
        agent_type: "general",
        goal: goalInput,
        requires_approval: requiresApproval,
      });
      setGoalInput("");
      setRequiresApproval(false);
      setNotice("Agent run created.");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create run.");
    } finally {
      setCreating(false);
    }
  }

  async function executeRun(runId: string) {
    try {
      await api.agentRunExecute(runId, workspaceId);
      setNotice("Run executed.");
      await load();
      if (viewDetail) await loadDetail(runId);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to execute run.");
    }
  }

  async function resumeRun(runId: string, action: "allow" | "deny", reason?: string, approvalId?: string) {
    try {
      await api.agentRunResume(runId, workspaceId, {
        ...(approvalId ? { approval_id: approvalId } : {}),
        action,
        reason,
      });
      setNotice(`Run ${action === "allow" ? "allowed" : "denied"}.`);
      await load();
      if (viewDetail) await loadDetail(runId);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : `Failed to ${action} run.`);
    }
  }

  async function cancelRun(runId: string, reason?: string) {
    if (!confirm("Cancel this agent run?")) return;
    try {
      await api.agentRunCancel(runId, workspaceId, { reason });
      setNotice("Run cancelled.");
      await load();
      if (viewDetail) await loadDetail(runId);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to cancel run.");
    }
  }

  async function replayRun(runId: string, reason?: string) {
    try {
      await api.agentRunReplay(runId, workspaceId, { reason });
      setNotice("Run replayed.");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to replay run.");
    }
  }

  if (loading) return <Loader2 className="w-8 h-8" />;

  if (error) {
    return (
      <div className="p-6 text-red-300">{error}</div>
    );
  }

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
          {canWrite && (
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
          )}
        </div>

        {notice && (
          <div className="mb-4 p-3 rounded-lg border border-emerald-500/30 bg-emerald-500/10 text-emerald-300 text-sm">
            {notice}
          </div>
        )}

        {viewDetail && detail ? (
          <div className="mb-4 flex items-center gap-2">
            <Link2 size={16} className="cursor-pointer text-zinc-400 hover:text-white" onClick={() => router.push("/runs")} />
            <h2 className="text-lg font-semibold">Run {detail.id.slice(0, 8)}</h2>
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
            onResume={(action, reason) => resumeRun(detail.id, action, reason)}
            onCancel={(reason) => cancelRun(detail.id, reason)}
            onReplay={(reason) => replayRun(detail.id, reason)}
            canWrite={canWrite}
          />
        ) : (
          <RunList
            runs={runs}
            onExecute={executeRun}
            onResume={(runId, action, reason) => resumeRun(runId, action, reason)}
            onCancel={cancelRun}
            onReplay={replayRun}
            canWrite={canWrite}
          />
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
    <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 overflow-hidden">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-zinc-800 bg-zinc-900">
            <th className="p-3 font-medium text-zinc-400">ID</th>
            <th className="p-3 font-medium text-zinc-400">Type</th>
            <th className="p-3 font-medium text-zinc-400">Goal</th>
            <th className="p-3 font-medium text-zinc-400">Status</th>
            <th className="p-3 font-medium text-zinc-400">Steps</th>
            <th className="p-3 font-medium text-zinc-400">Tokens</th>
            <th className="p-3 font-medium text-zinc-400">Created</th>
            <th className="p-3 font-medium text-zinc-400">Actions</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-zinc-800">
          {runs.map((run) => (
            <tr key={run.id}>
              <td className="p-3 font-mono text-xs text-zinc-400">{run.id.slice(0, 8)}</td>
              <td className="p-3 text-zinc-300">{run.agent_type}</td>
              <td className="p-3 truncate max-w-xs">{run.goal}</td>
              <td className="p-3">
                <span className={`px-2 py-0.5 rounded text-xs border ${statusBadge(run.status)}`}>
                  {run.status.replace("_", " ")}
                </span>
              </td>
              <td className="p-3 text-zinc-400">{run.step_count}</td>
              <td className="p-3 text-zinc-400">{run.tokens_used}</td>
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
                    disabled={!canWrite || ["completed", "failed", "cancelled", "rejected"].includes(run.status)}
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

function RunDetail({
  run,
  workspaceId,
  onExecute,
  onResume,
  onCancel,
  onReplay,
  canWrite,
}: {
  run: AgentRunDetail;
  workspaceId: string;
  onExecute: () => void;
  onResume: (action: "allow" | "deny", reason?: string, approvalId?: string) => void;
  onCancel: (reason?: string) => void;
  onReplay: (reason?: string) => void;
  canWrite: boolean;
}) {
  const [approvals, setApprovals] = useState<AgentApproval[]>([]);
  const [invocations, setInvocations] = useState<AgentToolInvocation[]>([]);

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
  }, [run.id, workspaceId]);

  const isWaiting = run.status === "waiting_approval";
  const pendingApproval = approvals.find((a) => a.action === "pending");

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="rounded-lg border border-zinc-800 bg-zinc-900 p-4">
          <p className="text-xs text-zinc-500 mb-1">Goal</p>
          <p className="text-sm">{run.goal}</p>
        </div>
        <div className="rounded-lg border border-zinc-800 bg-zinc-900 p-4">
          <p className="text-xs text-zinc-500 mb-1">Status</p>
          <span className={`inline-block px-2 py-0.5 rounded text-xs border ${statusBadge(run.status)}`}>
            {run.status.replace("_", " ")}
          </span>
        </div>
        <div className="rounded-lg border border-zinc-800 bg-zinc-900 p-4">
          <p className="text-xs text-zinc-500 mb-1">Steps</p>
          <p className="text-lg font-mono">{run.step_count}</p>
        </div>
        <div className="rounded-lg border border-zinc-800 bg-zinc-900 p-4">
          <p className="text-xs text-zinc-500 mb-1">Tokens</p>
          <p className="text-lg font-mono">{run.tokens_used}</p>
        </div>
        <div className="rounded-lg border border-zinc-800 bg-zinc-900 p-4">
          <p className="text-xs text-zinc-500 mb-1">Cost (USD)</p>
          <p className="text-lg font-mono">{run.cost_usd.toFixed(4)}</p>
        </div>
        <div className="rounded-lg border border-zinc-800 bg-zinc-900 p-4">
          <p className="text-xs text-zinc-500 mb-1">Created</p>
          <p className="text-sm">{formatTime(run.created_at)}</p>
        </div>
      </div>

      {run.error && (
        <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-4 text-red-300 text-sm">
          {run.error}
        </div>
      )}

      {isWaiting && pendingApproval && canWrite && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-4">
          <p className="text-xs text-amber-400 mb-2">Pending tool approval</p>
          <p className="text-sm mb-3">
            Tool: <strong>{pendingApproval.tool_name}</strong>
          </p>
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
        <div className="max-h-96 overflow-y-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-zinc-800">
                <th className="p-2 text-zinc-400">#</th>
                <th className="p-2 text-zinc-400">Kind</th>
                <th className="p-2 text-zinc-400">Name</th>
                <th className="p-2 text-zinc-400">Status</th>
                <th className="p-2 text-zinc-400">Latency</th>
              </tr>
            </thead>
            <tbody>
              {run.steps.map((step) => (
                <tr key={step.id} className="border-b border-zinc-800/50">
                  <td className="p-2 font-mono text-zinc-500">{step.step_number}</td>
                  <td className="p-2 text-zinc-300">{step.kind}</td>
                  <td className="p-2 truncate max-w-xs text-zinc-200">{step.name}</td>
                  <td className="p-2">
                    <span className={`px-1 py-0.5 rounded text-[10px] border ${statusBadge(step.status)}`}>
                      {step.status}
                    </span>
                  </td>
                  <td className="p-2 text-zinc-500">
                    {step.latency_ms != null ? step.latency_ms + "ms" : "—"}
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
        <div className="max-h-64 overflow-y-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-zinc-800">
                <th className="p-2 text-zinc-400">Tool</th>
                <th className="p-2 text-zinc-400">Action</th>
                <th className="p-2 text-zinc-400">Decided</th>
              </tr>
            </thead>
            <tbody>
              {approvals.map((a) => (
                <tr key={a.id} className="border-b border-zinc-800/50">
                  <td className="p-2 text-zinc-200">{a.tool_name}</td>
                  <td className="p-2 text-zinc-400">{a.action}</td>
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
        <div className="max-h-64 overflow-y-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-zinc-800">
                <th className="p-2 text-zinc-400">Tool</th>
                <th className="p-2 text-zinc-400">Approved</th>
                <th className="p-2 text-zinc-400">Latency</th>
                <th className="p-2 text-zinc-400">Error</th>
              </tr>
            </thead>
            <tbody>
              {invocations.map((inv) => (
                <tr key={inv.id} className="border-b border-zinc-800/50">
                  <td className="p-2 text-zinc-200">{inv.tool_name}</td>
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
          onClick={() => onCancel()}
          disabled={!canWrite || ["completed", "failed", "cancelled", "rejected"].includes(run.status)}
          className="btn border border-zinc-700 hover:border-zinc-500 disabled:opacity-40"
        >
          Cancel
        </button>
        <button
          onClick={() => onReplay()}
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
