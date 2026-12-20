import type {
  AgentApproval,
  AgentCancelRequest,
  AgentMemory,
  AgentPauseRequest,
  AgentProfile,
  AgentReplayRequest,
  AgentResumeRequest,
  AgentRun,
  AgentRunDetail,
  AgentSchedule,
  AgentStep,
  AgentToolInvocation,
  AuditPage,
  ChatMessage,
  Citation,
  ConversationDetail,
  ConversationSummary,
  Document,
  ExtractResponse,
  ExtractionRun,
  GraphEdge,
  GraphEntity,
  GraphNeighborhood,
  GraphPath,
  GraphStats,
  MeResponse,
  ProviderCatalogItem,
  ProviderCredential,
  ProviderOption,
  ProviderValidation,
  UsageSummary,
  Workspace,
} from "./types";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";

export class ApiError extends Error {
  status: number;
  code: string;
  requestId?: string;

  constructor(status: number, code: string, message: string, requestId?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

function readCookie(name: string): string | undefined {
  if (typeof document === "undefined") return undefined;
  const prefix = `${name}=`;
  return document.cookie
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith(prefix))
    ?.slice(prefix.length);
}

function errorFromPayload(status: number, payload: unknown): ApiError {
  const error =
    payload && typeof payload === "object" && "error" in payload
      ? (payload as { error?: { code?: string; message?: string; request_id?: string } }).error
      : undefined;
  return new ApiError(
    status,
    error?.code ?? "request_failed",
    error?.message ?? `Request failed with status ${status}.`,
    error?.request_id,
  );
}

type FetchOptions = Omit<RequestInit, "body"> & { body?: unknown };

export async function apiFetch<T>(path: string, options: FetchOptions = {}): Promise<T> {
  const method = options.method ?? (options.body ? "POST" : "GET");
  const headers = new Headers(options.headers);
  if (options.body !== undefined) headers.set("Content-Type", "application/json");
  if (method !== "GET" && method !== "HEAD") {
    const csrf = readCookie("telvyn_csrf");
    if (csrf) headers.set("X-CSRF-Token", csrf);
  }

  const response = await fetch(`${API_BASE}/api/v1${path}`, {
    ...options,
    method,
    headers,
    credentials: "include",
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });

  if (response.status === 204) return undefined as T;

  const contentType = response.headers.get("content-type") ?? "";
  const payload = contentType.includes("application/json")
    ? await response.json().catch(() => null)
    : await response.text();

  if (!response.ok) {
    throw errorFromPayload(response.status, payload);
  }
  return payload as T;
}

/** Read a text/event-stream body, invoking ``dispatch`` per SSE block. */
async function readSseBlocks(
  body: ReadableStream<Uint8Array>,
  dispatch: (block: string) => void,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        dispatch(buffer.slice(0, boundary));
        buffer = buffer.slice(boundary + 2);
        boundary = buffer.indexOf("\n\n");
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) dispatch(buffer);
  } finally {
    reader.releaseLock();
  }
}

export type StreamEvent =
  | { type: "meta"; provider: string; model: string; conversation_id: string; title: string; citations: Citation[]; request_id: string }
  | { type: "delta"; text: string }
  | { type: "done"; message: ChatMessage; usage: { input_tokens: number | null; output_tokens: number | null; estimated: boolean; latency_ms: number }; request_id: string }
  | { type: "error"; code: string; message: string; retryable: boolean; request_id: string };

