"use client";

import { AnimatePresence, motion } from "framer-motion";
import { Building2, Check, Eye, EyeOff, Loader2, Lock, Mail, ShieldCheck, User } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, ApiError } from "@/lib/api";
import { Logo } from "@/components/Logo";
import { FadeUp, Stagger, StaggerItem } from "@/components/premium";

type Mode = "login" | "register";

const HIGHLIGHTS = [
  "AES-256-GCM envelope encryption for provider keys",
  "Per-organization data isolation and role checks",
  "Provider-reported usage, with estimates labelled",
  "Opaque sessions, CSRF protection, and request IDs",
];

function IconInput({
  id,
  icon: Icon,
  trailing,
  ...props
}: {
  id: string;
  icon: typeof Mail;
  trailing?: React.ReactNode;
} & React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <div className="group relative">
      <Icon
        size={16}
        className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-zinc-500 transition-colors duration-200 group-focus-within:text-brand-300"
      />
      <input id={id} {...props} className="input pl-10" />
      {trailing}
    </div>
  );
}

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<Mode>("login");
  const [name, setName] = useState("");
  const [orgName, setOrgName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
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
    <main className="relative grid min-h-dvh lg:grid-cols-[1.05fr_1fr]">
      {/* Ambient backdrop */}
      <div aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden">
        <div className="bg-grid mask-fade-b absolute inset-0 opacity-60 lg:opacity-40" />
        <div className="animate-aurora absolute -top-32 right-0 h-[24rem] w-[32rem] rounded-full bg-brand-500/12 blur-[110px]" />
        <div
          className="animate-aurora absolute bottom-0 left-1/4 h-[20rem] w-[28rem] rounded-full bg-accent-500/10 blur-[110px]"
          style={{ animationDelay: "-7s" }}
        />
      </div>

      <section className="relative hidden flex-col justify-between p-12 lg:flex">
        <FadeUp>
          <Logo />
        </FadeUp>
        <div className="max-w-lg">
          <FadeUp delay={0.1}>
            <p className="mb-4 text-xs font-semibold uppercase tracking-[0.24em] text-brand-300">
              Technical intelligence workspace
            </p>
            <h1 className="text-[2.6rem] font-semibold leading-[1.08] tracking-tight text-white">
              Your models. Your keys.
              <br />
              <span className="text-gradient font-serif font-normal italic">Your workspace.</span>
            </h1>
            <p className="mt-5 text-base leading-7 text-zinc-400">
              Telvyn is a multi-tenant AI workspace with encrypted BYOK credentials, streaming
              answers, durable conversations, and an honest audit trail. Bring a local Ollama model
              or a provider key — nothing is shared with other tenants.
            </p>
          </FadeUp>
          <Stagger className="mt-8 space-y-3" delay={0.15}>
            {HIGHLIGHTS.map((item) => (
              <StaggerItem key={item}>
                <span className="flex items-start gap-3 text-sm text-zinc-300">
                  <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-brand-400/40 bg-brand-400/10 text-brand-300">
                    <Check size={12} />
                  </span>
                  {item}
                </span>
              </StaggerItem>
            ))}
          </Stagger>
        </div>
        <FadeUp delay={0.3} className="flex flex-wrap items-center gap-2">
          {["OpenAI", "Anthropic", "Bedrock", "Ollama", "27 providers"].map((name) => (
            <span key={name} className="chip font-mono text-[11px] text-zinc-400">{name}</span>
          ))}
        </FadeUp>
      </section>

      <section className="relative flex flex-col justify-center px-5 py-12 sm:px-12">
        <motion.div
          initial={{ opacity: 0, y: 24, filter: "blur(6px)" }}
          animate={{ opacity: 1, y: 0, filter: "blur(0px)" }}
          transition={{ duration: 0.7, ease: [0.22, 1, 0.36, 1] }}
          className="surface mx-auto w-full max-w-md p-7 shadow-card sm:p-9"
        >
          <div className="mb-7 lg:hidden">
            <Logo />
          </div>

          <div className="mb-7 flex rounded-full border border-white/10 bg-white/[0.03] p-1" role="tablist" aria-label="Account mode">
            {(["login", "register"] as Mode[]).map((item) => {
              const active = mode === item;
              return (
                <button
                  key={item}
                  role="tab"
                  aria-selected={active}
                  onClick={() => switchMode(item)}
                  className={`relative flex-1 rounded-full px-4 py-2 text-sm font-medium transition-colors duration-200 ${
                    active ? "text-black" : "text-zinc-400 hover:text-white"
                  }`}
                >
                  {active && (
                    <motion.span
                      layoutId="auth-mode-pill"
                      className="absolute inset-0 rounded-full bg-white shadow-[0_4px_20px_rgba(255,255,255,0.25)]"
                      transition={{ type: "spring", stiffness: 420, damping: 34 }}
                    />
                  )}
                  <span className="relative z-10">{item === "login" ? "Sign in" : "Create account"}</span>
                </button>
              );
            })}
          </div>

          <h2 className="text-2xl font-semibold tracking-tight text-white">
            {mode === "login" ? "Welcome back" : "Create your workspace"}
          </h2>
          <p className="mt-2 text-sm leading-6 text-zinc-400">
            {mode === "login"
              ? "Use the account for this Telvyn instance."
              : "You get an organization, an owner role, and a General workspace."}
          </p>

          <form onSubmit={submit} className="mt-7 space-y-4">
            <AnimatePresence initial={false}>
              {mode === "register" && (
                <motion.div
                  key="register-fields"
                  initial={{ opacity: 0, height: 0, marginBottom: 0 }}
                  animate={{ opacity: 1, height: "auto", marginBottom: 16 }}
                  exit={{ opacity: 0, height: 0, marginBottom: 0 }}
                  transition={{ duration: 0.35, ease: [0.22, 1, 0.36, 1] }}
                  className="space-y-4 overflow-hidden"
                >
                  <div>
                    <label className="label" htmlFor="name">Your name</label>
                    <IconInput
                      id="name" icon={User} value={name} onChange={(e) => setName(e.target.value)}
                      autoComplete="name" required={mode === "register"} maxLength={120} placeholder="Ada Lovelace"
                    />
                  </div>
                  <div>
                    <label className="label" htmlFor="org">
                      Organization <span className="font-normal text-zinc-500">(optional)</span>
                    </label>
                    <IconInput
                      id="org" icon={Building2} value={orgName} onChange={(e) => setOrgName(e.target.value)}
                      placeholder="Acme Engineering" maxLength={120}
                    />
                  </div>
                </motion.div>
              )}
            </AnimatePresence>

            <div>
              <label className="label" htmlFor="email">Email</label>
              <IconInput
                id="email" icon={Mail} type="email" value={email} onChange={(e) => setEmail(e.target.value)}
                autoComplete="email" required placeholder="you@company.com"
              />
            </div>
            <div>
              <label className="label" htmlFor="password">Password</label>
              <IconInput
                id="password" icon={Lock} type={showPassword ? "text" : "password"} value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                minLength={mode === "register" ? 10 : 1} required placeholder="••••••••••"
                trailing={
                  <button
                    type="button"
                    aria-label={showPassword ? "Hide password" : "Show password"}
                    onClick={() => setShowPassword((value) => !value)}
                    className="absolute right-3 top-1/2 -translate-y-1/2 text-zinc-500 transition hover:text-white"
                  >
                    {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                  </button>
                }
              />
              {mode === "register" && (
                <p className="mt-1.5 text-xs text-zinc-500">At least 10 characters and two character types.</p>
              )}
            </div>

            <AnimatePresence>
              {error && (
                <motion.div
                  key={`${error}-${requestId ?? ""}`}
                  role="alert"
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1, x: [0, -9, 9, -5, 5, 0] }}
                  exit={{ opacity: 0 }}
                  transition={{ duration: 0.4 }}
                  className="rounded-xl border border-red-400/30 bg-red-500/10 px-3.5 py-3 text-sm text-red-200"
                >
                  <p>{error}</p>
                  {requestId && <p className="mt-1 font-mono text-[11px] text-red-300/70">Request {requestId}</p>}
                </motion.div>
              )}
            </AnimatePresence>

            <motion.button
              type="submit"
              whileTap={{ scale: 0.98 }}
              className="btn btn-primary w-full py-2.5 text-[15px]"
              disabled={submitting}
            >
              {submitting ? (
                <>
                  <Loader2 size={16} className="animate-spin" />
                  {mode === "login" ? "Signing in…" : "Creating…"}
                </>
              ) : mode === "login" ? (
                "Sign in"
              ) : (
                "Create account"
              )}
            </motion.button>
          </form>

          <p className="mt-6 flex items-start gap-2 text-xs leading-5 text-zinc-500">
            <ShieldCheck size={14} className="mt-0.5 shrink-0 text-brand-400" />
            Self-hosted instance. Provider keys are encrypted at rest and never returned by the API.
          </p>
        </motion.div>
      </section>
    </main>
  );
}
