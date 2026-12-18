"use client";

import { motion } from "framer-motion";
import {
  ArrowRight,
  ArrowUpRight,
  Bot,
  Building2,
  Database,
  FileSearch,
  FileText,
  Gauge,
  KeyRound,
  Layers,
  LockKeyhole,
  MessagesSquare,
  Network,
  ScrollText,
  Server,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Logo } from "@/components/Logo";
import { AnimatedCounter, FadeUp, GlowCard, PulseDot, Stagger, StaggerItem } from "@/components/premium";

const PROVIDERS = [
  "OpenAI", "Anthropic", "Google Gemini", "Azure OpenAI", "AWS Bedrock", "Cohere",
  "Groq", "Mistral", "DeepSeek", "xAI", "Together", "Fireworks", "Cerebras",
  "SambaNova", "Ollama", "LM Studio", "llama.cpp", "Hugging Face", "Replicate",
  "custom endpoints",
];

const STATS = [
  { to: 27, suffix: "", label: "provider integrations, one vault" },
  { to: 7, suffix: "", label: "BYOK embedding ecosystems" },
  { to: 100, suffix: "%", label: "of API keys stay yours" },
  { to: 0, suffix: "", label: "trackers, ads, or shared keys" },
];

function AmbientBackground() {
  return (
    <div aria-hidden className="pointer-events-none fixed inset-0 -z-10 overflow-hidden">
      <div className="bg-grid mask-fade-b absolute inset-0 opacity-70" />
      <div className="animate-aurora absolute -top-40 left-1/2 h-[34rem] w-[54rem] -translate-x-1/2 rounded-full bg-brand-500/16 blur-[120px]" />
      <div
        className="animate-aurora absolute -left-40 top-1/3 h-[26rem] w-[26rem] rounded-full bg-accent-500/12 blur-[110px]"
        style={{ animationDelay: "-6s" }}
      />
      <div
        className="animate-aurora absolute -right-40 top-2/3 h-[24rem] w-[24rem] rounded-full bg-brand-400/10 blur-[110px]"
        style={{ animationDelay: "-11s" }}
      />
    </div>
  );
}

function LandingNav() {
  return (
    <motion.header
      initial={{ opacity: 0, y: -14 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.6, ease: [0.22, 1, 0.36, 1] }}
      className="fixed inset-x-0 top-0 z-40 border-b border-white/[0.06] bg-ink-950/60 backdrop-blur-xl"
    >
      <div className="mx-auto flex h-16 max-w-6xl items-center gap-4 px-4 sm:px-6">
        <Link href="/" aria-label="Telvyn home">
          <Logo />
        </Link>
        <nav className="mx-auto hidden items-center gap-7 text-sm text-zinc-400 md:flex" aria-label="Sections">
          <a href="#platform" className="transition hover:text-white">Platform</a>
          <a href="#providers" className="transition hover:text-white">Providers</a>
          <a href="#security" className="transition hover:text-white">Security</a>
          <a href="#roadmap" className="transition hover:text-white">Roadmap</a>
        </nav>
        <div className="ml-auto flex items-center gap-2 md:ml-0">
          <Link href="/login" className="btn px-3.5 py-1.5 text-sm">Sign in</Link>
          <Link href="/login" className="btn btn-primary group px-3.5 py-1.5 text-sm">
            Get started
            <ArrowRight size={15} className="transition-transform duration-300 group-hover:translate-x-0.5" />
          </Link>
        </div>
      </div>
    </motion.header>
  );
}

