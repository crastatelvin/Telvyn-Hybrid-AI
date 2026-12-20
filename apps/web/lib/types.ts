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

// ---------------------------------------------------------------------------
// Agent runtime
// ---------------------------------------------------------------------------

export type AgentStep = {
  id: string;
  org_id: string;
  run_id: string;
  step_number: number;
  kind: string;
  name: string;
  status: string;
  input: Record<string, unknown> | null;
  output: Record<string, unknown> | null;
  error: string | null;
  tokens_used: number;
  cost_usd: number;
  latency_ms: number | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
};

export type AgentApproval = {
  id: string;
  org_id: string;
  run_id: string;
  step_id: string | null;
  action: string;
  reason: string | null;
  actor_id: string | null;
  tool_name: string | null;
  tool_args: Record<string, unknown> | null;
  created_at: string;
  decided_at: string | null;
  expires_at: string | null;
};

export type AgentToolInvocation = {
  id: string;
  org_id: string;
  run_id: string;
  step_id: string;
  tool_name: string;
  tool_args: Record<string, unknown> | null;
  tool_result: Record<string, unknown> | null;
  approved: boolean;
  approval_id: string | null;
  actor_id: string | null;
  latency_ms: number | null;
  error: string | null;
  created_at: string;
};

export type AgentRun = {
  id: string;
  org_id: string;
  workspace_id: string;
  conversation_id: string | null;
  user_id: string | null;
  agent_type: string;
  provider: string | null;
  model: string | null;
  schedule_id: string | null;
  replay_of_run_id: string | null;
  parent_run_id: string | null;
  status: string;
  goal: string;
  context: Record<string, unknown> | null;
  state: Record<string, unknown> | null;
  result: Record<string, unknown> | null;
  error: string | null;
  max_steps: number;
  max_tokens: number;
  max_cost_usd: number | null;
  requires_approval: boolean;
  planning_enabled: boolean;
  critic_enabled: boolean;
  approval_action: string | null;
  approval_actor_id: string | null;
  approval_reason: string | null;
  approval_at: string | null;
  step_count: number;
  tokens_used: number;
  cost_usd: number;
  attempt: number;
  max_attempts: number;
  lease_expires_at: string | null;
  heartbeat_at: string | null;
  next_attempt_at: string | null;
  queued_at: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
};

export type AgentRunDetail = AgentRun & {
  steps: AgentStep[];
};

export type AgentProfile = {
  id: string;
  org_id: string;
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
  created_by: string | null;
  created_at: string;
  updated_at: string;
};

export type AgentSchedule = {
  id: string;
  org_id: string;
  workspace_id: string;
  user_id: string | null;
  agent_type: string;
  goal: string;
  provider: string | null;
  model: string | null;
  context: Record<string, unknown> | null;
  max_steps: number;
  max_tokens: number;
  max_cost_usd: number | null;
  requires_approval: boolean;
  interval_seconds: number | null;
  next_run_at: string;
  last_run_at: string | null;
  enabled: boolean;
  created_at: string;
  updated_at: string;
};

export type AgentResumeRequest = {
  approval_id?: string;
  action: "allow" | "deny";
  reason?: string;
};

export type AgentCancelRequest = {
  reason?: string;
};

export type AgentPauseRequest = {
  reason?: string;
};

export type AgentReplayRequest = {
  reason?: string;
  from_checkpoint?: number | null;
};

export type AgentMemory = {
  id: string;
  org_id: string;
  workspace_id: string;
  user_id: string | null;
  conversation_id: string | null;
  run_id: string | null;
  graph_entity_id: string | null;
  scope: "user" | "workspace" | "conversation";
  kind: "fact" | "preference" | "summary" | "entity";
  key: string | null;
  content: string;
  source: string;
  created_at: string;
  updated_at: string;
  expires_at: string | null;
};
