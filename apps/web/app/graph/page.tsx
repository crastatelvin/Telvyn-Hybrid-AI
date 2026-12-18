"use client";

import {
  ArrowRight,
  Database,
  Filter,
  GitBranch,
  Loader2,
  Network,
  RefreshCw,
  Search,
  Share2,
  Sparkles,
  X,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type {
  ExtractResponse,
  ExtractionRun,
  Document,
  GraphEdge,
  GraphEntity,
  GraphNeighborhood,
  GraphPath,
  GraphStats,
  MeResponse,
  Workspace,
} from "@/lib/types";
import { AppNav } from "@/components/AppNav";
import { FadeUp, GlowCard, Stagger, StaggerItem } from "@/components/premium";

const ENTITY_TYPE_COLORS: Record<string, string> = {
  Project: "text-sky-300 border-sky-500/40 bg-sky-500/10",
  Service: "text-emerald-300 border-emerald-500/40 bg-emerald-500/10",
  Team: "text-violet-300 border-violet-500/40 bg-violet-500/10",
  Person: "text-amber-300 border-amber-500/40 bg-amber-500/10",
  Incident: "text-red-300 border-red-500/40 bg-red-500/10",
  Policy: "text-fuchsia-300 border-fuchsia-500/40 bg-fuchsia-500/10",
  Environment: "text-cyan-300 border-cyan-500/40 bg-cyan-500/10",
  Document: "text-zinc-300 border-zinc-500/40 bg-zinc-500/10",
  Chunk: "text-zinc-400 border-zinc-600/40 bg-zinc-600/10",
};

const EDGE_TYPE_LABELS: Record<string, string> = {
  OWNS: "owns",
  DEPENDS_ON: "depends on",
  PART_OF: "part of",
  MENTIONS: "mentions",
  AFFECTS: "affects",
  SUPERSEDES: "supersedes",
  AUTHORED_BY: "authored by",
};

function entityTypeClass(entityType: string): string {
  return ENTITY_TYPE_COLORS[entityType] ?? "text-zinc-300 border-zinc-500/40 bg-zinc-500/10";
}

function confidenceBadge(confidence: string) {
  if (confidence === "high") return "border-emerald-500/40 text-emerald-300";
  if (confidence === "low") return "border-red-500/40 text-red-300";
  return "border-amber-500/40 text-amber-300";
}

export default function GraphPage() {
  const [me, setMe] = useState<MeResponse | null>(null);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspaceId, setWorkspaceId] = useState("");
  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [entities, setEntities] = useState<GraphEntity[]>([]);
  const [neighborhood, setNeighborhood] = useState<GraphNeighborhood | null>(null);
  const [selectedEntity, setSelectedEntity] = useState<GraphEntity | null>(null);
  const [path, setPath] = useState<GraphPath | null>(null);
  const [pathSource, setPathSource] = useState("");
  const [pathTarget, setPathTarget] = useState("");
  const [findingPath, setFindingPath] = useState(false);
  const [stats, setStats] = useState<GraphStats | null>(null);
  const [backend, setBackend] = useState("unknown");
  const [extractionRuns, setExtractionRuns] = useState<ExtractionRun[]>([]);
  const [documents, setDocuments] = useState<Document[]>([]);
  const [selectedDocumentId, setSelectedDocumentId] = useState("");
  const [extracting, setExtracting] = useState(false);
  const [lastExtract, setLastExtract] = useState<ExtractResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const canWrite = (me?.orgs[0]?.role ?? "viewer") !== "viewer";

  const loadStats = useCallback(async () => {
    try {
      const result = await api.getGraphStats();
      setStats(result.stats);
      setBackend(result.backend);
    } catch {
      // Graph disabled or unavailable - ignore for the stats card.
      setStats(null);
      setBackend("none");
    }
  }, []);

  const loadExtractionRuns = useCallback(async () => {
    try {
      const runs = await api.listGraphExtractionRuns();
      setExtractionRuns(runs.slice(0, 20));
    } catch {
      setExtractionRuns([]);
    }
  }, []);

  const searchEntities = useCallback(async (q: string) => {
    if (!q.trim()) {
      setEntities([]);
      return;
    }
    setSearching(true);
    setError(null);
    try {
      const result = await api.searchGraphEntities(q);
      setEntities(result.entities);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setError("Graph RAG is disabled. Enable the graph profile to use entity search.");
        setEntities([]);
      } else {
        setError(err instanceof ApiError ? err.message : "Search failed.");
        setEntities([]);
      }
    } finally {
      setSearching(false);
    }
  }, []);

  const loadNeighborhood = useCallback(async (seedIds: string[], maxDepth = 2) => {
    if (!seedIds.length) {
      setNeighborhood(null);
      return;
    }
    try {
      const result = await api.getGraphNeighborhood(seedIds, maxDepth);
      setNeighborhood(result);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load neighborhood.");
    }
  }, []);

  const findPath = useCallback(async () => {
    if (!pathSource || !pathTarget) {
      setError("Select both a source and target entity.");
      return;
    }
    setFindingPath(true);
    setError(null);
    try {
      const result = await api.findGraphPath(pathSource, pathTarget);
      setPath(result.path);
      if (!result.found) {
        setError("No path found between those entities within the depth limit.");
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Path lookup failed.");
    } finally {
      setFindingPath(false);
    }
  }, [pathSource, pathTarget]);

  const runExtraction = useCallback(async (documentId: string) => {
    setExtracting(true);
    setError(null);
    try {
      const result = await api.extractGraph(documentId);
      setLastExtract(result);
      await Promise.all([loadStats(), loadExtractionRuns()]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Extraction failed.");
    } finally {
      setExtracting(false);
    }
  }, [loadStats, loadExtractionRuns]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const profile = await api.me();
        if (cancelled) return;
        setMe(profile);
        const ws = await api.workspaces();
        if (cancelled) return;
        setWorkspaces(ws);
        if (ws.length > 0) {
          setWorkspaceId(ws[0].id);
        }
        await Promise.all([loadStats(), loadExtractionRuns()]);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : "Failed to load.");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [loadStats, loadExtractionRuns]);

  useEffect(() => {
    if (!query.trim()) {
      setEntities([]);
      return;
    }
    const timer = setTimeout(() => void searchEntities(query), 250);
    return () => clearTimeout(timer);
  }, [query, searchEntities]);

  useEffect(() => {
    if (!workspaceId) return;
    let cancelled = false;
    void (async () => {
      try {
        const docs = await api.documents(workspaceId);
        if (cancelled) return;
        setDocuments(docs);
        setSelectedDocumentId((current) => current || docs[0]?.id || "");
      } catch {
        setDocuments([]);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  const entityById = useMemo(() => {
    const map = new Map<string, GraphEntity>();
    for (const node of neighborhood?.nodes ?? []) map.set(node.id, node);
    for (const entity of entities) map.set(entity.id, entity);
    return map;
  }, [neighborhood, entities]);

  const selectedEdges = useMemo(() => {
    if (!selectedEntity) return { out: [], in: [] };
    const out: GraphEdge[] = [];
    const inEdges: GraphEdge[] = [];
    for (const edge of neighborhood?.edges ?? []) {
      if (edge.source_entity_id === selectedEntity.id) out.push(edge);
      if (edge.target_entity_id === selectedEntity.id) inEdges.push(edge);
    }
    return { out, in: inEdges };
  }, [neighborhood, selectedEntity]);

  const entityOptions = useMemo(() => {
    const map = new Map<string, GraphEntity>();
    for (const entity of entities) map.set(entity.id, entity);
    for (const node of neighborhood?.nodes ?? []) map.set(node.id, node);
    return Array.from(map.values());
  }, [entities, neighborhood]);

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#05060a] text-zinc-400">
        <Loader2 className="h-6 w-6 animate-spin" />
        <span className="ml-3 text-sm">Loading graph…</span>
      </div>
    );
  }

  if (!me) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#05060a] text-zinc-400">
        <Link href="/login" className="text-sm text-brand-300 hover:underline">
          Sign in to view the graph
        </Link>
      </div>
    );
  }

  const graphEnabled = backend !== "none" && backend !== "unknown";

  return (
    <div className="min-h-screen bg-[#05060a] text-zinc-200">
      <AppNav me={me} />
      <main className="mx-auto max-w-7xl px-4 py-8 sm:px-6">
        <FadeUp>
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div>
              <div className="flex items-center gap-2 text-xs uppercase tracking-[0.2em] text-brand-300/80">
                <Network size={14} />
                Graph RAG
              </div>
              <h1 className="mt-2 font-serif text-3xl text-white sm:text-4xl">Knowledge graph</h1>
              <p className="mt-2 max-w-2xl text-sm text-zinc-400">
                Entities and relationships extracted from your documents. Use it for relationship
                questions: ownership, dependencies, and multi-hop impact.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <span className="inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/[0.03] px-3 py-1.5 text-xs text-zinc-300">
                <span
                  className={`h-2 w-2 rounded-full ${graphEnabled ? "bg-emerald-400" : "bg-amber-400"}`}
                />
                {graphEnabled ? `backend: ${backend}` : "graph disabled"}
              </span>
              <button
                type="button"
                onClick={() => void loadStats()}
                className="btn"
                title="Refresh graph stats"
              >
                <RefreshCw size={15} />
                <span className="hidden sm:inline">Refresh</span>
              </button>
            </div>
          </div>
        </FadeUp>

        {error && (
          <div className="mt-6 flex items-start justify-between gap-3 rounded-2xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-200">
            <span>{error}</span>
            <button type="button" onClick={() => setError(null)} className="text-red-300 hover:text-red-200" aria-label="Dismiss">
              <X size={16} />
            </button>
          </div>
        )}

        {!graphEnabled && (
          <GlowCard className="mt-6">
            <div className="flex flex-wrap items-start gap-4">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-amber-500/40 bg-amber-500/10 text-amber-300">
                <Share2 size={20} />
              </div>
              <div className="min-w-0 flex-1">
                <h2 className="text-sm font-semibold text-white">Graph RAG is not enabled</h2>
                <p className="mt-1 text-sm text-zinc-400">
                  Start the graph profile and run an extraction to populate entities and edges. Until
                  then, chat uses hybrid retrieval (vector + full-text) only.
                </p>
                <pre className="mt-3 overflow-x-auto rounded-xl border border-white/10 bg-black/40 px-3 py-2 text-xs text-zinc-400">
                  docker compose --profile graph up -d
                </pre>
              </div>
            </div>
          </GlowCard>
        )}

        <Stagger className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StaggerItem>
            <GlowCard className="!">
              <div className="flex items-center gap-3">
                <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-brand-500/40 bg-brand-500/10 text-brand-300">
                  <Database size={18} />
                </div>
                <div>
                  <div className="text-xs uppercase tracking-wide text-zinc-500">Entities</div>
                  <div className="text-xl font-semibold text-white">{stats?.entity_count ?? 0}</div>
                </div>
              </div>
            </GlowCard>
          </StaggerItem>
          <StaggerItem>
            <GlowCard className="!">
              <div className="flex items-center gap-3">
                <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-emerald-500/40 bg-emerald-500/10 text-emerald-300">
                  <GitBranch size={18} />
                </div>
                <div>
                  <div className="text-xs uppercase tracking-wide text-zinc-500">Edges</div>
                  <div className="text-xl font-semibold text-white">{stats?.edge_count ?? 0}</div>
                </div>
              </div>
            </GlowCard>
          </StaggerItem>
          <StaggerItem>
            <GlowCard className="!">
              <div className="flex items-center gap-3">
                <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-amber-500/40 bg-amber-500/10 text-amber-300">
                  <Filter size={18} />
                </div>
                <div>
                  <div className="text-xs uppercase tracking-wide text-zinc-500">Awaiting review</div>
                  <div className="text-xl font-semibold text-white">
                    {(stats?.entities_pending_review ?? 0) + (stats?.edges_pending_review ?? 0)}
                  </div>
                </div>
              </div>
            </GlowCard>
          </StaggerItem>
          <StaggerItem>
            <GlowCard className="!">
              <div className="flex items-center gap-3">
                <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-violet-500/40 bg-violet-500/10 text-violet-300">
                  <Sparkles size={18} />
                </div>
                <div>
                  <div className="text-xs uppercase tracking-wide text-zinc-500">Stale docs</div>
                  <div className="text-xl font-semibold text-white">{stats?.stale_document_count ?? 0}</div>
                </div>
              </div>
            </GlowCard>
          </StaggerItem>
        </Stagger>

        <div className="mt-6 grid gap-4 lg:grid-cols-3">
          <GlowCard className="lg:col-span-2">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
                <Search size={16} className="text-brand-300" />
                Search entities
              </h2>
              <div className="flex items-center gap-2">
                <select
                  aria-label="Workspace"
                  value={workspaceId}
                  onChange={(e) => setWorkspaceId(e.target.value)}
                  className="input w-44 text-sm"
                >
                  {workspaces.map((ws) => (
                    <option key={ws.id} value={ws.id}>
                      {ws.name}
                    </option>
                  ))}
                </select>
                <div className="relative">
                  <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-zinc-500" />
                  <input
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder="Search entities…"
                    className="input w-64 pl-9"
                  />
                  {searching && <Loader2 className="absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 animate-spin text-zinc-500" />}
                </div>
              </div>
            </div>

            <div className="mt-4 grid gap-2 sm:grid-cols-2">
              {entities.length === 0 && (
                <p className="col-span-full text-sm text-zinc-500">
                  {query ? "No matching entities." : "Type a query to search the graph."}
                </p>
              )}
              {entities.map((entity) => (
                <button
                  key={entity.id}
                  type="button"
                  onClick={() => {
                    setSelectedEntity(entity);
                    void loadNeighborhood([entity.id]);
                    setPath(null);
                  }}
                  className={`rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2.5 text-left transition-colors hover:border-white/25 hover:bg-white/[0.06] ${
                    selectedEntity?.id === entity.id ? "border-brand-500/60 bg-brand-500/10" : ""
                  }`}
                >
                  <div className="flex items-center gap-2">
                    <span className={`rounded-full border px-2 py-0.5 text-[11px] ${entityTypeClass(entity.entity_type)}`}>
                      {entity.entity_type}
                    </span>
                    <span className="min-w-0 truncate text-sm text-white">{entity.name}</span>
                  </div>
                  <div className="mt-1 flex items-center gap-2 text-xs text-zinc-500">
                    <span className={`rounded-full border px-1.5 py-0.5 ${confidenceBadge(entity.confidence)}`}>
                      {entity.confidence}
                    </span>
                    <span className="truncate font-mono">{entity.canonical_key}</span>
                  </div>
                </button>
              ))}
            </div>
          </GlowCard>

          <div className="space-y-4">
            <GlowCard>
              <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
                <Network size={16} className="text-brand-300" />
                Find a path
              </h2>
              <div className="mt-3 space-y-2">
                <select
                  aria-label="Source entity"
                  value={pathSource}
                  onChange={(e) => setPathSource(e.target.value)}
                  className="input w-full text-sm"
                >
                  <option value="">Source entity…</option>
                  {entityOptions.map((entity) => (
                    <option key={entity.id} value={entity.id}>
                      {entity.entity_type}: {entity.name}
                    </option>
                  ))}
                </select>
                <ArrowRight size={16} className="mx-auto text-zinc-600" />
                <select
                  aria-label="Target entity"
                  value={pathTarget}
                  onChange={(e) => setPathTarget(e.target.value)}
                  className="input w-full text-sm"
                >
                  <option value="">Target entity…</option>
                  {entityOptions.map((entity) => (
                    <option key={entity.id} value={entity.id}>
                      {entity.entity_type}: {entity.name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={() => void findPath()}
                  disabled={findingPath || !pathSource || !pathTarget}
                  className="btn w-full"
                >
                  {findingPath ? <Loader2 size={15} className="animate-spin" /> : <GitBranch size={15} />}
                  Find path
                </button>
              </div>
              {path && (
                <div className="mt-3 rounded-xl border border-white/10 bg-black/30 p-3">
                  <div className="text-xs uppercase tracking-wide text-zinc-500">Path ({path.length} hops)</div>
                  <ol className="mt-2 space-y-1 text-sm text-zinc-300">
                    {path.hops.map((hop, index) => {
                      const node = (hop as { node?: { id: string; name?: string; entity_type?: string } }).node;
                      const edge = (hop as { edge?: { type: string } }).edge;
                      return (
                        <li key={index} className="flex items-center gap-2">
                          {node && (
                            <>
                              <span className={`rounded-full border px-2 py-0.5 text-[11px] ${entityTypeClass(node.entity_type ?? "")}`}>
                                {node.entity_type ?? "Entity"}
                              </span>
                              <span className="text-white">{node.name ?? node.id}</span>
                            </>
                          )}
                          {edge && (
                            <>
                              <ArrowRight size={14} className="text-zinc-500" />
                              <span className="text-xs text-zinc-500">{EDGE_TYPE_LABELS[edge.type] ?? edge.type}</span>
                            </>
                          )}
                        </li>
                      );
                    })}
                  </ol>
                </div>
              )}
            </GlowCard>

            <GlowCard>
              <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
                <Database size={16} className="text-brand-300" />
                Extraction runs
              </h2>
              <div className="mt-3 space-y-2">
                {canWrite && documents.length > 0 && (
                  <div className="mb-3">
                    <label
                      className="text-xs uppercase tracking-wide text-zinc-500"
                      htmlFor="graph-extract-document"
                    >
                      Document
                    </label>
                    <select
                      id="graph-extract-document"
                      value={selectedDocumentId}
                      onChange={(event) => setSelectedDocumentId(event.target.value)}
                      className="input mt-1 w-full text-sm"
                    >
                      {documents.map((doc) => (
                        <option key={doc.id} value={doc.id}>
                          {doc.title}
                        </option>
                      ))}
                    </select>
                  </div>
                )}
                {extractionRuns.length === 0 && (
                  <p className="text-sm text-zinc-500">No extraction runs yet.</p>
                )}
                {extractionRuns.map((run) => (
                  <div key={run.id} className="rounded-xl border border-white/10 bg-black/30 p-3">
                    <div className="flex items-center justify-between gap-2">
                      <span className="min-w-0 truncate font-mono text-xs text-zinc-400">{run.document_id.slice(0, 12)}</span>
                      <span className={`rounded-full border px-2 py-0.5 text-[11px] ${
                        run.status === "done"
                          ? "border-emerald-500/40 text-emerald-300"
                          : run.status === "failed"
                            ? "border-red-500/40 text-red-300"
                            : "border-amber-500/40 text-amber-300"
                      }`}>
                        {run.status}
                      </span>
                    </div>
                    <div className="mt-1 text-xs text-zinc-500">
                      {run.entities_created} entities · {run.edges_created} edges · {run.edges_needing_review} need review
                    </div>
                    {run.error && <div className="mt-1 text-xs text-red-300">{run.error}</div>}
                  </div>
                ))}
              </div>
              {canWrite && (
                <>
                  {documents.length === 0 && (
                    <p className="mt-3 text-xs text-amber-300">
                      Upload a document to this workspace before extracting.
                    </p>
                  )}
                  <button
                    type="button"
                    onClick={() => void runExtraction(selectedDocumentId)}
                    disabled={extracting || !selectedDocumentId}
                    className="btn mt-3 w-full disabled:opacity-50"
                  >
                    {extracting ? <Loader2 size={15} className="animate-spin" /> : <RefreshCw size={15} />}
                    Run extraction
                  </button>
                </>
              )}
            </GlowCard>
          </div>
        </div>

        {selectedEntity && (
          <GlowCard className="mt-4">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className={`rounded-full border px-2 py-0.5 text-[11px] ${entityTypeClass(selectedEntity.entity_type)}`}>
                    {selectedEntity.entity_type}
                  </span>
                  <span className={`rounded-full border px-2 py-0.5 text-[11px] ${confidenceBadge(selectedEntity.confidence)}`}>
                    {selectedEntity.confidence}
                  </span>
                  <span className="rounded-full border border-white/10 px-2 py-0.5 text-[11px] text-zinc-400">
                    {selectedEntity.review_status}
                  </span>
                </div>
                <h2 className="mt-2 font-serif text-xl text-white">{selectedEntity.name}</h2>
                <p className="mt-1 font-mono text-xs text-zinc-500">{selectedEntity.canonical_key}</p>
              </div>
              <button
                type="button"
                onClick={() => {
                  setSelectedEntity(null);
                  setNeighborhood(null);
                }}
                className="btn"
              >
                <X size={15} />
                Close
              </button>
            </div>

            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              <div>
                <h3 className="text-xs uppercase tracking-wide text-zinc-500">Outgoing edges</h3>
                <ul className="mt-2 space-y-2">
                  {selectedEdges.out.length === 0 && <li className="text-sm text-zinc-500">None.</li>}
                  {selectedEdges.out.map((edge) => {
                    const target = entityById.get(edge.target_entity_id);
                    return (
                      <li key={edge.id} className="rounded-xl border border-white/10 bg-black/30 px-3 py-2">
                        <div className="flex items-center gap-2">
                          <span className="text-xs text-zinc-500">{EDGE_TYPE_LABELS[edge.edge_type] ?? edge.edge_type}</span>
                          <span className="text-xs text-zinc-500">{edge.confidence}</span>
                        </div>
                        <button
                          type="button"
                          onClick={() => {
                            if (!target) return;
                            setSelectedEntity(target);
                            void loadNeighborhood([target.id]);
                          }}
                          className="mt-1 block text-sm text-white hover:text-brand-300"
                        >
                          {target?.name ?? edge.target_entity_id}
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </div>
              <div>
                <h3 className="text-xs uppercase tracking-wide text-zinc-500">Incoming edges</h3>
                <ul className="mt-2 space-y-2">
                  {selectedEdges.in.length === 0 && <li className="text-sm text-zinc-500">None.</li>}
                  {selectedEdges.in.map((edge) => {
                    const source = entityById.get(edge.source_entity_id);
                    return (
                      <li key={edge.id} className="rounded-xl border border-white/10 bg-black/30 px-3 py-2">
                        <div className="flex items-center gap-2">
                          <span className="text-xs text-zinc-500">{EDGE_TYPE_LABELS[edge.edge_type] ?? edge.edge_type}</span>
                          <span className="text-xs text-zinc-500">{edge.confidence}</span>
                        </div>
                        <button
                          type="button"
                          onClick={() => {
                            if (!source) return;
                            setSelectedEntity(source);
                            void loadNeighborhood([source.id]);
                          }}
                          className="mt-1 block text-sm text-white hover:text-brand-300"
                        >
                          {source?.name ?? edge.source_entity_id}
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </div>
            </div>
          </GlowCard>
        )}

        {neighborhood && (
          <GlowCard className="mt-4">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
              <Share2 size={16} className="text-brand-300" />
              Neighborhood ({neighborhood.nodes.length} nodes · {neighborhood.edges.length} edges)
              {neighborhood.truncated && <span className="text-xs text-amber-300">(truncated)</span>}
            </h2>
            <p className="mt-2 whitespace-pre-wrap text-sm leading-relaxed text-zinc-400">{neighborhood.context_text}</p>
            {neighborhood.paths.length > 0 && (
              <div className="mt-3 flex flex-wrap gap-2">
                {neighborhood.paths.slice(0, 20).map((path, index) => (
                  <span
                    key={index}
                    className="rounded-full border border-white/10 bg-white/[0.03] px-2.5 py-1 text-xs text-zinc-400"
                  >
                    {path.from} --{path.edge}--&gt; {path.to}
                  </span>
                ))}
              </div>
            )}
          </GlowCard>
        )}

        {lastExtract && (
          <GlowCard className="mt-4">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
              <Sparkles size={16} className="text-brand-300" />
              Latest extraction
            </h2>
            <div className="mt-2 grid gap-2 sm:grid-cols-4">
              <div>
                <div className="text-xs text-zinc-500">Entities</div>
                <div className="text-lg font-semibold text-white">{lastExtract.entities_created}</div>
              </div>
              <div>
                <div className="text-xs text-zinc-500">Edges</div>
                <div className="text-lg font-semibold text-white">{lastExtract.edges_created}</div>
              </div>
              <div>
                <div className="text-xs text-zinc-500">Need review</div>
                <div className="text-lg font-semibold text-amber-300">{lastExtract.edges_needing_review}</div>
              </div>
              <div>
                <div className="text-xs text-zinc-500">Run</div>
                <div className="truncate font-mono text-sm text-white">{lastExtract.run_id.slice(0, 12)}</div>
              </div>
            </div>
            {lastExtract.warnings.length > 0 && (
              <ul className="mt-2 space-y-1 text-xs text-amber-300">
                {lastExtract.warnings.map((warning, index) => (
                  <li key={index}>• {warning}</li>
                ))}
              </ul>
            )}
            {lastExtract.error && <p className="mt-2 text-sm text-red-300">{lastExtract.error}</p>}
          </GlowCard>
        )}
      </main>
    </div>
  );
}
