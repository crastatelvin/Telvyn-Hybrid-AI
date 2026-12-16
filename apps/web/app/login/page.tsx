"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, ApiError } from "@/lib/api";
import { Logo } from "@/components/Logo";

type Mode = "login" | "register";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<Mode>("login");
  const [name, setName] = useState("");
  const [orgName, setOrgName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [requestId, setRequestId] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setRequestId(null);
    if (mode === "register" && password.length < 10) {
      setError("Use at least 10 characters for the password.");
      return;
    }
    setSubmitting(true);
    try {
      if (mode === "login") {
        await api.login(email, password);
      } else {
        await api.register({
          email,
          password,
          name: name.trim(),
          org_name: orgName.trim() || undefined,
        });
      }
      router.replace("/chat");
    } catch (caught) {
      if (caught instanceof ApiError) {
        setError(caught.message);
        setRequestId(caught.requestId ?? null);
      } else {
        setError("Could not reach the server. Check that the API is running.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  function switchMode(next: Mode) {
    setMode(next);
    setError(null);
    setRequestId(null);
  }

  return (
    <main className="grid min-h-dvh lg:grid-cols-[1.05fr_1fr]">
      <section className="relative hidden flex-col justify-between overflow-hidden border-r border-ink-700/60 p-12 lg:flex">
        <div className="absolute inset-0 -z-10 bg-[radial-gradient(700px_500px_at_20%_0%,rgba(61,214,207,0.12),transparent_60%)]" />
        <Logo />
        <div className="max-w-lg">
          <p className="mb-4 text-xs font-semibold uppercase tracking-[0.24em] text-brand-300">
            Technical intelligence workspace
          </p>
          <h1 className="text-4xl font-semibold leading-tight text-white">
            Your models. Your keys. Your workspace.
          </h1>
          <p className="mt-5 text-base leading-7 text-slate-400">
            Telvyn is a multi-tenant AI workspace with encrypted BYOK credentials, streaming
            answers, durable conversations, and an honest audit trail. Bring a local Ollama model
            or a provider key — nothing is shared with other tenants.
          </p>
          <ul className="mt-8 space-y-3 text-sm text-slate-300">
            {[
              "AES-256-GCM envelope encryption for provider keys",
              "Per-organization data isolation and role checks",
              "Provider-reported usage, with estimated values labelled",
              "Opaque sessions, CSRF protection, and request IDs",
            ].map((item) => (
              <li key={item} className="flex items-start gap-3">
                <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-brand-400" />
                {item}
              </li>
            ))}
          </ul>
        </div>
        <p className="text-xs text-slate-500">
          Self-hosted by default. No analytics, no third-party auth dependency.
        </p>
      </section>

      <section className="flex flex-col justify-center px-5 py-12 sm:px-12">
        <div className="mx-auto w-full max-w-md">
          <div className="mb-8 lg:hidden">
            <Logo />
          </div>
          <div className="mb-7 flex rounded-xl border border-ink-700 bg-ink-900/60 p-1" role="tablist">
            {(["login", "register"] as Mode[]).map((item) => (
              <button
                key={item}
                role="tab"
                aria-selected={mode === item}
                onClick={() => switchMode(item)}
                className={`flex-1 rounded-lg px-4 py-2 text-sm font-medium transition ${
                  mode === item ? "bg-ink-700 text-white" : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {item === "login" ? "Sign in" : "Create account"}
              </button>
            ))}
          </div>

          <h2 className="text-2xl font-semibold text-white">
            {mode === "login" ? "Welcome back" : "Create your workspace"}
          </h2>
          <p className="mt-2 text-sm text-slate-400">
            {mode === "login"
              ? "Use the account for this Telvyn instance."
              : "You get an organization, an owner role, and a General workspace."}
          </p>

          <form onSubmit={submit} className="mt-7 space-y-4">
            {mode === "register" && (
              <>
                <div>
                  <label className="label" htmlFor="name">
                    Your name
                  </label>
                  <input
                    id="name"
                    className="input"
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    autoComplete="name"
                    required
                    maxLength={120}
                  />
                </div>
                <div>
                  <label className="label" htmlFor="org">
                    Organization <span className="font-normal text-slate-500">(optional)</span>
                  </label>
                  <input
                    id="org"
                    className="input"
                    value={orgName}
                    onChange={(event) => setOrgName(event.target.value)}
                    placeholder="Acme Engineering"
                    maxLength={120}
                  />
                </div>
              </>
            )}
            <div>
              <label className="label" htmlFor="email">
                Email
              </label>
              <input
                id="email"
                type="email"
                className="input"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                autoComplete="email"
                required
              />
            </div>
            <div>
              <label className="label" htmlFor="password">
                Password
              </label>
              <input
                id="password"
                type="password"
                className="input"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                minLength={mode === "register" ? 10 : 1}
                required
              />
              {mode === "register" && (
                <p className="mt-1.5 text-xs text-slate-500">
                  At least 10 characters and two character types.
                </p>
              )}
            </div>

            {error && (
              <div role="alert" className="rounded-lg border border-red-500/40 bg-red-500/10 px-3.5 py-3 text-sm text-red-200">
                <p>{error}</p>
                {requestId && <p className="mt-1 font-mono text-[11px] text-red-300/70">Request {requestId}</p>}
              </div>
            )}

            <button type="submit" className="btn btn-primary w-full py-2.5" disabled={submitting}>
              {submitting
                ? mode === "login"
                  ? "Signing in…"
                  : "Creating…"
                : mode === "login"
                  ? "Sign in"
                  : "Create account"}
            </button>
          </form>

          <p className="mt-6 text-xs leading-5 text-slate-500">
            This is a self-hosted instance. Provider keys are encrypted at rest and never returned
            by the API. Access is limited to members of your organization.
          </p>
        </div>
      </section>
    </main>
  );
}
