"use client";

import { motion } from "framer-motion";
import { RefreshCw } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { MeResponse, UsageSummary } from "@/lib/types";
import { AppNav } from "@/components/AppNav";
import { AnimatedCounter, FadeUp, GlowCard, Stagger, StaggerItem } from "@/components/premium";

function number(value: number) {
  return new Intl.NumberFormat().format(value);
}

export default function UsagePage() {
  const router = useRouter();
  const [me, setMe] = useState<MeResponse | null>(null);
  const [summary, setSummary] = useState<UsageSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const profile = await api.me();
      setMe(profile);
      setSummary(await api.usage(30));
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 401) {
        router.replace("/login");
        return;
      }
      setError(caught instanceof Error ? caught.message : "Could not load usage.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (!me) {
    return (
      <main className="flex min-h-dvh items-center justify-center text-sm text-slate-400">
        {loading ? "Loading usage…" : error ?? "Sign in to continue."}
      </main>
    );
  }

  const maxDay = Math.max(1, ...(summary?.by_day.map((day) => day.input_tokens + day.output_tokens) ?? [1]));

  return (
    <div className="min-h-dvh">
      <AppNav me={me} />
      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
        <FadeUp className="mb-8 flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-white">
              Usage <span className="text-gradient font-serif font-normal italic">at a glance</span>
            </h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-400">
              Last 30 days for {me.orgs[0]?.name}. Token counts come from the provider when it reports
              them. Rows marked estimated use a character-based approximation and are labelled as such
              below.
            </p>
          </div>
          <button className="btn" onClick={() => void load()} disabled={loading}>
            <RefreshCw size={15} className={loading ? "animate-spin" : ""} />
            {loading ? "Refreshing…" : "Refresh"}
          </button>
        </FadeUp>

        {error && (
          <div role="alert" className="mb-5 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-200">
            {error}
          </div>
        )}

        {summary && (
          <>
            <Stagger className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {[
                { label: "Requests", value: summary.requests },
                { label: "Input tokens", value: summary.input_tokens },
                { label: "Output tokens", value: summary.output_tokens },
                { label: "Estimated responses", value: summary.estimated_requests },
              ].map((card) => (
                <StaggerItem key={card.label}>
                  <GlowCard className="p-5">
                    <p className="text-xs uppercase tracking-wide text-zinc-500">{card.label}</p>
                    <AnimatedCounter
                      to={card.value}
                      className="mt-2 block text-2xl font-semibold tracking-tight text-white"
                    />
                  </GlowCard>
                </StaggerItem>
              ))}
            </Stagger>

            <div className="mt-6 grid gap-6 lg:grid-cols-[1.5fr_1fr]">
              <section className="surface p-5">
                <h2 className="mb-4 text-base font-semibold text-white">Tokens by day</h2>
                {summary.by_day.length === 0 ? (
                  <p className="text-sm text-slate-500">No usage recorded yet. Send a message in chat to populate this view.</p>
                ) : (
                  <>
                    <div className="flex h-48 items-end gap-1.5" role="img" aria-label="Token usage by day">
                      {summary.by_day.map((day, index) => {
                        const total = day.input_tokens + day.output_tokens;
                        const height = Math.max(4, Math.round((total / maxDay) * 100));
                        return (
                          <div key={day.day} className="group relative flex h-full flex-1 flex-col items-center justify-end">
                            <motion.div
                              initial={{ height: "0%" }}
                              whileInView={{ height: `${height}%` }}
                              viewport={{ once: true }}
                              transition={{ duration: 0.8, delay: index * 0.04, ease: [0.22, 1, 0.36, 1] }}
                              className="w-full rounded-t-md bg-gradient-to-t from-brand-600/40 via-brand-500/70 to-brand-300 shadow-[0_0_18px_rgba(61,214,207,0.25)] transition-all duration-300 group-hover:from-brand-500/60 group-hover:to-brand-200"
                              title={`${day.day}: ${number(total)} tokens`}
                            />
                          </div>
                        );
                      })}
                    </div>
                    <table className="mt-4 w-full text-left text-xs text-slate-400">
                      <thead>
                        <tr className="border-b border-white/[0.08]">
                          <th className="py-2 font-medium">Day</th>
                          <th className="py-2 text-right font-medium">Requests</th>
                          <th className="py-2 text-right font-medium">Input</th>
                          <th className="py-2 text-right font-medium">Output</th>
                        </tr>
                      </thead>
                      <tbody>
                        {summary.by_day.map((day) => (
                          <tr key={day.day} className="border-b border-white/[0.05] transition-colors hover:bg-white/[0.025]">
                            <td className="py-2">{day.day}</td>
                            <td className="py-2 text-right">{day.requests}</td>
                            <td className="py-2 text-right">{number(day.input_tokens)}</td>
                            <td className="py-2 text-right">{number(day.output_tokens)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </>
                )}
              </section>

              <section className="surface p-5">
                <h2 className="mb-4 text-base font-semibold text-white">Requests by provider</h2>
                {Object.keys(summary.by_provider).length === 0 ? (
                  <p className="text-sm text-slate-500">Nothing recorded yet.</p>
                ) : (
                  <ul className="space-y-3">
                    {Object.entries(summary.by_provider)
                      .sort((a, b) => b[1] - a[1])
                      .map(([providerName, count]) => (
                        <li key={providerName}>
                          <div className="mb-1 flex justify-between text-sm">
                            <span className="text-slate-300">{providerName}</span>
                            <span className="text-slate-500">{count}</span>
                          </div>
                          <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.07]">
                            <motion.div
                              initial={{ width: "0%" }}
                              whileInView={{
                                width: `${Math.round((count / Math.max(1, summary.requests)) * 100)}%`,
                              }}
                              viewport={{ once: true }}
                              transition={{ duration: 0.9, ease: [0.22, 1, 0.36, 1] }}
                              className="h-full rounded-full bg-gradient-to-r from-brand-500 to-accent-400"
                            />
                          </div>
                        </li>
                      ))}
                  </ul>
                )}
                <p className="mt-6 border-t border-white/[0.07] pt-4 text-xs leading-5 text-slate-500">
                  Provider pricing is not fetched automatically, so no cost figure is shown. Add a
                  pricing table before presenting spend.
                </p>
              </section>
            </div>
          </>
        )}
      </main>
    </div>
  );
}
