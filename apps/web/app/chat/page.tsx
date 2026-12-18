"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import { AlertTriangle, ArrowUp, BookOpenText, Menu, Square } from "lucide-react";
import { api, ApiError, streamChat } from "@/lib/api";
import { TypingDots } from "@/components/premium";
import type {
  ChatMessage,
  ConversationSummary,
  MeResponse,
  ProviderOption,
  Workspace,
} from "@/lib/types";
import { Logo } from "@/components/Logo";
import { MessageList } from "@/components/chat/MessageList";
import { Sidebar } from "@/components/chat/Sidebar";

export default function ChatPage() {
  const router = useRouter();
  const [me, setMe] = useState<MeResponse | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspaceId, setWorkspaceId] = useState("");
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversationTitle, setConversationTitle] = useState("New conversation");
  const [providers, setProviders] = useState<ProviderOption[]>([]);
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [useKnowledge, setUseKnowledge] = useState(true);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [errorRequestId, setErrorRequestId] = useState<string | null>(null);
  const [loadingWorkspace, setLoadingWorkspace] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const composerRef = useRef<HTMLTextAreaElement | null>(null);

  const role = me?.orgs[0]?.role ?? "viewer";
  const canWrite = role !== "viewer";

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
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
        if (rows.length) setWorkspaceId(rows[0].id);
        else setBootError("No workspace exists for this account. Ask an admin to create one.");
      } catch (caught) {
        if (caught instanceof ApiError && caught.status === 401) {
          router.replace("/login");
          return;
        }
        if (!cancelled) setBootError(caught instanceof Error ? caught.message : "Could not load the workspace.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [router]);

  useEffect(() => {
    if (!workspaceId) return;
    let cancelled = false;
    setLoadingWorkspace(true);
    setActiveId(null);
    setMessages([]);
    setConversationTitle("New conversation");
    setConversations([]);
    setProviders([]);
    (async () => {
      try {
        const [conversationRows, options] = await Promise.all([
          api.conversations(workspaceId),
          api.providerOptions(workspaceId),
        ]);
        if (cancelled) return;
        setConversations(conversationRows);
        setProviders(options);
        const first = options[0];
        setProvider(first?.provider ?? "");
        setModel(first?.default_model ?? "");
      } catch (caught) {
        if (!cancelled) {
          setError(caught instanceof Error ? caught.message : "Could not load this workspace.");
        }
      } finally {
        if (!cancelled) setLoadingWorkspace(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  const refreshConversations = useCallback(async () => {
    if (!workspaceId) return;
    try {
      setConversations(await api.conversations(workspaceId));
    } catch {
      // A stale sidebar is not worth interrupting the conversation for.
    }
  }, [workspaceId]);

  async function openConversation(id: string) {
    setActiveId(id);
    setSidebarOpen(false);
    setError(null);
    try {
      const detail = await api.conversation(id);
      setActiveId(detail.id);
      setMessages(detail.messages);
      setConversationTitle(detail.title);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not open this conversation.");
    }
  }

  function startNewConversation() {
    setActiveId(null);
    setMessages([]);
    setConversationTitle("New conversation");
    setError(null);
    setErrorRequestId(null);
    setInput("");
    setSidebarOpen(false);
    window.setTimeout(() => composerRef.current?.focus(), 0);
  }

  async function send(contentOverride?: string) {
    const content = (contentOverride ?? input).trim();
    if (!content || sending || !workspaceId || !canWrite) return;
    setError(null);
    setErrorRequestId(null);
    setInput("");

    let conversationId = activeId;
    let createdConversation: ConversationSummary | null = null;
    const controller = new AbortController();
    const localUserId = `local-user-${Date.now()}`;
    const localAssistantId = `local-assistant-${Date.now()}`;
    const now = new Date().toISOString();
    const failure: { message: string | null; requestId: string | null } = {
      message: null,
      requestId: null,
    };

    try {
      if (!conversationId) {
        createdConversation = await api.createConversation(workspaceId);
        conversationId = createdConversation.id;
        setConversations((previous) => [createdConversation as ConversationSummary, ...previous]);
        setActiveId(conversationId);
      }

      setMessages((previous) => [
        ...previous,
        {
          id: localUserId,
          role: "user",
          content,
          citations: null,
          usage: null,
          created_at: now,
        },
        {
          id: localAssistantId,
          role: "assistant",
          content: "",
          citations: null,
          usage: null,
          created_at: now,
        },
      ]);
      setSending(true);
      abortRef.current = controller;

      let assistantText = "";
      await streamChat(
        conversationId,
        { content, provider, model, use_knowledge: useKnowledge },
        (event) => {
          if (event.type === "meta") {
            setConversationTitle(event.title);
            setConversations((previous) =>
              previous.map((conversation) =>
                conversation.id === conversationId ? { ...conversation, title: event.title } : conversation,
              ),
            );
            if (event.citations?.length) {
              setMessages((previous) =>
                previous.map((message) =>
                  message.id === localAssistantId ? { ...message, citations: event.citations } : message,
                ),
              );
            }
          } else if (event.type === "delta") {
            assistantText += event.text;
            setMessages((previous) =>
              previous.map((message) =>
                message.id === localAssistantId ? { ...message, content: assistantText } : message,
              ),
            );
          } else if (event.type === "done") {
            setMessages((previous) =>
              previous.map((message) => (message.id === localAssistantId ? event.message : message)),
            );
          } else if (event.type === "error") {
            failure.message = event.message;
            failure.requestId = event.request_id;
            setError(event.message);
            setErrorRequestId(event.request_id);
          }
        },
        controller.signal,
      );

      if (failure.message) {
        // The server discards the failed turn so a retry does not duplicate the question.
        setMessages((previous) =>
          previous.filter((message) => message.id !== localUserId && message.id !== localAssistantId),
        );
        setInput(content);
        await refreshConversations();
      } else {
        await refreshConversations();
      }
    } catch (caught) {
      if ((caught as Error).name === "AbortError") {
        setMessages((previous) => previous.filter((message) => message.id !== localAssistantId || message.content));
        await refreshConversations();
      } else {
        setError(
          caught instanceof ApiError
            ? caught.message
            : "The message could not be sent. Check your connection and try again.",
        );
        setErrorRequestId(caught instanceof ApiError ? (caught.requestId ?? null) : null);
        setMessages((previous) =>
          previous.filter((message) => message.id !== localAssistantId || message.content),
        );
        let serverSavedQuestion = false;
        if (conversationId) {
          try {
            const detail = await api.conversation(conversationId);
            setMessages(detail.messages);
            setConversationTitle(detail.title);
            const last = detail.messages[detail.messages.length - 1];
            serverSavedQuestion = last?.role === "user" && last.content === content;
          } catch {
            // Keep the optimistic state when the resync also fails.
          }
        }
        if (!serverSavedQuestion) setInput(content);
        await refreshConversations();
      }
    } finally {
      setSending(false);
      abortRef.current = null;
    }
  }

  function stop() {
    abortRef.current?.abort();
  }

  function changeProvider(nextProvider: string) {
    setProvider(nextProvider);
    const option = providers.find((item) => item.provider === nextProvider);
    setModel(option?.default_model ?? "");
  }

  async function createWorkspace(name: string) {
    try {
      const workspace = await api.createWorkspace(name);
      setWorkspaces((previous) => [...previous, workspace]);
      setWorkspaceId(workspace.id);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not create the workspace.");
    }
  }

  async function deleteConversation(id: string) {
    if (!window.confirm("Delete this conversation? This cannot be undone.")) return;
    try {
      await api.deleteConversation(id);
      setConversations((previous) => previous.filter((conversation) => conversation.id !== id));
      if (activeId === id) startNewConversation();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not delete the conversation.");
    }
  }

  async function signOut() {
    try {
      await api.logout();
    } catch {
      // Clearing local navigation is still the right outcome.
    }
    router.replace("/login");
  }

  function resizeComposer() {
    const element = composerRef.current;
    if (!element) return;
    element.style.height = "auto";
    element.style.height = `${Math.min(element.scrollHeight, 168)}px`;
  }

  if (bootError) {
    return (
      <main className="flex min-h-dvh flex-col items-center justify-center gap-4 px-6 text-center">
        <Logo />
        <h1 className="text-xl font-semibold text-white">Workspace unavailable</h1>
        <p className="max-w-md text-sm text-slate-400">{bootError}</p>
        <button className="btn" onClick={() => window.location.reload()}>
          Reload
        </button>
      </main>
    );
  }

  if (!me) {
    return (
      <main className="flex min-h-dvh flex-col items-center justify-center gap-4">
        <Logo />
        <span className="flex items-center gap-2.5 text-sm text-zinc-400">
          Loading your workspace <TypingDots />
        </span>
      </main>
    );
  }

  const sidebar = (
    <Sidebar
      me={me}
      workspaces={workspaces}
      activeWorkspaceId={workspaceId}
      onWorkspaceChange={(id) => {
        setWorkspaceId(id);
        setSidebarOpen(false);
      }}
      onCreateWorkspace={createWorkspace}
      conversations={conversations}
      activeConversationId={activeId}
      onSelectConversation={openConversation}
      onNewConversation={startNewConversation}
      onDeleteConversation={deleteConversation}
      onSignOut={signOut}
      onClose={() => setSidebarOpen(false)}
      busy={sending}
    />
  );

  return (
    <div className="flex h-dvh overflow-hidden">
      <div className="hidden lg:block">{sidebar}</div>

      {sidebarOpen && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <button
            className="absolute inset-0 bg-black/60"
            aria-label="Close navigation"
            onClick={() => setSidebarOpen(false)}
          />
          <div className="relative h-full">{sidebar}</div>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-16 shrink-0 items-center gap-3 border-b border-white/[0.07] bg-ink-950/70 px-3 backdrop-blur-xl sm:px-5">
          <motion.button
            type="button"
            whileTap={{ scale: 0.92 }}
            className="btn px-2.5 lg:hidden"
            onClick={() => setSidebarOpen(true)}
            aria-label="Open navigation"
          >
            <Menu size={17} />
          </motion.button>
          <div className="min-w-0">
            <h1 className="truncate text-sm font-medium text-slate-200" title={conversationTitle}>
              {conversationTitle}
            </h1>
            <p className="truncate text-xs text-slate-500">
              {loadingWorkspace ? "Loading workspace…" : workspaces.find((item) => item.id === workspaceId)?.name}
            </p>
          </div>

          <div className="ml-auto flex items-center gap-2">
            <label className="sr-only" htmlFor="provider-select">
              Provider
            </label>
            <select
              id="provider-select"
              className="input w-auto max-w-40 py-1.5 text-xs"
              value={provider}
              onChange={(event) => changeProvider(event.target.value)}
              disabled={sending || providers.length === 0}
            >
              {providers.length === 0 && <option value="">No provider</option>}
              {providers.map((option) => (
                <option key={option.provider} value={option.provider}>
                  {option.label}
                  {option.source === "local" ? " · local" : ""}
                </option>
              ))}
            </select>
            <label className="sr-only" htmlFor="model-input">
              Model
            </label>
            <input
              id="model-input"
              className="input hidden w-44 py-1.5 text-xs sm:block"
              value={model}
              onChange={(event) => setModel(event.target.value)}
              list="model-options"
              placeholder="model"
              disabled={sending}
              maxLength={160}
            />
            <datalist id="model-options">
              {providers
                .find((option) => option.provider === provider)
                ?.models.map((name) => <option key={name} value={name} />)}
            </datalist>
            <button
              type="button"
              role="switch"
              aria-checked={useKnowledge}
              aria-label="Use workspace knowledge"
              title="Retrieve matching passages from this workspace's documents and cite them"
              onClick={() => setUseKnowledge((value) => !value)}
              disabled={sending}
              className="hidden items-center gap-2 text-xs text-zinc-400 transition hover:text-white disabled:opacity-50 sm:flex"
            >
              <span
                className={`flex h-5 w-9 items-center rounded-full border px-0.5 transition-colors duration-300 ${
                  useKnowledge ? "border-brand-300/60 bg-brand-400/80" : "border-white/15 bg-white/10"
                }`}
              >
                <motion.span
                  animate={{ x: useKnowledge ? 16 : 0 }}
                  transition={{ type: "spring", stiffness: 500, damping: 32 }}
                  className="h-3.5 w-3.5 rounded-full bg-white shadow"
                />
              </span>
              <BookOpenText size={14} className={useKnowledge ? "text-brand-300" : ""} />
              Knowledge
            </button>
            <button className="btn hidden py-1.5 text-xs sm:inline-flex" onClick={startNewConversation} disabled={sending}>
              New chat
            </button>
          </div>
        </header>

        {error && (
          <motion.div
            key={`${error}-${errorRequestId ?? ""}`}
            role="alert"
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0, x: [0, -6, 6, -3, 3, 0] }}
            transition={{ duration: 0.4 }}
            className="border-b border-red-400/25 bg-red-500/[0.08] px-4 py-2.5 text-sm text-red-200 backdrop-blur"
          >
            <div className="mx-auto flex max-w-chat items-start gap-3">
              <AlertTriangle size={16} className="mt-0.5 shrink-0 text-red-300" />
              <p className="flex-1">
                {error}
                {errorRequestId && (
                  <span className="ml-2 font-mono text-[11px] text-red-300/70">Request {errorRequestId}</span>
                )}
              </p>
              <button
                className="rounded-lg px-1.5 text-red-300 transition hover:bg-red-500/15"
                onClick={() => {
                  setError(null);
                  setErrorRequestId(null);
                }}
                aria-label="Dismiss error"
              >
                ✕
              </button>
            </div>
          </motion.div>
        )}

        <div className="scroll-thin flex flex-1 flex-col overflow-y-auto">
          {loadingWorkspace ? (
            <div className="flex flex-1 items-center justify-center gap-2.5 text-sm text-zinc-500">
              Loading conversations <TypingDots />
            </div>
          ) : (
            <MessageList messages={messages} streaming={sending} onStarter={(prompt) => void send(prompt)} />
          )}
        </div>

        <form
          className="shrink-0 border-t border-white/[0.07] bg-ink-950/70 px-3 py-3 backdrop-blur-xl sm:px-5"
          onSubmit={(event) => {
            event.preventDefault();
            void send();
          }}
        >
          <div className="mx-auto max-w-chat">
            <div className="surface flex items-end gap-2 rounded-[1.4rem] p-2 transition-all duration-300 focus-within:border-brand-400/50 focus-within:shadow-glow">
              <textarea
                ref={composerRef}
                className="max-h-40 min-h-[44px] flex-1 resize-none bg-transparent px-2 py-2.5 text-[15px] leading-6 text-zinc-100 placeholder:text-zinc-600 focus:outline-none"
                value={input}
                onChange={(event) => {
                  setInput(event.target.value);
                  resizeComposer();
                }}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    void send();
                  }
                }}
                placeholder={canWrite ? "Ask Telvyn about your architecture, code, or operations…" : "Viewers can read conversations but cannot send messages."}
                rows={1}
                maxLength={32000}
                disabled={!canWrite}
                aria-label="Message"
              />
              {sending ? (
                <motion.button
                  type="button"
                  whileTap={{ scale: 0.92 }}
                  className="btn btn-danger mb-0.5 rounded-full px-3.5"
                  onClick={stop}
                  aria-label="Stop generating"
                >
                  <Square size={13} fill="currentColor" /> Stop
                </motion.button>
              ) : (
                <motion.button
                  type="submit"
                  whileTap={{ scale: 0.88 }}
                  whileHover={{ scale: 1.06 }}
                  transition={{ type: "spring", stiffness: 500, damping: 22 }}
                  className="mb-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-brand-400 to-accent-500 text-black shadow-glow transition hover:brightness-110 disabled:pointer-events-none disabled:opacity-35 disabled:shadow-none"
                  disabled={!input.trim() || !canWrite}
                  aria-label="Send message"
                >
                  <ArrowUp size={17} strokeWidth={2.5} />
                </motion.button>
              )}
            </div>
            <div className="mt-2 flex items-center justify-between gap-3 px-1 text-[11px] text-zinc-600">
              <span className="flex items-center gap-1.5">
                <kbd className="rounded-md border border-white/10 bg-white/[0.05] px-1.5 py-0.5 font-mono text-[10px] text-zinc-400">Enter</kbd>
                send
                <kbd className="rounded-md border border-white/10 bg-white/[0.05] px-1.5 py-0.5 font-mono text-[10px] text-zinc-400">Shift + Enter</kbd>
                new line
              </span>
              <span className="truncate">
                {provider ? `${provider}${model ? ` · ${model}` : ""}` : "Using the default provider"}
              </span>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}
