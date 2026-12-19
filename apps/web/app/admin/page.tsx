"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, ShieldCheck } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import type { AuditPage, MeResponse } from "@/lib/types";
import { AppNav } from "@/components/AppNav";
import { FadeUp, TypingDots } from "@/components/premium";

const PAGE_SIZE = 50;

export default function AdminPage() {
  const router = useRouter();
  const [me, setMe] = useState<MeResponse | null>(null);
  const [page, setPage] = useState<AuditPage | null>(null);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      setError(null);
      try {
        const profile = await api.me();
        if (cancelled) return;
        setMe(profile);
        const data = await api.audit(PAGE_SIZE, offset);
        if (!cancelled) setPage(data);
      } catch (caught) {
        if (caught instanceof ApiError && caught.status === 401) {
          router.replace("/login");
          return;
        }
        if (!cancelled) {
          setError(
            caught instanceof ApiError && caught.status === 403
              ? "The audit log is available to owners and admins only."
              : caught instanceof Error
                ? caught.message
                : "Could not load the audit log.",
          );
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [offset, router]);

  if (!me) {
    return (
      <main className="flex min-h-dvh items-center justify-center text-sm text-slate-400">
        {loading ? "Loading audit log…" : error ?? "Sign in to continue."}
      </main>
    );
  }

  return (
    <div className="min-h-dvh">
      <AppNav me={me} />
      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
        <FadeUp className="mb-8">
          <div className="flex items-center gap-3">
            <span className="glass flex h-11 w-11 items-center justify-center rounded-2xl text-brand-300">
              <ShieldCheck size={20} />
            </span>
            <div>
              <h1 className="text-2xl font-semibold tracking-tight text-white">
                Audit log <span className="text-gradient font-serif font-normal italic">trail</span>
              </h1>
              <p className="text-sm text-zinc-500">Every security-relevant action, accounted for.</p>
            </div>
          </div>
          <p className="mt-4 max-w-3xl text-sm leading-6 text-zinc-400">
            Security-relevant actions in {me.orgs[0]?.name}: authentication, workspace and
            conversation changes, provider key lifecycle, and usage. Key material is never recorded.
          </p>
        </FadeUp>

        {error && (
          <div role="alert" className="mb-5 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-200">
            {error}
          </div>
        )}

        {page && (
          <>
            <div className="surface overflow-x-auto">
              <table className="w-full min-w-[760px] text-left text-sm">
                <thead className="border-b border-white/[0.08] bg-white/[0.02] text-xs uppercase tracking-wide text-zinc-500">
                  <tr>
                    <th className="px-4 py-3 font-medium">Time</th>
                    <th className="px-4 py-3 font-medium">Action</th>
                    <th className="px-4 py-3 font-medium">Target</th>
                    <th className="px-4 py-3 font-medium">Actor</th>
                    <th className="px-4 py-3 font-medium">IP</th>
                  </tr>
                </thead>
                <tbody>
                  {page.items.length === 0 ? (
                    <tr>
                      <td className="px-4 py-6 text-slate-500" colSpan={5}>
                        No events recorded yet.
                      </td>
                    </tr>
                  ) : (
                    page.items.map((entry) => (
                      <tr key={entry.id} className="border-b border-white/[0.05] text-zinc-300 transition-colors duration-200 last:border-0 hover:bg-white/[0.025]">
                        <td className="whitespace-nowrap px-4 py-3 text-xs text-slate-500">
                          {new Date(entry.created_at).toLocaleString()}
                        </td>
                        <td className="px-4 py-3 font-mono text-xs text-brand-300">{entry.action}</td>
                        <td className="px-4 py-3 text-xs text-slate-400">
                          {entry.target_type ?? "—"}
                          {entry.target_id && (
                            <span className="ml-1.5 font-mono text-[11px] text-slate-600">
                              {entry.target_id.slice(0, 8)}
                            </span>
                          )}
                        </td>
                        <td className="px-4 py-3 font-mono text-[11px] text-slate-500">
                          {entry.actor_id ? entry.actor_id.slice(0, 8) : "system"}
                        </td>
                        <td className="px-4 py-3 font-mono text-[11px] text-slate-500">{entry.ip ?? "—"}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>

            <div className="mt-4 flex items-center justify-between text-sm text-slate-500">
              <span>
                {page.total === 0 ? "0 events" : `${offset + 1}–${Math.min(offset + PAGE_SIZE, page.total)} of ${page.total}`}
              </span>
              <div className="flex gap-2">
                <button className="btn py-1.5 text-xs" onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))} disabled={offset === 0 || loading}>
                  <ChevronLeft size={14} /> Previous
                </button>
                <button
                  className="btn py-1.5 text-xs"
                  onClick={() => setOffset(offset + PAGE_SIZE)}
                  disabled={offset + PAGE_SIZE >= page.total || loading}
                >
                  Next <ChevronRight size={14} />
                </button>
              </div>
            </div>
          </>
        )}

        {loading && !page && (
          <p className="flex items-center gap-2.5 text-sm text-zinc-500">
            Loading events <TypingDots />
          </p>
        )}
      </main>
    </div>
  );
}
