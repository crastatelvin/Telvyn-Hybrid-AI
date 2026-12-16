"use client";

import { useEffect, useRef, useState } from "react";
import type { ChatMessage } from "@/lib/types";
import { Markdown } from "@/components/Markdown";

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
      {copied ? "Copied" : "Copy"}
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
          <h1 className="text-3xl font-semibold tracking-tight text-white">What are you working on?</h1>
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
            <button
              key={prompt}
              onClick={() => onStarter(prompt)}
              className="surface p-4 text-left text-sm leading-6 text-slate-300 transition hover:border-brand-500/50 hover:text-white"
            >
              {prompt}
            </button>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto w-full max-w-chat flex-1 px-4 py-6 sm:px-6">
      <div className="space-y-7">
        {messages.map((message) => {
          const isUser = message.role === "user";
          const isPending = message.role === "assistant" && !message.content && streaming;
          return (
            <article key={message.id} className="group animate-rise">
              <div className="mb-2 flex items-center gap-2">
                <span
                  className={`flex h-7 w-7 items-center justify-center rounded-lg text-[11px] font-semibold ${
                    isUser
                      ? "bg-ink-700 text-slate-200"
                      : "bg-brand-500/15 text-brand-300 ring-1 ring-brand-500/30"
                  }`}
                  aria-hidden
                >
                  {isUser ? "You" : "T"}
                </span>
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
                    <div className="flex items-center gap-2 text-sm text-slate-400" aria-live="polite">
                      <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-brand-400" />
                      Waiting for the first token…
                    </div>
                  ) : (
                    <Markdown content={message.content} />
                  )}
                  {usageLabel(message) && (
                    <p className="mt-2 text-[11px] text-slate-600">{usageLabel(message)}</p>
                  )}
                  {message.citations && message.citations.length > 0 && (
                    <div className="mt-3 rounded-lg border border-ink-700 bg-ink-900/60 p-3 text-xs text-slate-400">
                      {message.citations.length} source(s) attached
                    </div>
                  )}
                </div>
              )}
            </article>
          );
        })}
        <div ref={bottomRef} />
      </div>
    </div>
  );
}
