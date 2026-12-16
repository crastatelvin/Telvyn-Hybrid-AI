"use client";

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

  return (
    <aside className="flex h-full w-72 flex-col border-r border-ink-700/70 bg-ink-950/95">
      <div className="flex h-16 items-center justify-between border-b border-ink-700/60 px-4">
        <Link href="/chat" aria-label="Telvyn home">
          <Logo />
        </Link>
        <button className="rounded p-1.5 text-slate-500 hover:bg-ink-800 hover:text-slate-200 lg:hidden" onClick={onClose} aria-label="Close navigation">
          ✕
        </button>
      </div>

      <div className="border-b border-ink-700/60 p-3">
        <label className="label text-xs uppercase tracking-wide text-slate-500" htmlFor="workspace-select">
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
            <button
              className="btn shrink-0 px-2.5"
              onClick={() => setAddingWorkspace((open) => !open)}
              aria-label="Create workspace"
              title="Create workspace"
              disabled={busy}
            >
              +
            </button>
          )}
        </div>
        {addingWorkspace && (
          <form onSubmit={submitWorkspace} className="mt-2 space-y-2">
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
          </form>
        )}
      </div>

      <div className="p-3">
        <button className="btn btn-primary w-full" onClick={onNewConversation} disabled={!canWrite || busy}>
          New conversation
        </button>
      </div>

      <nav className="scroll-thin flex-1 overflow-y-auto px-2 pb-3" aria-label="Conversations">
        {conversations.length === 0 ? (
          <p className="px-3 py-6 text-sm text-slate-500">No conversations in this workspace yet.</p>
        ) : (
          <ul className="space-y-1">
            {conversations.map((conversation) => {
              const active = conversation.id === activeConversationId;
              return (
                <li key={conversation.id} className="group flex items-center">
                  <button
                    onClick={() => onSelectConversation(conversation.id)}
                    className={`min-w-0 flex-1 truncate rounded-lg px-3 py-2 text-left text-sm transition ${
                      active ? "bg-ink-800 text-white" : "text-slate-400 hover:bg-ink-800/60 hover:text-slate-200"
                    }`}
                    title={conversation.title}
                  >
                    {conversation.title}
                  </button>
                  <button
                    onClick={() => onDeleteConversation(conversation.id)}
                    className="ml-1 hidden shrink-0 rounded p-1 text-slate-600 hover:bg-red-500/10 hover:text-red-300 group-hover:block"
                    aria-label={`Delete ${conversation.title}`}
                    title="Delete conversation"
                    disabled={busy}
                  >
                    ✕
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </nav>

      <div className="border-t border-ink-700/60 p-3 text-sm">
        <div className="mb-2 flex items-center gap-2 px-2">
          <span className="flex h-7 w-7 items-center justify-center rounded-full bg-ink-800 text-xs font-medium text-slate-300">
            {me.user.name.slice(0, 1).toUpperCase()}
          </span>
          <div className="min-w-0">
            <p className="truncate text-slate-300">{me.user.name}</p>
            <p className="truncate text-xs text-slate-500">
              {me.orgs[0]?.name} · {role}
            </p>
          </div>
        </div>
        <div className="space-y-0.5 text-slate-400">
          <Link href="/settings/providers" className="block rounded px-2 py-1.5 hover:bg-ink-800 hover:text-slate-200">
            Provider settings
          </Link>
          <Link href="/usage" className="block rounded px-2 py-1.5 hover:bg-ink-800 hover:text-slate-200">
            Usage
          </Link>
          {isAdmin && (
            <Link href="/admin" className="block rounded px-2 py-1.5 hover:bg-ink-800 hover:text-slate-200">
              Audit log
            </Link>
          )}
          <button onClick={onSignOut} className="block w-full rounded px-2 py-1.5 text-left hover:bg-ink-800 hover:text-slate-200">
            Sign out
          </button>
        </div>
      </div>
    </aside>
  );
}
