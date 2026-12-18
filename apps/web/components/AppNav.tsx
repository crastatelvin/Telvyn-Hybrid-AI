"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";
import type { MeResponse } from "@/lib/types";
import { api, ApiError } from "@/lib/api";
import { Logo } from "./Logo";

const links = [
  { href: "/chat", label: "Chat" },
  { href: "/documents", label: "Documents" },
  { href: "/settings/providers", label: "Providers" },
  { href: "/usage", label: "Usage" },
];

export function AppNav({ me }: { me: MeResponse }) {
  const pathname = usePathname();
  const router = useRouter();
  const [signingOut, setSigningOut] = useState(false);
  const role = me.orgs[0]?.role;
  const isAdmin = role === "owner" || role === "admin";

  async function signOut() {
    setSigningOut(true);
    try {
      await api.logout();
    } catch (error) {
      if (!(error instanceof ApiError) || error.status !== 401) {
        // The cookie is cleared server-side on success; ignore transient logout errors.
      }
    } finally {
      router.replace("/login");
    }
  }

  return (
    <header className="sticky top-0 z-30 border-b border-ink-700/70 bg-ink-950/85 backdrop-blur">
      <div className="mx-auto flex h-16 max-w-6xl items-center gap-6 px-4 sm:px-6">
        <Link href="/chat" aria-label="Telvyn home">
          <Logo />
        </Link>
        <nav className="flex items-center gap-1 text-sm" aria-label="Primary">
          {links.map((link) => (
            <Link
              key={link.href}
              href={link.href}
              className={`rounded-lg px-3 py-2 transition ${
                pathname.startsWith(link.href)
                  ? "bg-ink-800 text-white"
                  : "text-slate-400 hover:bg-ink-800/70 hover:text-slate-200"
              }`}
            >
              {link.label}
            </Link>
          ))}
          {isAdmin && (
            <Link
              href="/admin"
              className={`rounded-lg px-3 py-2 transition ${
                pathname.startsWith("/admin")
                  ? "bg-ink-800 text-white"
                  : "text-slate-400 hover:bg-ink-800/70 hover:text-slate-200"
              }`}
            >
              Audit
            </Link>
          )}
        </nav>
        <div className="ml-auto flex items-center gap-3">
          <span className="hidden text-sm text-slate-400 sm:block">{me.user.name}</span>
          <button className="btn text-sm" onClick={signOut} disabled={signingOut}>
            {signingOut ? "Signing out…" : "Sign out"}
          </button>
        </div>
      </div>
    </header>
  );
}
