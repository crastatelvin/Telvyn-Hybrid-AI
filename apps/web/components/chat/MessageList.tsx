"use client";

import { motion } from "framer-motion";
import { ArrowUpRight, Bot, Check, Copy, FileText, User } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { ChatMessage, Citation } from "@/lib/types";
import { Markdown } from "@/components/Markdown";
import { TypingDots } from "@/components/premium";

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className="rounded px-2 py-1 text-xs text-slate-500 transition hover:bg-ink-800 hover:text-slate-300"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        } catch {
          setCopied(false);
        }
      }}
    >
      <span className="flex items-center gap-1">
        {copied ? <Check size={12} className="text-brand-300" /> : <Copy size={12} />}
        {copied ? "Copied" : "Copy"}
      </span>
    </button>
  );
}

function usageLabel(message: ChatMessage): string | null {
  const usage = message.usage as
    | { input_tokens?: number | null; output_tokens?: number | null; estimated?: boolean; provider?: string; model?: string }
    | null;
  if (!usage) return null;
  const parts: string[] = [];
  if (usage.provider && usage.model) parts.push(`${usage.provider} · ${usage.model}`);
  if (usage.input_tokens != null || usage.output_tokens != null) {
    parts.push(
      `${usage.input_tokens ?? 0} in / ${usage.output_tokens ?? 0} out tokens${usage.estimated ? " (estimated)" : ""}`,
    );
  }
  return parts.length ? parts.join(" · ") : null;
}

export function CitationList({ citations }: { citations: Citation[] }) {
  if (!citations.length) return null;
  return (
    <div className="mt-3 space-y-2">
      <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-slate-500">Sources</p>
      <ol className="space-y-2">
        {citations.map((citation, index) => (
          <motion.li
            key={citation.chunk_id}
            whileHover={{ x: 4 }}
            transition={{ type: "spring", stiffness: 380, damping: 26 }}
            className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-3.5 text-xs leading-5 text-zinc-400 shadow-card transition-colors duration-300 hover:border-brand-400/40 hover:bg-white/[0.05]"
          >
            <p className="flex items-center gap-2 font-medium text-zinc-100">
              <span className="flex h-5 min-w-5 items-center justify-center rounded-md bg-brand-400/15 px-1 font-mono text-[10px] font-semibold text-brand-300">
                {index + 1}
              </span>
              <FileText size={14} className="shrink-0 text-brand-300" />
              {citation.document_title}
              {citation.heading_path.length > 0 && (
                <span className="font-normal text-slate-500"> — {citation.heading_path.join(" › ")}</span>
              )}
              {citation.page != null && <span className="font-normal text-slate-500"> · page {citation.page}</span>}
            </p>
            <p className="mt-1 line-clamp-3">{citation.snippet}</p>
            {citation.source_uri && (
              <a
                href={citation.source_uri}
                target="_blank"
                rel="noreferrer"
                className="link mt-1 inline-block break-all"
              >
                {citation.source_uri}
              </a>
            )}
          </motion.li>
        ))}
      </ol>
    </div>
  );
}

