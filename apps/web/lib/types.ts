export type Role = "owner" | "admin" | "member" | "viewer";

export type User = {
  id: string;
  email: string;
  name: string;
  is_superadmin: boolean;
};

export type Org = {
  id: string;
  name: string;
  slug: string;
  role: Role;
};

export type MeResponse = {
  user: User;
  orgs: Org[];
  active_org_id: string;
};

export type Workspace = {
  id: string;
  org_id: string;
  name: string;
  slug: string;
  created_at: string;
};

export type ConversationSummary = {
  id: string;
  workspace_id: string;
  title: string;
  created_at: string;
  updated_at: string;
};

export type Citation = {
  chunk_id: string;
  document_id: string;
  document_title: string;
  heading_path: string[];
  page: number | null;
  section: string | null;
  snippet: string;
  score: number;
  source_uri: string | null;
  vector_rank: number | null;
  fts_rank: number | null;
};

export type ChatMessage = {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  citations: Citation[] | null;
  usage: Record<string, unknown> | null;
  created_at: string;
};

export type DocumentVersion = {
  id: string;
  document_id: string;
  version: number;
  sha256: string;
  content_type: string | null;
  size_bytes: number;
  parser: string | null;
  embedding_model: string | null;
  chunk_count: number;
  status: string;
  error: string | null;
  created_at: string;
  indexed_at: string | null;
};

export type Document = {
  id: string;
  org_id: string;
  workspace_id: string;
  title: string;
  source_type: string;
  uri: string | null;
  sha256: string;
  status: string;
  current_version: number;
  chunk_count: number;
  version_count: number;
  error: string | null;
  scan_findings: Record<string, number>;
  deduplicated: boolean;
  created_at: string;
  updated_at: string;
};

export type DocumentDetail = Document & {
  versions: DocumentVersion[];
};

export type ConversationDetail = ConversationSummary & {
  messages: ChatMessage[];
};

export type ProviderOption = {
  provider: string;
  label: string;
  credential_id: string | null;
  models: string[];
  default_model: string;
  source: "workspace" | "org" | "local";
};

export type ProviderCatalogItem = {
  name: string;
  label: string;
  kind: string;
  requires_key: boolean;
  default_base_url: string;
  docs_url: string;
  models: string[];
  default_model: string;
  configured: boolean;
};

export type ProviderCredential = {
  id: string;
  provider: string;
  label: string;
  key_hint: string;
  base_url: string | null;
  status: string;
  workspace_id: string | null;
  last_validated_at: string | null;
  created_at: string;
};

export type ProviderValidation = {
  ok: boolean;
  message: string;
  models: string[];
};

export type UsageDay = {
  day: string;
  requests: number;
  input_tokens: number;
  output_tokens: number;
};

export type UsageSummary = {
  requests: number;
  input_tokens: number;
  output_tokens: number;
  estimated_requests: number;
  by_day: UsageDay[];
  by_provider: Record<string, number>;
};

export type AuditEntry = {
  id: string;
  actor_id: string | null;
  action: string;
  target_type: string | null;
  target_id: string | null;
  meta: Record<string, unknown> | null;
  ip: string | null;
  created_at: string;
};

export type AuditPage = {
  items: AuditEntry[];
  total: number;
  limit: number;
  offset: number;
};

// ---------------------------------------------------------------------------
// Graph RAG
// ---------------------------------------------------------------------------

export type GraphEntity = {
  id: string;
  name: string;
  entity_type: string;
  canonical_key: string;
  confidence: string;
  review_status: string;
};

export type GraphEdge = {
  id: string;
  source_entity_id: string;
  target_entity_id: string;
  edge_type: string;
  confidence: string;
  confidence_score: number;
  review_status: string;
  source_document_id: string | null;
  source_chunk_id: string | null;
  extractor: string;
  attributes: Record<string, unknown>;
};

export type GraphNeighborhood = {
  seeds: Array<{ id: string; name?: string }>;
  nodes: GraphEntity[];
  edges: GraphEdge[];
  paths: Array<{ from: string; to: string; edge: string }>;
  truncated: boolean;
  context_text: string;
};

export type GraphPath = {
  source_entity_id: string;
  target_entity_id: string;
  length: number;
  hops: Array<Record<string, unknown>>;
};

export type GraphStats = {
  entity_count: number;
  edge_count: number;
  entities_pending_review: number;
  edges_pending_review: number;
  stale_document_count: number;
  extraction_failures: number;
};

export type ExtractResponse = {
  run_id: string;
  document_id: string;
  entities_created: number;
  edges_created: number;
  edges_needing_review: number;
  warnings: string[];
  error: string | null;
};

export type ExtractionRun = {
  id: string;
  document_id: string;
  document_version_id: string | null;
  status: string;
  backend: string;
  entities_created: number;
  edges_created: number;
  edges_needing_review: number;
  error: string | null;
  created_at: string;
  completed_at: string | null;
};
