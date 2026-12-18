import type {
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

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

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
};
