"use client";

import { motion } from "framer-motion";
import { FileText, Link2, Loader2, RefreshCw, Search, Trash2, Upload } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { Citation, Document, MeResponse, Workspace } from "@/lib/types";
import { AppNav } from "@/components/AppNav";
import { CitationList } from "@/components/chat/MessageList";
import { FadeUp, PulseDot, TypingDots } from "@/components/premium";

const ACCEPTED_TYPES =
  ".pdf,.docx,.md,.markdown,.txt,.html,.htm,.csv,.json,.py,.js,.ts,.tsx,.java,.go,.rs,.sql,.yaml,.yml,.toml,.xml,.rst,.log,.sh,.css,.rb,.php,.c,.h,.cpp,.cs";

const CREDENTIAL_FINDINGS = ["api_key", "aws_access_key", "private_key", "bearer_token", "credential_assignment"];

function statusClass(status: string): string {
  if (status === "indexed") return "border-emerald-500/40 text-emerald-300";
  if (status === "failed") return "border-red-500/40 text-red-300";
  return "border-amber-500/40 text-amber-300";
}

function redactedCount(document: Document): number {
  return CREDENTIAL_FINDINGS.reduce((total, key) => total + (document.scan_findings[key] ?? 0), 0);
}

export default function DocumentsPage() {
  const router = useRouter();
  const [me, setMe] = useState<MeResponse | null>(null);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspaceId, setWorkspaceId] = useState("");
  const [documents, setDocuments] = useState<Document[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [sourceUrl, setSourceUrl] = useState("");
  const [ingestingUrl, setIngestingUrl] = useState(false);
  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [results, setResults] = useState<Citation[] | null>(null);
  const [actionId, setActionId] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const canWrite = (me?.orgs[0]?.role ?? "viewer") !== "viewer";

  const loadDocuments = useCallback(async (targetWorkspaceId: string) => {
    const rows = await api.documents(targetWorkspaceId);
    setDocuments(rows);
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const profile = await api.me();
        if (cancelled) return;
        setMe(profile);
        const rows = await api.workspaces();
        if (cancelled) return;
        setWorkspaces(rows);
        if (rows.length) {
          setWorkspaceId(rows[0].id);
          await loadDocuments(rows[0].id);
        }
      } catch (caught) {
        if (caught instanceof ApiError && caught.status === 401) {
          router.replace("/login");
          return;
        }
        if (!cancelled) setError(caught instanceof Error ? caught.message : "Could not load documents.");
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [loadDocuments, router]);

  async function changeWorkspace(nextId: string) {
    setWorkspaceId(nextId);
    setResults(null);
    setError(null);
    if (!nextId) return;
    setLoading(true);
    try {
      await loadDocuments(nextId);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not load documents.");
    } finally {
      setLoading(false);
    }
  }

  async function handleUpload(event: React.FormEvent) {
    event.preventDefault();
    if (!workspaceId || !uploadFile) return;
    setUploading(true);
    setError(null);
    setNotice(null);
    try {
      const uploaded = await api.uploadDocument(workspaceId, uploadFile, uploadTitle);
      setUploadTitle("");
      setUploadFile(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
      await loadDocuments(workspaceId);
      setNotice(
        uploaded.deduplicated
          ? `"${uploaded.title}" was already indexed (identical content); returned the existing document.`
          : uploaded.status === "indexed"
            ? `"${uploaded.title}" indexed with ${uploaded.chunk_count} chunk(s).`
            : `"${uploaded.title}" was stored but indexing failed${uploaded.error ? `: ${uploaded.error}` : "."}`,
      );
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Upload failed.");
    } finally {
      setUploading(false);
    }
  }

  async function handleUrlIngest(event: React.FormEvent) {
    event.preventDefault();
    if (!workspaceId || !sourceUrl.trim()) return;
    setIngestingUrl(true);
    setError(null);
    setNotice(null);
    try {
      const ingested = await api.ingestUrl(workspaceId, sourceUrl.trim());
      setSourceUrl("");
      await loadDocuments(workspaceId);
      setNotice(
        ingested.deduplicated
          ? `"${ingested.title}" was already indexed (identical content).`
          : ingested.status === "indexed"
            ? `"${ingested.title}" fetched and indexed with ${ingested.chunk_count} chunk(s).`
            : `"${ingested.title}" was fetched but indexing failed${ingested.error ? `: ${ingested.error}` : "."}`,
      );
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "URL ingestion failed.");
    } finally {
      setIngestingUrl(false);
    }
  }

  async function handleSearch(event: React.FormEvent) {
    event.preventDefault();
    if (!workspaceId || !query.trim()) return;
    setSearching(true);
    setError(null);
    try {
      const response = await api.searchDocuments(workspaceId, query.trim());
      setResults(response.results);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Search failed.");
    } finally {
      setSearching(false);
    }
  }

  async function handleReindex(document: Document) {
    setActionId(document.id);
    setError(null);
    setNotice(null);
    try {
      const updated = await api.reindexDocument(document.id);
      setDocuments((previous) => previous.map((row) => (row.id === updated.id ? updated : row)));
      setNotice(`"${updated.title}" reindexed as v${updated.current_version} with ${updated.chunk_count} chunk(s).`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Reindex failed.");
    } finally {
      setActionId(null);
    }
  }

  async function handleDelete(document: Document) {
    if (!window.confirm(`Delete "${document.title}" and all of its chunks? This cannot be undone.`)) return;
    setActionId(document.id);
    setError(null);
    setNotice(null);
    try {
      await api.deleteDocument(document.id);
      setDocuments((previous) => previous.filter((row) => row.id !== document.id));
      setNotice(`"${document.title}" deleted.`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Delete failed.");
    } finally {
      setActionId(null);
    }
  }

  if (!me) {
    return (
      <main className="flex min-h-dvh items-center justify-center text-sm text-slate-400">
        {loading ? "Loading documents…" : error ?? "Sign in to continue."}
      </main>
    );
  }

  return (
    <div className="min-h-dvh">
      <AppNav me={me} />
      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
        <FadeUp className="mb-8 flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-white">
              <span className="text-gradient font-serif font-normal italic">Documents</span>
            </h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-400">
              Upload files or pages to this workspace. Content is stored in object storage, scanned for
              credentials, split into chunks, embedded locally, and retrieved for cited answers in chat.
            </p>
          </div>
          <label className="text-sm text-slate-400">
            Workspace{" "}
            <select
              className="input mt-1 w-auto py-1.5 text-xs sm:mt-0 sm:ml-2"
              value={workspaceId}
              onChange={(event) => void changeWorkspace(event.target.value)}
              disabled={loading || workspaces.length === 0}
              aria-label="Workspace"
            >
              {workspaces.length === 0 && <option value="">No workspace</option>}
              {workspaces.map((workspace) => (
                <option key={workspace.id} value={workspace.id}>
                  {workspace.name}
                </option>
              ))}
            </select>
          </label>
        </FadeUp>

        {error && (
          <div role="alert" className="mb-6 rounded-lg border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-200">
            {error}
          </div>
        )}
        {notice && (
          <div className="mb-6 rounded-lg border border-brand-500/30 bg-brand-500/10 px-4 py-3 text-sm text-brand-200">
            {notice}
          </div>
        )}

        {canWrite && (
          <div className="mb-8 grid gap-4 lg:grid-cols-2">
            <form onSubmit={handleUpload} className="surface p-5">
              <h2 className="mb-3 text-sm font-semibold text-white">Upload a file</h2>
              <label className="label" htmlFor="doc-title">Title (optional)</label>
              <input
                id="doc-title"
                className="input mb-3"
                value={uploadTitle}
                onChange={(event) => setUploadTitle(event.target.value)}
                placeholder="Defaults to the file name"
                maxLength={300}
              />
              <label className="label" htmlFor="doc-file">File</label>
              <label
                htmlFor="doc-file"
                onDragOver={(event) => {
                  event.preventDefault();
                  setDragOver(true);
                }}
                onDragLeave={() => setDragOver(false)}
                onDrop={(event) => {
                  event.preventDefault();
                  setDragOver(false);
                  setUploadFile(event.dataTransfer.files?.[0] ?? null);
                }}
                className={`mb-4 flex cursor-pointer flex-col items-center gap-2 rounded-xl border border-dashed px-4 py-6 text-center transition-all duration-300 ${
                  dragOver
                    ? "border-brand-400/70 bg-brand-400/10 shadow-glow"
                    : "border-white/15 bg-white/[0.02] hover:border-white/30 hover:bg-white/[0.04]"
                }`}
              >
                <Upload size={20} className="text-brand-300" />
                <span className="text-sm font-medium text-zinc-200">
                  {uploadFile ? uploadFile.name : "Drag a file here, or click to browse"}
                </span>
                <span className="text-xs text-zinc-500">PDF, DOCX, HTML, Markdown, text, and code</span>
              </label>
              <input
                id="doc-file"
                ref={fileInputRef}
                type="file"
                accept={ACCEPTED_TYPES}
                className="sr-only"
                onChange={(event) => setUploadFile(event.target.files?.[0] ?? null)}
              />
              <motion.button
                type="submit"
                whileTap={{ scale: 0.97 }}
                className="btn btn-primary"
                disabled={uploading || !uploadFile || !workspaceId}
              >
                {uploading ? (
                  <>
                    <Loader2 size={15} className="animate-spin" /> Indexing…
                  </>
                ) : (
                  <>
                    <Upload size={15} /> Upload & index
                  </>
                )}
              </motion.button>
              <p className="mt-3 text-xs text-slate-500">PDF, DOCX, HTML, Markdown, text, and code files up to the server limit.</p>
            </form>

            <form onSubmit={handleUrlIngest} className="surface p-5">
              <h2 className="mb-3 text-sm font-semibold text-white">Ingest a URL</h2>
              <label className="label" htmlFor="doc-url">Page URL</label>
              <input
                id="doc-url"
                className="input mb-4"
                type="url"
                required
                value={sourceUrl}
                onChange={(event) => setSourceUrl(event.target.value)}
                placeholder="https://example.com/runbook"
                maxLength={2000}
              />
              <motion.button
                type="submit"
                whileTap={{ scale: 0.97 }}
                className="btn btn-primary"
                disabled={ingestingUrl || !sourceUrl.trim() || !workspaceId}
              >
                {ingestingUrl ? (
                  <>
                    <Loader2 size={15} className="animate-spin" /> Fetching…
                  </>
                ) : (
                  <>
                    <Link2 size={15} /> Fetch & index
                  </>
                )}
              </motion.button>
              <p className="mt-3 text-xs text-slate-500">
                Private and metadata addresses are rejected. Credentials found in fetched content are redacted before indexing.
              </p>
            </form>
          </div>
        )}

        <section className="surface mb-8 p-5">
          <h2 className="mb-3 text-sm font-semibold text-white">Search this workspace</h2>
          <form onSubmit={handleSearch} className="flex flex-col gap-2 sm:flex-row">
            <input
              className="input flex-1"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Try a phrase from an uploaded document…"
              aria-label="Search query"
              maxLength={2000}
            />
            <motion.button
              type="submit"
              whileTap={{ scale: 0.97 }}
              className="btn"
              disabled={searching || !query.trim() || !workspaceId}
            >
              {searching ? <Loader2 size={15} className="animate-spin" /> : <Search size={15} />}
              {searching ? "Searching…" : "Search"}
            </motion.button>
          </form>
          {results !== null && (
            <div className="mt-4">
              {results.length ? (
                <CitationList citations={results} />
              ) : (
                <p className="text-sm text-slate-500">No matching chunks. Upload a document or try different terms.</p>
              )}
            </div>
          )}
        </section>

        <section>
          <h2 className="mb-3 text-sm font-semibold text-white">Indexed documents</h2>
          {loading ? (
            <p className="flex items-center gap-2.5 text-sm text-zinc-500">
              Loading documents <TypingDots />
            </p>
          ) : documents.length === 0 ? (
            <p className="surface p-5 text-sm text-slate-400">
              No documents yet. {canWrite ? "Upload a file or ingest a URL above to get started." : "Ask a member to add documents."}
            </p>
          ) : (
            <div className="space-y-3">
              {documents.map((document, index) => (
                <motion.article
                  key={document.id}
                  initial={{ opacity: 0, y: 14 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.45, delay: index * 0.05, ease: [0.22, 1, 0.36, 1] }}
                  className="surface flex flex-wrap items-start gap-3 p-4 transition-colors duration-300 hover:border-brand-400/30"
                >
                  <span className="glass flex h-10 w-10 shrink-0 items-center justify-center rounded-xl text-brand-300">
                    {document.source_type === "url" ? <Link2 size={17} /> : <FileText size={17} />}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="truncate font-medium text-zinc-100">{document.title}</h3>
                      <span className={`chip border bg-transparent ${statusClass(document.status)}`}>
                        {document.status === "processing" && <PulseDot className="bg-amber-300" />}
                        {document.status}
                      </span>
                      <span className="text-xs text-slate-500">
                        {document.source_type === "url" ? "URL" : "File"} · v{document.current_version} ·{" "}
                        {document.chunk_count} chunk(s) · {document.version_count} version(s)
                      </span>
                    </div>
                    {document.uri && (
                      <a href={document.uri} target="_blank" rel="noreferrer" className="link mt-1 block break-all text-xs">
                        {document.uri}
                      </a>
                    )}
                    {document.error && <p className="mt-1 text-xs text-red-300">{document.error}</p>}
                    {redactedCount(document) > 0 && (
                      <p className="mt-1 text-xs text-amber-300">
                        {redactedCount(document)} credential-like value(s) were redacted before indexing.
                      </p>
                    )}
                    <p className="mt-1 text-xs text-slate-600">
                      Updated {new Date(document.updated_at).toLocaleString()} · sha256 {document.sha256.slice(0, 12)}…
                    </p>
                  </div>
                  {canWrite && (
                    <div className="flex gap-2">
                      <button
                        type="button"
                        className="btn px-2.5 py-1.5 text-xs"
                        onClick={() => void handleReindex(document)}
                        disabled={actionId === document.id}
                      >
                        <RefreshCw size={13} className={actionId === document.id ? "animate-spin" : ""} />
                        Reindex
                      </button>
                      <button
                        type="button"
                        className="btn btn-danger px-2.5 py-1.5 text-xs"
                        onClick={() => void handleDelete(document)}
                        disabled={actionId === document.id}
                      >
                        <Trash2 size={13} /> Delete
                      </button>
                    </div>
                  )}
                </motion.article>
              ))}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