export async function streamChat(
  conversationId: string,
  body: { content: string; provider?: string | null; model?: string | null; use_knowledge?: boolean },
  onEvent: (event: StreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const csrf = readCookie("telvyn_csrf");
  const response = await fetch(`${API_BASE}/api/v1/conversations/${conversationId}/messages`, {
    method: "POST",
    credentials: "include",
    signal,
    headers: {
      "Content-Type": "application/json",
      ...(csrf ? { "X-CSRF-Token": csrf } : {}),
      Accept: "text/event-stream",
    },
    body: JSON.stringify({
      ...body,
      provider: body.provider || null,
      model: body.model || null,
      use_knowledge: body.use_knowledge ?? true,
    }),
  });

  if (!response.ok) {
    const contentType = response.headers.get("content-type") ?? "";
    const payload = contentType.includes("application/json") ? await response.json().catch(() => null) : null;
    throw errorFromPayload(response.status, payload);
  }
  if (!response.body) throw new ApiError(502, "no_stream", "The streaming response was empty.");

  const reader = response.body;

  const dispatch = (block: string) => {
    let eventName = "message";
    const dataLines: string[] = [];
    for (const rawLine of block.split("\n")) {
      const line = rawLine.replace(/\r$/, "");
      if (line.startsWith("event:")) eventName = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
    }
    if (!dataLines.length) return;
    let data: unknown;
    try {
      data = JSON.parse(dataLines.join("\n"));
    } catch {
      return;
    }
    if (eventName === "meta") onEvent({ type: "meta", ...(data as Omit<Extract<StreamEvent, { type: "meta" }>, "type">) });
    else if (eventName === "delta")
      onEvent({ type: "delta", ...(data as Omit<Extract<StreamEvent, { type: "delta" }>, "type">) });
    else if (eventName === "done")
      onEvent({ type: "done", ...(data as Omit<Extract<StreamEvent, { type: "done" }>, "type">) });
    else if (eventName === "error")
      onEvent({ type: "error", ...(data as Omit<Extract<StreamEvent, { type: "error" }>, "type">) });
  };

  await readSseBlocks(reader, dispatch);
}

export type AgentRunProgress = Pick<
  AgentRun,
  | "id"
  | "status"
  | "step_count"
  | "tokens_used"
  | "cost_usd"
  | "result"
  | "error"
  | "approval_action"
  | "approval_reason"
  | "attempt"
  | "max_attempts"
  | "next_attempt_at"
  | "lease_expires_at"
  | "heartbeat_at"
  | "started_at"
  | "completed_at"
>;

export type AgentRunStreamEvent =
  | { type: "status"; run: AgentRunProgress }
  | { type: "step"; step: AgentStep }
  | { type: "done"; run: AgentRunProgress }
  | { type: "timeout"; run_id: string; status: string }
  | { type: "error"; code: string; message: string };

/** Follow a run's progress over SSE. Resolves when the server ends the stream. */
export async function streamAgentRun(
  runId: string,
  workspaceId: string,
  onEvent: (event: AgentRunStreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(
    `${API_BASE}/api/v1/agents/runs/${runId}/events?workspace_id=${encodeURIComponent(workspaceId)}`,
    {
      method: "GET",
      credentials: "include",
      signal,
      headers: { Accept: "text/event-stream" },
    },
  );
  if (!response.ok) {
    const contentType = response.headers.get("content-type") ?? "";
    const payload = contentType.includes("application/json") ? await response.json().catch(() => null) : null;
    throw errorFromPayload(response.status, payload);
  }
  if (!response.body) throw new ApiError(502, "no_stream", "The streaming response was empty.");

  await readSseBlocks(response.body, (block) => {
    let eventName = "message";
    const dataLines: string[] = [];
    for (const rawLine of block.split("\n")) {
      const line = rawLine.replace(/\r$/, "");
      if (line.startsWith("event:")) eventName = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
    }
    if (!dataLines.length) return;
    let data: unknown;
    try {
      data = JSON.parse(dataLines.join("\n"));
    } catch {
      return;
    }
    if (eventName === "status") onEvent({ type: "status", run: data as AgentRunProgress });
    else if (eventName === "step") onEvent({ type: "step", step: data as AgentStep });
    else if (eventName === "done") onEvent({ type: "done", run: data as AgentRunProgress });
    else if (eventName === "timeout") onEvent({ type: "timeout", ...(data as { run_id: string; status: string }) });
    else if (eventName === "error") onEvent({ type: "error", ...(data as { code: string; message: string }) });
  });
}

export const api = {
  me: () => apiFetch<MeResponse>("/auth/me"),
  login: (email: string, password: string) =>
    apiFetch<MeResponse>("/auth/login", { body: { email, password } }),
  register: (payload: { email: string; password: string; name: string; org_name?: string }) =>
    apiFetch<MeResponse>("/auth/register", { body: payload }),
  logout: () => apiFetch<void>("/auth/logout", { method: "POST" }),
  workspaces: () => apiFetch<Workspace[]>("/workspaces"),
  createWorkspace: (name: string) => apiFetch<Workspace>("/workspaces", { body: { name } }),
  conversations: (workspaceId: string) =>
    apiFetch<ConversationSummary[]>(`/workspaces/${workspaceId}/conversations`),
  createConversation: (workspaceId: string, title?: string) =>
    apiFetch<ConversationSummary>(`/workspaces/${workspaceId}/conversations`, {
      body: { title: title ?? null },
    }),
  conversation: (conversationId: string) =>
    apiFetch<ConversationDetail>(`/conversations/${conversationId}`),
  renameConversation: (conversationId: string, title: string) =>
    apiFetch<ConversationSummary>(`/conversations/${conversationId}`, { method: "PATCH", body: { title } }),
  deleteConversation: (conversationId: string) =>
    apiFetch<void>(`/conversations/${conversationId}`, { method: "DELETE" }),
  providerOptions: (workspaceId?: string) =>
    apiFetch<ProviderOption[]>(
      `/providers/options${workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ""}`,
    ),
  providerCatalog: () => apiFetch<ProviderCatalogItem[]>("/providers/catalog"),
  credentials: () => apiFetch<ProviderCredential[]>("/providers"),
  createCredential: (payload: {
    provider: string;
    api_key?: string;
    base_url?: string;
    label?: string;
    workspace_id?: string | null;
  }) => apiFetch<ProviderCredential>("/providers", { body: payload }),
  validateCredential: (id: string) =>
    apiFetch<ProviderValidation>(`/providers/${id}/validate`, { method: "POST" }),
  deleteCredential: (id: string) => apiFetch<void>(`/providers/${id}`, { method: "DELETE" }),
  usage: (days = 30) => apiFetch<UsageSummary>(`/usage/summary?days=${days}`),
  audit: (limit = 50, offset = 0) => apiFetch<AuditPage>(`/audit?limit=${limit}&offset=${offset}`),
  documents: (workspaceId: string) => apiFetch<Document[]>(`/workspaces/${workspaceId}/documents`),
  uploadDocument: async (workspaceId: string, file: File, title?: string): Promise<Document> => {
    const form = new FormData();
    form.append("file", file);
    if (title?.trim()) form.append("title", title.trim());
    const csrf = readCookie("telvyn_csrf");
    const response = await fetch(`${API_BASE}/api/v1/workspaces/${workspaceId}/documents`, {
      method: "POST",
      credentials: "include",
      headers: csrf ? { "X-CSRF-Token": csrf } : undefined,
      body: form,
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) throw errorFromPayload(response.status, payload);
    return payload as Document;
  },
  ingestUrl: (workspaceId: string, url: string, title?: string) =>
    apiFetch<Document>(`/workspaces/${workspaceId}/documents/url`, { body: { url, title: title ?? null } }),
  reindexDocument: (documentId: string) => apiFetch<Document>(`/documents/${documentId}/reindex`, { method: "POST" }),
  deleteDocument: (documentId: string) => apiFetch<void>(`/documents/${documentId}`, { method: "DELETE" }),
  searchDocuments: (workspaceId: string, query: string, limit = 6) =>
    apiFetch<{ query: string; results: Citation[] }>(`/workspaces/${workspaceId}/search`, {
      body: { query, limit },
    }),
  // Graph RAG
  extractGraph: (documentId: string, opts: { text?: string; document_name?: string; use_structured_only?: boolean } = {}) =>
    apiFetch<ExtractResponse>(`/graph/extract`, { body: { document_id: documentId, ...opts } }),
  searchGraphEntities: (q: string, entityType?: string, limit = 25) =>
    apiFetch<{ query: string; entities: GraphEntity[]; total: number }>(
      `/graph/entities?q=${encodeURIComponent(q)}${entityType ? `&entity_type=${encodeURIComponent(entityType)}` : ""}&limit=${limit}`,
    ),
  getGraphEntity: (entityId: string) => apiFetch<{ entity: GraphEntity; edges_out: GraphEdge[]; edges_in: GraphEdge[] }>(`/graph/entities/${entityId}`),
  getGraphNeighborhood: (seedIds: string[], maxDepth = 2, maxNodes = 200) =>
    apiFetch<GraphNeighborhood>(
      `/graph/neighborhood?seed_ids=${encodeURIComponent(seedIds.join(","))}&max_depth=${maxDepth}&max_nodes=${maxNodes}`,
    ),
  findGraphPath: (sourceId: string, targetId: string, maxDepth = 4) =>
    apiFetch<{ found: boolean; path: GraphPath | null; source_entity_id: string; target_entity_id: string }>(
      `/graph/path?source_entity_id=${encodeURIComponent(sourceId)}&target_entity_id=${encodeURIComponent(targetId)}&max_depth=${maxDepth}`,
    ),
  getGraphStats: () => apiFetch<{ stats: GraphStats; backend: string }>("/graph/stats"),
  listGraphExtractionRuns: (documentId?: string, limit = 50) =>
    apiFetch<ExtractionRun[]>(
      `/graph/extract/runs${documentId ? `?document_id=${encodeURIComponent(documentId)}` : ""}&limit=${limit}`,
    ),
  decideGraphEdge: (edgeId: string, decision: "approved" | "rejected", reason?: string) =>
    apiFetch<Record<string, unknown>>(`/graph/edges/${edgeId}`, {
      method: "PATCH",
      body: { decision, reason: reason ?? null },
    }),
  decideGraphEntity: (entityId: string, decision: "approved" | "rejected", reason?: string) =>
    apiFetch<Record<string, unknown>>(`/graph/entities/${entityId}`, {
      method: "PATCH",
      body: { decision, reason: reason ?? null },
    }),
  // Agent runtime
  agentRuns: (workspaceId: string, params?: { status?: string; agent_type?: string; limit?: number; offset?: number }) => {
    const search = new URLSearchParams();
    search.set("workspace_id", workspaceId);
    if (params?.status) search.set("status", params.status);
    if (params?.agent_type) search.set("agent_type", params.agent_type);
    if (params?.limit !== undefined) search.set("limit", String(params.limit));
    if (params?.offset !== undefined) search.set("offset", String(params.offset));
    return apiFetch<AgentRun[]>(`/agents/runs?${search.toString()}`);
  },
  agentRunCreate: (workspaceId: string, body: {
    agent_type: string;
    goal: string;
    conversation_id?: string | null;
    context?: Record<string, unknown> | null;
    provider?: string | null;
    model?: string | null;
    schedule_id?: string | null;
    replay_of_run_id?: string | null;
    max_steps?: number;
    max_tokens?: number;
    max_cost_usd?: number | null;
    requires_approval?: boolean;
    planning_enabled?: boolean;
    critic_enabled?: boolean;
    profile_id?: string | null;
  }) =>
    apiFetch<AgentRun>(`/agents/runs?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "POST",
      body,
    }),
  agentRun: (runId: string, workspaceId: string) =>
    apiFetch<AgentRunDetail>(`/agents/runs/${runId}?workspace_id=${encodeURIComponent(workspaceId)}`),
  streamAgentRun,
  agentRunExecute: (runId: string, workspaceId: string) =>
    apiFetch<AgentRun>(`/agents/runs/${runId}/execute?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "POST",
    }),
  agentRunResume: (runId: string, workspaceId: string, body: AgentResumeRequest) =>
    apiFetch<AgentRun>(`/agents/runs/${runId}/resume?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "POST",
      body,
    }),
  agentRunCancel: (runId: string, workspaceId: string, body?: AgentCancelRequest) =>
    apiFetch<AgentRun>(`/agents/runs/${runId}/cancel?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "POST",
      ...(body ? { body } : {}),
    }),
  agentRunPause: (runId: string, workspaceId: string, body?: AgentPauseRequest) =>
    apiFetch<AgentRun>(`/agents/runs/${runId}/pause?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "POST",
      ...(body ? { body } : {}),
    }),
  agentRunContinue: (runId: string, workspaceId: string) =>
    apiFetch<AgentRun>(`/agents/runs/${runId}/continue?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "POST",
    }),
  agentRunReplay: (runId: string, workspaceId: string, body?: AgentReplayRequest) =>
    apiFetch<AgentRun>(`/agents/runs/${runId}/replay?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "POST",
      ...(body ? { body } : {}),
    }),
  agentApprovals: (runId: string, workspaceId: string) =>
    apiFetch<AgentApproval[]>(`/agents/runs/${runId}/approvals?workspace_id=${encodeURIComponent(workspaceId)}`),
  agentApprovalDecide: (approvalId: string, workspaceId: string, body: { action: "allow" | "deny"; reason?: string }) =>
    apiFetch<AgentApproval>(`/agents/approvals/${approvalId}/decide?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "POST",
      body,
    }),
  agentInvocations: (runId: string, workspaceId: string, limit = 100, offset = 0) =>
    apiFetch<AgentToolInvocation[]>(
      `/agents/runs/${runId}/invocations?workspace_id=${encodeURIComponent(workspaceId)}&limit=${limit}&offset=${offset}`,
    ),
  agentSchedules: (workspaceId: string, enabledOnly = false) => {
    const search = new URLSearchParams();
    search.set("workspace_id", workspaceId);
    if (enabledOnly) search.set("enabled_only", "true");
    return apiFetch<AgentSchedule[]>(`/agents/schedules?${search.toString()}`);
  },
  agentScheduleCreate: (workspaceId: string, body: {
    agent_type: string;
    goal: string;
    context?: Record<string, unknown> | null;
    provider?: string | null;
    model?: string | null;
    max_steps?: number;
    max_tokens?: number;
    max_cost_usd?: number | null;
    requires_approval?: boolean;
    interval_seconds?: number | null;
    next_run_at: string;
    enabled?: boolean;
  }) =>
    apiFetch<AgentSchedule>(`/agents/schedules?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "POST",
      body,
    }),
  agentSchedule: (scheduleId: string, workspaceId: string) =>
    apiFetch<AgentSchedule>(`/agents/schedules/${scheduleId}?workspace_id=${encodeURIComponent(workspaceId)}`),
  agentScheduleUpdate: (scheduleId: string, workspaceId: string, body: Partial<{
    goal: string;
    agent_type: string;
    provider: string | null;
    model: string | null;
    max_steps: number;
    max_tokens: number;
    max_cost_usd: number | null;
    requires_approval: boolean;
    interval_seconds: number | null;
    next_run_at: string;
    enabled: boolean;
  }>) =>
    apiFetch<AgentSchedule>(`/agents/schedules/${scheduleId}?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "PATCH",
      body,
    }),
  agentScheduleDelete: (scheduleId: string, workspaceId: string) =>
    apiFetch<void>(`/agents/schedules/${scheduleId}?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "DELETE",
    }),
  agentScheduleEnable: (scheduleId: string, workspaceId: string) =>
    apiFetch<AgentSchedule>(`/agents/schedules/${scheduleId}/enable?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "POST",
    }),
  agentScheduleDisable: (scheduleId: string, workspaceId: string) =>
    apiFetch<AgentSchedule>(`/agents/schedules/${scheduleId}/disable?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "POST",
    }),
  agentMemories: (workspaceId: string, params?: { scope?: string; kind?: string; conversation_id?: string }) => {
    const search = new URLSearchParams();
    search.set("workspace_id", workspaceId);
    if (params?.scope) search.set("scope", params.scope);
    if (params?.kind) search.set("kind", params.kind);
    if (params?.conversation_id) search.set("conversation_id", params.conversation_id);
    return apiFetch<AgentMemory[]>(`/agents/memories?${search.toString()}`);
  },
  agentMemoryCreate: (workspaceId: string, body: {
    content: string;
    scope: "user" | "workspace" | "conversation";
    kind: "fact" | "preference" | "summary" | "entity";
    key?: string | null;
    conversation_id?: string | null;
    graph_entity_id?: string | null;
    ttl_days?: number | null;
  }) =>
    apiFetch<AgentMemory>(`/agents/memories?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "POST",
      body,
    }),
  agentMemoryDelete: (memoryId: string, workspaceId: string) =>
    apiFetch<void>(`/agents/memories/${memoryId}?workspace_id=${encodeURIComponent(workspaceId)}`, {
      method: "DELETE",
    }),
  agentTools: (workspaceId: string) =>
    apiFetch<{ name: string; label: string; description: string; risk: string; requires_approval: boolean; config_schema: Record<string, unknown> | null }[]>(
      `/agents/tools/available?workspace_id=${encodeURIComponent(workspaceId)}`,
    ),
  agentProfiles: () => apiFetch<AgentProfile[]>("/agents/profiles"),
  agentProfileCreate: (body: {
    name: string;
    description?: string | null;
    agent_type?: string;
    instructions?: string | null;
    provider?: string | null;
    model?: string | null;
    allowed_tools?: string[] | null;
    max_steps?: number;
    max_tokens?: number;
    max_cost_usd?: number | null;
    planning_enabled?: boolean;
    critic_enabled?: boolean;
    enabled?: boolean;
  }) => apiFetch<AgentProfile>("/agents/profiles", { body }),
  agentProfileUpdate: (profileId: string, body: Partial<{
    name: string;
    description: string | null;
    agent_type: string;
    instructions: string | null;
    provider: string | null;
    model: string | null;
    allowed_tools: string[] | null;
    max_steps: number;
    max_tokens: number;
    max_cost_usd: number | null;
    planning_enabled: boolean;
    critic_enabled: boolean;
    enabled: boolean;
  }>) =>
    apiFetch<AgentProfile>(`/agents/profiles/${profileId}`, { method: "PATCH", body }),
  agentProfileDelete: (profileId: string) =>
    apiFetch<void>(`/agents/profiles/${profileId}`, { method: "DELETE" }),
};
