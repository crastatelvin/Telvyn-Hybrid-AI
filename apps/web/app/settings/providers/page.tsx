"use client";

import { motion } from "framer-motion";
import {
  Cpu,
  Fingerprint,
  Globe,
  KeyRound,
  Loader2,
  Lock,
  RefreshCw,
  ScrollText,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { FadeUp } from "@/components/premium";
import type {
  MeResponse,
  ProviderCatalogItem,
  ProviderCredential,
  Workspace,
} from "@/lib/types";
import { AppNav } from "@/components/AppNav";

export default function ProvidersPage() {
  const router = useRouter();
  const [me, setMe] = useState<MeResponse | null>(null);
  const [catalog, setCatalog] = useState<ProviderCatalogItem[]>([]);
  const [credentials, setCredentials] = useState<ProviderCredential[]>([]);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [provider, setProvider] = useState("openai");
  const [apiKey, setApiKey] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [label, setLabel] = useState("Default");
  const [workspaceScope, setWorkspaceScope] = useState("");
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const profile = await api.me();
        if (cancelled) return;
        setMe(profile);
        const [catalogRows, credentialRows, workspaceRows] = await Promise.all([
          api.providerCatalog(),
          api.credentials(),
          api.workspaces(),
        ]);
        if (cancelled) return;
        setCatalog(catalogRows);
        setCredentials(credentialRows);
        setWorkspaces(workspaceRows);
        const defaultProvider = catalogRows.find((item) => item.name !== "ollama") ?? catalogRows[0];
        if (defaultProvider) {
          setProvider(defaultProvider.name);
          setBaseUrl(defaultProvider.default_base_url);
        }
      } catch (caught) {
        if (caught instanceof ApiError && caught.status === 401) {
          router.replace("/login");
          return;
        }
        if (!cancelled) setError(caught instanceof Error ? caught.message : "Could not load provider settings.");
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [router]);

  const selected = useMemo(() => catalog.find((item) => item.name === provider), [catalog, provider]);
  const role = me?.orgs[0]?.role ?? "viewer";
  const canWrite = role !== "viewer";

  function changeProvider(name: string) {
    setProvider(name);
    const item = catalog.find((entry) => entry.name === name);
    setBaseUrl(item?.default_base_url ?? "");
    setApiKey("");
    setNotice(null);
    setError(null);
  }

  async function refreshCredentials() {
    setCredentials(await api.credentials());
  }

  async function saveCredential(event: React.FormEvent) {
    event.preventDefault();
    if (!canWrite || saving) return;
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      await api.createCredential({
        provider,
        api_key: selected?.requires_key ? apiKey : undefined,
        base_url: provider === "ollama" ? undefined : baseUrl.trim() || undefined,
        label: label.trim() || "Default",
        workspace_id: workspaceScope || null,
      });
      setApiKey("");
      setNotice("Credential validated, encrypted, and saved. The key will not be displayed again.");
      await refreshCredentials();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not save the credential.");
    } finally {
      setSaving(false);
    }
  }

  async function validate(credential: ProviderCredential) {
    setBusyId(credential.id);
    setError(null);
    setNotice(null);
    try {
      const result = await api.validateCredential(credential.id);
      setNotice(`${credential.provider} is valid. ${result.models.length} model(s) visible to this key.`);
      await refreshCredentials();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Validation failed.");
      await refreshCredentials();
    } finally {
      setBusyId(null);
    }
  }

  async function remove(credential: ProviderCredential) {
    if (!window.confirm(`Delete the ${credential.provider} credential "${credential.label}"? Chat requests using it will fail until another key is added.`)) {
      return;
    }
    setBusyId(credential.id);
    setError(null);
    try {
      await api.deleteCredential(credential.id);
      await refreshCredentials();
      setNotice("Credential deleted.");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not delete the credential.");
    } finally {
      setBusyId(null);
    }
  }

  if (!me) {
    return (
      <main className="flex min-h-dvh items-center justify-center text-sm text-slate-400">
        {loading ? "Loading provider settings…" : "Sign in to continue."}
      </main>
    );
  }

  return (
    <div className="min-h-dvh">
      <AppNav me={me} />
      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
        <FadeUp className="mb-8">
          <h1 className="text-2xl font-semibold tracking-tight text-white">
            Providers <span className="text-gradient font-serif font-normal italic">and keys</span>
          </h1>
          <p className="mt-2 max-w-3xl text-sm leading-6 text-zinc-400">
            Bring your own provider keys. Each key is validated against the provider before it is
            saved, encrypted with AES-256-GCM, and returned only as a masked hint. The platform never
            sends your key to another tenant, a log, or the model context.
          </p>
        </FadeUp>

        {error && (
          <motion.div
            key={error}
            role="alert"
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            className="mb-5 rounded-xl border border-red-400/30 bg-red-500/10 px-4 py-3 text-sm text-red-200"
          >
            {error}
          </motion.div>
        )}
        {notice && (
          <motion.div
            key={notice}
            role="status"
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            className="mb-5 rounded-xl border border-brand-400/30 bg-brand-400/10 px-4 py-3 text-sm text-brand-300"
          >
            {notice}
          </motion.div>
        )}

        <div className="grid gap-6 lg:grid-cols-[420px_1fr]">
          <section className="surface h-fit p-5">
            <h2 className="text-base font-semibold text-white">Add a credential</h2>
            <p className="mt-1 text-xs text-slate-500">
              Free/local option: run Ollama and choose the local provider. No paid service is required.
            </p>

            {!canWrite ? (
              <p className="mt-5 rounded-lg border border-ink-700 bg-ink-900 p-3 text-sm text-slate-400">
                Your role is viewer. Ask an owner or admin to add provider keys.
              </p>
            ) : (
              <form onSubmit={saveCredential} className="mt-5 space-y-4">
                <div>
                  <label className="label" htmlFor="provider">
                    Provider
                  </label>
                  <select id="provider" className="input" value={provider} onChange={(event) => changeProvider(event.target.value)}>
                    {catalog.map((item) => (
                      <option key={item.name} value={item.name}>
                        {item.label}
                        {item.configured ? " · configured" : ""}
                      </option>
                    ))}
                  </select>
                  {selected?.docs_url && (
                    <a className="link mt-1.5 inline-block text-xs" href={selected.docs_url} target="_blank" rel="noopener noreferrer">
                      Get a key from {selected.label}
                    </a>
                  )}
                </div>

                {selected?.requires_key !== false && provider !== "ollama" && (
                  <div>
                    <label className="label flex items-center gap-1.5" htmlFor="api-key">
                      <KeyRound size={14} className="text-brand-300" /> API key
                    </label>
                    <input
                      id="api-key"
                      type="password"
                      className="input"
                      value={apiKey}
                      onChange={(event) => setApiKey(event.target.value)}
                      autoComplete="off"
                      spellCheck={false}
                      required
                      placeholder="Paste the provider key"
                    />
                  </div>
                )}

                {provider !== "ollama" && (
                  <div>
                    <label className="label flex items-center gap-1.5" htmlFor="base-url">
                      <Globe size={14} className="text-brand-300" /> Base URL{" "}
                      <span className="font-normal text-zinc-500">(optional override)</span>
                    </label>
                    <input
                      id="base-url"
                      className="input"
                      value={baseUrl}
                      onChange={(event) => setBaseUrl(event.target.value)}
                      placeholder="https://api.example.com/v1"
                      required={provider === "custom"}
                    />
                    <p className="mt-1 text-xs leading-5 text-zinc-500">
                      {provider === "bedrock"
                        ? "AWS region, e.g. us-east-1. Key format: ACCESS_KEY_ID:SECRET_ACCESS_KEY."
                        : provider === "azure"
                          ? "Resource endpoint, e.g. https://your-resource.openai.azure.com — the model name in chat is your deployment name."
                          : provider === "voyage" || provider === "jina"
                            ? "Embeddings/reranking provider — the default endpoint is fine unless you use a proxy."
                            : "HTTPS is required in production. Private addresses are rejected."}
                    </p>
                  </div>
                )}

                <div>
                  <label className="label" htmlFor="credential-label">
                    Label
                  </label>
                  <input
                    id="credential-label"
                    className="input"
                    value={label}
                    onChange={(event) => setLabel(event.target.value)}
                    maxLength={120}
                  />
                </div>

                <div>
                  <label className="label" htmlFor="scope">
                    Scope
                  </label>
                  <select id="scope" className="input" value={workspaceScope} onChange={(event) => setWorkspaceScope(event.target.value)}>
                    <option value="">Organization (all workspaces)</option>
                    {workspaces.map((workspace) => (
                      <option key={workspace.id} value={workspace.id}>
                        {workspace.name}
                      </option>
                    ))}
                  </select>
                </div>

                <motion.button
                  type="submit"
                  whileTap={{ scale: 0.98 }}
                  className="btn btn-primary w-full py-2.5"
                  disabled={saving || (selected?.requires_key !== false && provider !== "ollama" && !apiKey.trim())}
                >
                  {saving ? (
                    <>
                      <Loader2 size={16} className="animate-spin" /> Validating and saving…
                    </>
                  ) : (
                    <>
                      <ShieldCheck size={16} /> Validate and save
                    </>
                  )}
                </motion.button>
                <p className="text-xs leading-5 text-slate-500">
                  Validation performs a real provider call. If the key or endpoint is wrong, nothing is stored.
                </p>
              </form>
            )}
          </section>

          <section>
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-base font-semibold text-white">Stored credentials</h2>
              <span className="text-xs text-slate-500">{credentials.length} total</span>
            </div>
            {credentials.length === 0 ? (
              <div className="surface p-6 text-sm text-slate-400">
                No credentials yet. Add one, or use the local Ollama provider configured by the operator.
              </div>
            ) : (
              <ul className="space-y-3">
                {credentials.map((credential, index) => {
                  const catalogItem = catalog.find((item) => item.name === credential.provider);
                  const workspace = workspaces.find((item) => item.id === credential.workspace_id);
                  return (
                    <motion.li
                      key={credential.id}
                      initial={{ opacity: 0, y: 12 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ duration: 0.45, delay: index * 0.05, ease: [0.22, 1, 0.36, 1] }}
                      className="surface p-4 transition-colors duration-300 hover:border-brand-400/30"
                    >
                      <div className="flex flex-wrap items-start gap-3">
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <p className="font-medium text-slate-200">{catalogItem?.label ?? credential.provider}</p>
                            <span className="chip">{credential.label}</span>
                            <span className={`chip ${credential.status === "active" ? "text-brand-300" : "text-red-300"}`}>
                              <span
                                className={`h-1.5 w-1.5 rounded-full ${credential.status === "active" ? "bg-brand-400 shadow-glow" : "bg-red-400"}`}
                              />
                              {credential.status}
                            </span>
                            {catalogItem?.kind === "embeddings" && (
                              <span className="chip text-accent-300">embeddings · rerank</span>
                            )}
                          </div>
                          <p className="mt-2 font-mono text-xs text-slate-500">{credential.key_hint}</p>
                          <p className="mt-1 text-xs text-slate-500">
                            {workspace ? `Workspace: ${workspace.name}` : "Scope: organization"} ·{" "}
                            {credential.last_validated_at
                              ? `Validated ${new Date(credential.last_validated_at).toLocaleString()}`
                              : "Not validated yet"}
                          </p>
                          {credential.base_url && <p className="mt-1 truncate text-xs text-slate-600">{credential.base_url}</p>}
                        </div>
                        <div className="flex gap-2">
                          <button
                            className="btn py-1.5 text-xs"
                            onClick={() => void validate(credential)}
                            disabled={busyId === credential.id}
                          >
                            <RefreshCw size={13} className={busyId === credential.id ? "animate-spin" : ""} />
                            {busyId === credential.id ? "Checking…" : "Validate"}
                          </button>
                          {canWrite && (
                            <button
                              className="btn btn-danger py-1.5 text-xs"
                              onClick={() => void remove(credential)}
                              disabled={busyId === credential.id}
                            >
                              <Trash2 size={13} /> Delete
                            </button>
                          )}
                        </div>
                      </div>
                    </motion.li>
                  );
                })}
              </ul>
            )}

            <div className="surface mt-6 p-5 text-sm leading-6 text-zinc-400">
              <h2 className="mb-4 flex items-center gap-2 font-semibold text-white">
                <Lock size={16} className="text-brand-300" /> How key custody works
              </h2>
              <ul className="space-y-3">
                {[
                  { icon: KeyRound, text: "Each secret gets a random 256-bit data key and a unique AES-GCM nonce." },
                  { icon: Fingerprint, text: "The data key is wrapped by the deployment master key; tenant and provider are authenticated as associated data." },
                  { icon: Cpu, text: "Only the runtime request decrypts a key, in memory, and only for the selected provider." },
                  { icon: ScrollText, text: "Audit events record provider actions, never key material." },
                ].map((row) => {
                  const Icon = row.icon;
                  return (
                    <li key={row.text} className="flex items-start gap-3">
                      <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-white/10 bg-white/[0.04] text-brand-300">
                        <Icon size={14} />
                      </span>
                      <span className="leading-6">{row.text}</span>
                    </li>
                  );
                })}
              </ul>
            </div>
          </section>
        </div>
      </main>
    </div>
  );
}
