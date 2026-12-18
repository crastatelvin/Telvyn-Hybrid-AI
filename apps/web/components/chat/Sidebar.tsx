"use client";

import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  FileText,
  KeyRound,
  LogOut,
  MessageSquareText,
  Plus,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import type { ConversationSummary, MeResponse, Workspace } from "@/lib/types";
import { Logo } from "@/components/Logo";

export function Sidebar({
  me,
  workspaces,
  activeWorkspaceId,
  onWorkspaceChange,
  onCreateWorkspace,
  conversations,
  activeConversationId,
  onSelectConversation,
  onNewConversation,
  onDeleteConversation,
  onSignOut,
  onClose,
  busy,
}: {
  me: MeResponse;
  workspaces: Workspace[];
  activeWorkspaceId: string;
  onWorkspaceChange: (id: string) => void;
  onCreateWorkspace: (name: string) => Promise<void>;
  conversations: ConversationSummary[];
  activeConversationId: string | null;
  onSelectConversation: (id: string) => void;
  onNewConversation: () => void;
  onDeleteConversation: (id: string) => void;
  onSignOut: () => void;
  onClose: () => void;
  busy: boolean;
}) {
  const role = me.orgs[0]?.role ?? "viewer";
  const canWrite = role !== "viewer";
  const isAdmin = role === "owner" || role === "admin";
  const [addingWorkspace, setAddingWorkspace] = useState(false);
  const [workspaceName, setWorkspaceName] = useState("");
  const [creating, setCreating] = useState(false);

  async function submitWorkspace(event: React.FormEvent) {
    event.preventDefault();
    if (!workspaceName.trim() || creating) return;
    setCreating(true);
    try {
      await onCreateWorkspace(workspaceName.trim());
      setWorkspaceName("");
      setAddingWorkspace(false);
    } finally {
      setCreating(false);
    }
  }

  const navLinkClass =
    "flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-[13px] text-zinc-400 transition-all duration-200 hover:translate-x-0.5 hover:bg-white/[0.05] hover:text-white";

  return (
    <aside className="relative flex h-full w-72 flex-col overflow-hidden border-r border-white/[0.07] bg-ink-900/60 backdrop-blur-xl">
      <div aria-hidden className="absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-brand-400/50 to-transparent" />
      <div aria-hidden className="pointer-events-none absolute -top-24 right-0 h-48 w-48 rounded-full bg-brand-500/10 blur-3xl" />

      <div className="relative flex h-16 items-center justify-between border-b border-white/[0.06] px-4">
        <Link href="/chat" aria-label="Telvyn home">
          <Logo />
        </Link>
        <button
          className="rounded-lg p-1.5 text-zinc-500 transition hover:bg-white/[0.06] hover:text-white lg:hidden"
          onClick={onClose}
          aria-label="Close navigation"
        >
          <X size={17} />
        </button>
      </div>

      <div className="relative border-b border-white/[0.06] p-3">
        <label className="label text-[11px] uppercase tracking-[0.14em] text-zinc-500" htmlFor="workspace-select">
          Workspace
        </label>
        <div className="flex gap-2">
          <select
            id="workspace-select"
            className="input py-1.5"
            value={activeWorkspaceId}
            onChange={(event) => onWorkspaceChange(event.target.value)}
            disabled={busy}
          >
            {workspaces.map((workspace) => (
              <option key={workspace.id} value={workspace.id}>
                {workspace.name}
              </option>
            ))}
          </select>
          {canWrite && (
            <motion.button
              type="button"
              whileTap={{ scale: 0.9, rotate: 90 }}
              transition={{ type: "spring", stiffness: 400, damping: 20 }}
              className="btn shrink-0 px-2.5"
              onClick={() => setAddingWorkspace((open) => !open)}
              aria-label="Create workspace"
              title="Create workspace"
              disabled={busy}
            >
              <Plus size={16} />
            </motion.button>
          )}
        </div>
        <AnimatePresence initial={false}>
          {addingWorkspace && (
            <motion.form
              key="add-workspace"
              onSubmit={submitWorkspace}
              initial={{ opacity: 0, height: 0 }}
              animate={{ opacity: 1, height: "auto" }}
              exit={{ opacity: 0, height: 0 }}
              transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
              className="space-y-2 overflow-hidden"
            >
              <div className="h-2" />
              <input
                autoFocus
                className="input py-1.5"
                value={workspaceName}
                onChange={(event) => setWorkspaceName(event.target.value)}
                placeholder="Workspace name"
                maxLength={120}
              />
              <div className="flex gap-2">
                <button type="submit" className="btn btn-primary flex-1 py-1.5 text-xs" disabled={creating}>
                  {creating ? "Creating…" : "Create"}
                </button>
                <button type="button" className="btn py-1.5 text-xs" onClick={() => setAddingWorkspace(false)}>
                  Cancel
                </button>
              </div>
            </motion.form>
          )}
        </AnimatePresence>
      </div>

      <div className="relative p-3">
        <motion.button
          type="button"
          whileTap={{ scale: 0.97 }}
          className="btn btn-primary w-full py-2.5"
          onClick={onNewConversation}
          disabled={!canWrite || busy}
        >
          <Plus size={16} /> New conversation
        </motion.button>
      </div>

      <nav className="scroll-thin relative flex-1 overflow-y-auto px-2 pb-3" aria-label="Conversations">
        {conversations.length === 0 ? (
          <p className="px-3 py-6 text-sm leading-6 text-zinc-500">
            No conversations in this workspace yet. Start one above.
          </p>
        ) : (
          <ul className="space-y-1">
            {conversations.map((conversation) => {
              const active = conversation.id === activeConversationId;
              return (
                <li key={conversation.id} className="group relative flex items-center">
                  <button
                    onClick={() => onSelectConversation(conversation.id)}
                    className={`relative flex min-w-0 flex-1 items-center gap-2 rounded-xl px-3 py-2 text-left text-sm transition-colors duration-200 ${
                      active ? "text-white" : "text-zinc-400 hover:text-white"
                    }`}
                    title={conversation.title}
                  >
                    {active && (
                      <motion.span
                        layoutId="sidebar-active"
                        className="absolute inset-0 rounded-xl border border-white/10 bg-white/[0.07] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]"
                        transition={{ type: "spring", stiffness: 420, damping: 34 }}
                      />
                    )}
                    <MessageSquareText size={14} className={`relative shrink-0 ${active ? "text-brand-300" : "text-zinc-600"}`} />
                    <span className="relative truncate">{conversation.title}</span>
                  </button>
                  <button
                    onClick={() => onDeleteConversation(conversation.id)}
                    className="absolute right-1.5 hidden shrink-0 rounded-lg p-1.5 text-zinc-500 opacity-0 transition hover:bg-red-500/15 hover:text-red-300 group-hover:block group-hover:opacity-100"
                    aria-label={`Delete ${conversation.title}`}
                    title="Delete conversation"
                    disabled={busy}
                  >
                    <Trash2 size={14} />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </nav>

      <div className="relative border-t border-white/[0.06] p-3 text-sm">
        <div className="mb-2 flex items-center gap-2.5 rounded-xl border border-white/[0.06] bg-white/[0.03] px-2.5 py-2">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-brand-400 to-accent-500 text-xs font-bold text-black shadow-glow">
            {me.user.name.slice(0, 1).toUpperCase()}
          </span>
          <div className="min-w-0">
            <p className="truncate text-[13px] font-medium text-zinc-100">{me.user.name}</p>
            <p className="truncate text-xs text-zinc-500">
              {me.orgs[0]?.name} · {role}
            </p>
          </div>
        </div>
        <div className="space-y-0.5">
          <Link href="/documents" className={navLinkClass}>
            <FileText size={15} className="text-zinc-500" /> Documents
          </Link>
          <Link href="/settings/providers" className={navLinkClass}>
            <KeyRound size={15} className="text-zinc-500" /> Provider settings
          </Link>
          <Link href="/usage" className={navLinkClass}>
            <Activity size={15} className="text-zinc-500" /> Usage
          </Link>
          {isAdmin && (
            <Link href="/admin" className={navLinkClass}>
              <ShieldCheck size={15} className="text-zinc-500" /> Audit log
            </Link>
          )}
          <button onClick={onSignOut} className={`${navLinkClass} w-full text-left`}>
            <LogOut size={15} className="text-zinc-500" /> Sign out
          </button>
        </div>
      </div>
    </aside>
  );
}
