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

export type ChatMessage = {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  citations: unknown[] | null;
  usage: Record<string, unknown> | null;
  created_at: string;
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