function HeroMock() {
  return (
    <motion.div
      initial={{ opacity: 0, y: 40, scale: 0.97 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      transition={{ duration: 0.9, delay: 0.35, ease: [0.22, 1, 0.36, 1] }}
      className="relative mx-auto mt-16 max-w-4xl"
    >
      <div aria-hidden className="absolute -inset-8 rounded-[2.5rem] bg-gradient-to-b from-brand-400/15 via-accent-500/10 to-transparent blur-2xl" />
      <div className="surface relative overflow-hidden text-left shadow-card">
        <div className="flex items-center gap-3 border-b border-white/[0.07] px-4 py-3">
          <div className="flex gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-white/15" />
            <span className="h-2.5 w-2.5 rounded-full bg-white/15" />
            <span className="h-2.5 w-2.5 rounded-full bg-brand-400/70" />
          </div>
          <span className="mx-auto rounded-full border border-white/[0.08] bg-white/[0.03] px-3 py-1 font-mono text-[11px] text-zinc-500">
            app.telvyn.chat
          </span>
          <span className="chip hidden sm:inline-flex"><PulseDot /> streaming</span>
        </div>
        <div className="grid sm:grid-cols-[180px_1fr]">
          <div className="hidden border-r border-white/[0.07] p-3 sm:block">
            <div className="mb-3 rounded-lg bg-white/[0.06] px-2.5 py-2 text-xs font-medium text-white">Deploy checklist</div>
            {["Provider keys", "RAG runbook", "Architecture Q&A"].map((title) => (
              <div key={title} className="rounded-lg px-2.5 py-2 text-xs text-zinc-500 transition hover:bg-white/[0.04] hover:text-zinc-300">
                {title}
              </div>
            ))}
          </div>
          <div className="space-y-4 p-5">
            <div className="ml-auto w-fit max-w-[80%] rounded-2xl rounded-br-md bg-white/[0.07] px-4 py-2.5 text-sm text-zinc-100">
              How do I rotate provider keys safely?
            </div>
            <div className="w-fit max-w-[88%] rounded-2xl rounded-bl-md border border-white/[0.08] bg-white/[0.03] px-4 py-3 text-sm leading-6 text-zinc-300">
              Validate the new key first, save it, then delete the old one — validation happens
              before anything is stored, so a bad key never replaces a working one.
              <span className="animate-caret ml-1 inline-block h-4 w-[7px] translate-y-0.5 bg-brand-400" />
            </div>
            <div className="flex w-fit max-w-[88%] items-start gap-2.5 rounded-xl border border-brand-400/25 bg-brand-400/[0.06] px-3.5 py-2.5">
              <FileText size={15} className="mt-0.5 shrink-0 text-brand-300" />
              <p className="text-xs leading-5 text-zinc-300">
                <span className="font-medium text-white">keys-runbook.md</span>
                <span className="text-zinc-500"> — Rotation → Validate before save</span>
              </p>
            </div>
          </div>
        </div>
      </div>

      <motion.div
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ delay: 0.9, duration: 0.6 }}
        className="glass animate-float absolute -right-3 -top-5 hidden items-center gap-2 rounded-full px-3.5 py-2 text-xs font-medium text-zinc-100 sm:flex"
      >
        <LockKeyhole size={14} className="text-brand-300" /> AES-256-GCM vault
      </motion.div>
      <motion.div
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ delay: 1.05, duration: 0.6 }}
        className="glass animate-float absolute -left-3 bottom-10 hidden items-center gap-2 rounded-full px-3.5 py-2 text-xs font-medium text-zinc-100 sm:flex"
        style={{ animationDelay: "-3s" }}
      >
        <Database size={14} className="text-accent-300" /> pgvector · hybrid RAG
      </motion.div>
      <motion.div
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ delay: 1.2, duration: 0.6 }}
        className="glass animate-float absolute -bottom-5 right-10 hidden items-center gap-2 rounded-full px-3.5 py-2 text-xs font-medium text-zinc-100 sm:flex"
        style={{ animationDelay: "-1.5s" }}
      >
        <Layers size={14} className="text-brand-300" /> 27 providers · BYOK
      </motion.div>
    </motion.div>
  );
}

const PLATFORM_STEPS = [
  {
    number: "01",
    icon: KeyRound,
    title: "Connect any model",
    description:
      "Bring your own keys for 27 providers — cloud APIs, Azure, Bedrock, or a local Ollama/LM Studio server. Keys are validated live, encrypted with AES-256-GCM, and never leave your tenant boundary.",
    visual: (
      <div className="flex flex-wrap gap-2">
        {["OpenAI", "Anthropic", "Bedrock", "Ollama", "Cohere", "+22 more"].map((name) => (
          <span key={name} className="chip font-mono text-[11px]">{name}</span>
        ))}
      </div>
    ),
  },
  {
    number: "02",
    icon: MessagesSquare,
    title: "Chat that streams and remembers",
    description:
      "Server-sent streaming with cancellation, durable history, and honest usage: provider-reported tokens when available, labelled estimates otherwise. Failed turns are discarded, never half-saved.",
    visual: (
      <div className="space-y-2 text-xs">
        <p className="text-zinc-400">“Compare BGE vs voyage-3 for reranking…”</p>
        <p className="chip font-mono text-[11px]"><Gauge size={12} className="text-brand-300" /> 1,240 in · 318 out · reported</p>
      </div>
    ),
  },
  {
    number: "03",
    icon: FileSearch,
    title: "Ground answers in your docs",
    description:
      "Upload PDFs, DOCX, HTML, or code. Content is scanned for secrets, chunked by structure, embedded locally, and retrieved with hybrid vector + full-text search. Every claim carries a citation card.",
    visual: (
      <div className="flex items-start gap-2.5 rounded-xl border border-brand-400/25 bg-brand-400/[0.06] px-3.5 py-2.5 text-xs text-zinc-300">
        <FileText size={15} className="mt-0.5 shrink-0 text-brand-300" />
        <p><span className="font-medium text-white">runbook.md</span> <span className="text-zinc-500">— Migrations → pgvector extension</span></p>
      </div>
    ),
  },
  {
    number: "04",
    icon: ShieldCheck,
    title: "Control, audit, repeat",
    description:
      "Organizations, workspaces, and roles bound every query. Authentication, provider, and document actions land in an audit log — with request IDs and secret redaction end to end.",
    visual: (
      <p className="font-mono text-[11px] leading-5 text-zinc-500">
        <span className="text-brand-300">provider.create</span> · org acme · key ****cret
        <br />
        <span className="text-accent-300">document.indexed</span> · 42 chunks · 0 redactions
      </p>
    ),
  },
];