function Timestamp({ value }: { value: string }) {
  return (
    <span className="text-[11px] text-slate-600">
      {new Date(value).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
    </span>
  );
}

export function MessageList({
  messages,
  streaming,
  onStarter,
}: {
  messages: ChatMessage[];
  streaming: boolean;
  onStarter: (prompt: string) => void;
}) {
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [messages, streaming]);

  if (!messages.length) {
    return (
      <div className="mx-auto flex w-full max-w-chat flex-1 flex-col justify-center px-5 py-12">
        <div className="mb-8">
          <p className="mb-2 text-xs font-semibold uppercase tracking-[0.22em] text-brand-300">Telvyn workspace</p>
          <h1 className="text-3xl font-semibold tracking-tight text-white">
            What are you <span className="text-gradient font-serif font-normal italic">working on?</span>
          </h1>
          <p className="mt-3 max-w-xl text-sm leading-6 text-slate-400">
            Ask about architecture, operations, security, or code. Answers stream from the provider
            and model you choose. Nothing is measured or claimed unless the provider reports it.
          </p>
        </div>
        <div className="grid gap-3 sm:grid-cols-3">
          {[
            "Explain RAG versus Graph RAG, and when each one is worth the cost.",
            "Draft a production checklist for rotating third-party API keys.",
            "Review a Next.js + FastAPI + Postgres architecture for a multi-tenant AI app.",
          ].map((prompt) => (
            <motion.button
              key={prompt}
              whileHover={{ y: -3 }}
              whileTap={{ scale: 0.98 }}
              onClick={() => onStarter(prompt)}
              className="surface group relative p-4 text-left text-sm leading-6 text-zinc-300 transition-colors duration-300 hover:border-brand-400/40 hover:text-white"
            >
              {prompt}
              <ArrowUpRight
                size={15}
                className="absolute right-3 top-3 text-brand-300 opacity-0 transition-all duration-300 group-hover:translate-x-0.5 group-hover:opacity-100"
              />
            </motion.button>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto w-full max-w-chat flex-1 px-4 py-6 sm:px-6">
      <div className="space-y-7">
        {messages.map((message, index) => {
          const isUser = message.role === "user";
          const isPending = message.role === "assistant" && !message.content && streaming;
          const showCaret =
            streaming && !isUser && index === messages.length - 1 && Boolean(message.content);
          return (
            <motion.article
              key={message.id}
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.35, ease: [0.22, 1, 0.36, 1] }}
              className="group"
            >
              <div className="mb-2 flex items-center gap-2">
                <motion.span
                  initial={{ scale: 0.6, opacity: 0 }}
                  animate={{ scale: 1, opacity: 1 }}
                  transition={{ type: "spring", stiffness: 420, damping: 24 }}
                  className={`flex h-8 w-8 items-center justify-center rounded-xl ${
                    isUser
                      ? "border border-white/10 bg-white/[0.08] text-zinc-200"
                      : "bg-gradient-to-br from-brand-400 to-accent-500 text-black shadow-glow"
                  }`}
                  aria-hidden
                >
                  {isUser ? <User size={15} /> : <Bot size={16} />}
                </motion.span>
                <span className="text-sm font-medium text-slate-300">{isUser ? "You" : "Telvyn"}</span>
                <Timestamp value={message.created_at} />
                {!isUser && message.content && (
                  <span className="ml-auto opacity-0 transition group-hover:opacity-100">
                    <CopyButton text={message.content} />
                  </span>
                )}
              </div>
              {isUser ? (
                <p className="whitespace-pre-wrap pl-9 text-[15px] leading-7 text-slate-200">{message.content}</p>
              ) : (
                <div className="pl-9">
                  {isPending ? (
                    <div className="flex items-center gap-2.5 text-sm" aria-live="polite">
                      <TypingDots />
                      <span className="animate-shimmer bg-gradient-to-r from-zinc-500 via-zinc-200 to-zinc-500 bg-[length:200%_auto] bg-clip-text text-transparent">
                        Waiting for the first token…
                      </span>
                    </div>
                  ) : showCaret ? (
                    <div className="flex items-start gap-1.5">
                      <div className="min-w-0 flex-1">
                        <Markdown content={message.content} />
                      </div>
                      <span className="animate-caret mt-1.5 h-4 w-[7px] shrink-0 rounded-sm bg-brand-400" aria-hidden />
                    </div>
                  ) : (
                    <Markdown content={message.content} />
                  )}
                  {usageLabel(message) && (
                    <p className="mt-2 text-[11px] text-slate-600">{usageLabel(message)}</p>
                  )}
                  {message.citations && message.citations.length > 0 && (
                    <CitationList citations={message.citations} />
                  )}
                </div>
              )}
            </motion.article>
          );
        })}
        <div ref={bottomRef} />
      </div>
    </div>
  );
}