const SECURITY_CARDS = [
  {
    icon: LockKeyhole,
    title: "Envelope encryption",
    text: "Per-secret data keys wrapped by your master key, bound to tenant + provider as authenticated data.",
  },
  {
    icon: Building2,
    title: "Tenant isolation",
    text: "Every row carries org_id; queries are scoped before authorization, with cross-tenant denial tests.",
  },
  {
    icon: ScrollText,
    title: "Audit trail",
    text: "Auth, workspace, provider, and document events — recorded with actors and request IDs, never secrets.",
  },
  {
    icon: ShieldAlert,
    title: "SSRF guard",
    text: "Provider and ingestion URLs are validated against private/metadata destinations, redirect by redirect.",
  },
  {
    icon: Gauge,
    title: "Honest telemetry",
    text: "Provider-reported token usage wherever the API offers it; estimates are always labelled estimated.",
  },
  {
    icon: Server,
    title: "Self-hosted by default",
    text: "Docker Compose with Postgres, Redis, SeaweedFS, and SearXNG — or one command to Fly.io. Zero paid services required.",
  },
];

export default function HomePage() {
  const router = useRouter();
  const [checkingSession, setCheckingSession] = useState(true);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        await api.me();
        if (!cancelled) router.replace("/chat");
      } catch {
        if (!cancelled) setCheckingSession(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [router]);

  if (checkingSession) {
    return (
      <main className="flex min-h-dvh flex-col items-center justify-center gap-4">
        <AmbientBackground />
        <motion.div animate={{ scale: [1, 1.06, 1] }} transition={{ duration: 1.6, repeat: Infinity, ease: "easeInOut" }}>
          <Logo />
        </motion.div>
        <p className="text-sm text-zinc-500">Opening Telvyn…</p>
      </main>
    );
  }

  return (
    <div className="relative min-h-dvh overflow-x-clip">
      <AmbientBackground />
      <LandingNav />

      <main>
        {/* ---------- Hero ---------- */}
        <section className="mx-auto max-w-6xl px-4 pb-24 pt-36 text-center sm:px-6 sm:pt-44">
          <motion.div
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.6, ease: [0.22, 1, 0.36, 1] }}
            className="mb-7 inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/[0.04] py-1.5 pl-2 pr-3.5 text-xs font-medium text-zinc-300 backdrop-blur"
          >
            <span className="flex items-center gap-1 rounded-full bg-brand-400/15 px-2 py-0.5 text-brand-300">
              <Sparkles size={12} /> New
            </span>
            Self-hosted AI workspace · BYOK · Open source
            <PulseDot />
          </motion.div>

          <motion.h1
            initial={{ opacity: 0, y: 24, filter: "blur(8px)" }}
            animate={{ opacity: 1, y: 0, filter: "blur(0px)" }}
            transition={{ duration: 0.8, delay: 0.08, ease: [0.22, 1, 0.36, 1] }}
            className="mx-auto max-w-4xl text-[2.75rem] font-semibold leading-[1.04] tracking-tight text-white sm:text-6xl lg:text-7xl"
          >
            Your models. Your keys.
            <br />
            <span className="text-gradient font-serif font-normal italic tracking-normal">Your workspace.</span>
          </motion.h1>

          <motion.p
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.7, delay: 0.2, ease: [0.22, 1, 0.36, 1] }}
            className="mx-auto mt-6 max-w-2xl text-base leading-7 text-zinc-400 sm:text-lg sm:leading-8"
          >
            A multi-tenant AI workspace where every provider key belongs to you — encrypted,
            audited, and never shared. Stream answers from 27 providers, ground them in your own
            documents, and self-host the whole stack for free.
          </motion.p>

          <motion.div
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.7, delay: 0.3, ease: [0.22, 1, 0.36, 1] }}
            className="mt-9 flex flex-col items-center justify-center gap-3 sm:flex-row"
          >
            <Link href="/login" className="btn btn-primary group w-full px-6 py-3 text-[15px] sm:w-auto">
              Start building free
              <ArrowRight size={17} className="transition-transform duration-300 group-hover:translate-x-1" />
            </Link>
            <a href="#platform" className="btn w-full px-6 py-3 text-[15px] sm:w-auto">
              Explore the platform
            </a>
          </motion.div>

          <motion.ul
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={{ duration: 0.8, delay: 0.45 }}
            className="mt-7 flex flex-wrap items-center justify-center gap-x-6 gap-y-2 text-[13px] text-zinc-500"
          >
            {["No shared API key", "No telemetry", "Compose up in minutes"].map((item) => (
              <li key={item} className="flex items-center gap-1.5">
                <ShieldCheck size={14} className="text-brand-400" /> {item}
              </li>
            ))}
          </motion.ul>

          <HeroMock />
        </section>

        {/* ---------- Provider marquee ---------- */}
        <section id="providers" className="border-y border-white/[0.06] py-10">
          <FadeUp>
            <p className="mb-6 text-center text-xs font-semibold uppercase tracking-[0.24em] text-zinc-500">
              Connect the providers you already use
            </p>
          </FadeUp>
          <div className="mask-fade-x overflow-hidden">
            <div className="animate-marquee flex w-max items-center gap-10 pr-10 hover:[animation-play-state:paused]">
              {[...PROVIDERS, ...PROVIDERS].map((name, index) => (
                <span key={`${name}-${index}`} className="flex items-center gap-10 whitespace-nowrap text-sm font-medium text-zinc-500 transition hover:text-zinc-200">
                  {name}
                  <span className="h-1 w-1 rounded-full bg-brand-400/60" aria-hidden />
                </span>
              ))}
            </div>
          </div>
        </section>

        {/* ---------- Stats ---------- */}
        <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6">
          <Stagger className="grid grid-cols-2 gap-x-6 gap-y-10 text-center lg:grid-cols-4">
            {STATS.map((stat) => (
              <StaggerItem key={stat.label}>
                <AnimatedCounter
                  to={stat.to}
                  suffix={stat.suffix}
                  className="text-gradient text-4xl font-semibold tracking-tight sm:text-5xl"
                />
                <p className="mx-auto mt-2 max-w-[12rem] text-sm leading-5 text-zinc-500">{stat.label}</p>
              </StaggerItem>
            ))}
          </Stagger>
        </section>

        {/* ---------- Numbered platform ---------- */}
        <section id="platform" className="mx-auto max-w-6xl scroll-mt-24 px-4 pb-24 sm:px-6">
          <FadeUp className="mb-14 max-w-2xl">
            <p className="mb-3 text-xs font-semibold uppercase tracking-[0.24em] text-brand-300">The platform</p>
            <h2 className="text-3xl font-semibold tracking-tight text-white sm:text-4xl">
              Everything in one <span className="text-gradient font-serif font-normal italic">focused</span> workspace.
            </h2>
          </FadeUp>
          <div>
            {PLATFORM_STEPS.map((step) => {
              const Icon = step.icon;
              return (
                <FadeUp key={step.number} className="grid gap-6 border-t border-white/[0.08] py-10 md:grid-cols-[120px_1fr_1fr] md:gap-10">
                  <div className="flex items-start gap-3">
                    <span className="font-mono text-sm text-brand-300">{step.number}</span>
                    <span className="rounded-xl border border-white/10 bg-white/[0.04] p-2 text-brand-300">
                      <Icon size={18} />
                    </span>
                  </div>
                  <div>
                    <h3 className="text-xl font-semibold text-white">{step.title}</h3>
                    <p className="mt-2 max-w-lg text-sm leading-6 text-zinc-400">{step.description}</p>
                  </div>
                  <GlowCard className="h-fit p-4">{step.visual}</GlowCard>
                </FadeUp>
              );
            })}
          </div>
        </section>

        {/* ---------- Security bento ---------- */}
        <section id="security" className="mx-auto max-w-6xl scroll-mt-24 px-4 pb-24 sm:px-6">
          <FadeUp className="mb-12 max-w-2xl">
            <p className="mb-3 text-xs font-semibold uppercase tracking-[0.24em] text-brand-300">Security model</p>
            <h2 className="text-3xl font-semibold tracking-tight text-white sm:text-4xl">
              Serious engineering, <span className="text-gradient font-serif font-normal italic">quietly</span> underneath.
            </h2>
          </FadeUp>
          <Stagger className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {SECURITY_CARDS.map((card) => {
              const Icon = card.icon;
              return (
                <StaggerItem key={card.title}>
                  <GlowCard className="h-full p-6">
                    <div className="mb-4 inline-flex rounded-xl border border-white/10 bg-white/[0.05] p-2.5 text-brand-300 transition-transform duration-300 group-hover:scale-110">
                      <Icon size={20} />
                    </div>
                    <h3 className="font-semibold text-white">{card.title}</h3>
                    <p className="mt-2 text-sm leading-6 text-zinc-400">{card.text}</p>
                  </GlowCard>
                </StaggerItem>
              );
            })}
          </Stagger>
        </section>

        {/* ---------- Roadmap ---------- */}
        <section id="roadmap" className="mx-auto max-w-6xl scroll-mt-24 px-4 pb-24 sm:px-6">
          <Stagger className="grid gap-4 md:grid-cols-2">
            <StaggerItem>
              <GlowCard className="h-full p-6" glow="rgba(155,140,255,0.16)">
                <div className="flex items-center justify-between">
                  <span className="rounded-xl border border-white/10 bg-white/[0.05] p-2.5 text-accent-300"><Bot size={20} /></span>
                  <span className="chip border-amber-400/30 text-amber-300">In progress</span>
                </div>
                <h3 className="mt-4 font-semibold text-white">Guarded agent runtime</h3>
                <p className="mt-2 text-sm leading-6 text-zinc-400">
                  Permissioned tools, human approvals for writes, run budgets, and a replayable run inspector — autonomy with a paper trail.
                </p>
              </GlowCard>
            </StaggerItem>
            <StaggerItem>
              <GlowCard className="h-full p-6" glow="rgba(155,140,255,0.16)">
                <div className="flex items-center justify-between">
                  <span className="rounded-xl border border-white/10 bg-white/[0.05] p-2.5 text-accent-300"><Network size={20} /></span>
                  <span className="chip border-amber-400/30 text-amber-300">In progress</span>
                </div>
                <h3 className="mt-4 font-semibold text-white">Graph RAG</h3>
                <p className="mt-2 text-sm leading-6 text-zinc-400">
                  Entity extraction into Neo4j Community for multi-hop questions — shipped only when evaluation proves it beats hybrid retrieval.
                </p>
              </GlowCard>
            </StaggerItem>
          </Stagger>
        </section>

        {/* ---------- Final CTA ---------- */}
        <section className="relative overflow-hidden border-t border-white/[0.06] py-28">
          <div aria-hidden className="animate-aurora absolute left-1/2 top-1/2 h-[22rem] w-[44rem] -translate-x-1/2 -translate-y-1/2 rounded-full bg-brand-500/12 blur-[110px]" />
          <FadeUp className="relative mx-auto max-w-3xl px-4 text-center sm:px-6">
            <h2 className="text-4xl font-semibold tracking-tight text-white sm:text-5xl">
              Bring your own keys.
              <br />
              <span className="text-gradient font-serif font-normal italic">Keep your data.</span>
            </h2>
            <p className="mx-auto mt-5 max-w-xl text-base leading-7 text-zinc-400">
              Create your workspace in under a minute. No credit card, no shared key, no telemetry — just your models, encrypted.
            </p>
            <div className="mt-9 flex flex-col items-center justify-center gap-3 sm:flex-row">
              <Link href="/login" className="btn btn-primary group px-6 py-3 text-[15px]">
                Create your workspace
                <ArrowRight size={17} className="transition-transform duration-300 group-hover:translate-x-1" />
              </Link>
              <a
                href="https://github.com/crastatelvin/Telvyn-Hybrid-AI"
                target="_blank"
                rel="noreferrer"
                className="btn group px-6 py-3 text-[15px]"
              >
                View on GitHub
                <ArrowUpRight size={16} className="transition-transform duration-300 group-hover:-translate-y-0.5 group-hover:translate-x-0.5" />
              </a>
            </div>
          </FadeUp>
        </section>
      </main>

      <footer className="border-t border-white/[0.06] py-10">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-4 px-4 sm:px-6">
          <Logo />
          <p className="text-xs text-zinc-600">Self-hosted by default · MIT · Built by Telvin Crasta</p>
          <div className="ml-auto flex items-center gap-5 text-sm text-zinc-500">
            <a href="#platform" className="transition hover:text-white">Platform</a>
            <a href="#security" className="transition hover:text-white">Security</a>
            <Link href="/login" className="transition hover:text-white">Sign in</Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
