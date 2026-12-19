"use client";

import { motion } from "framer-motion";
import { Activity, FileText, KeyRound, LogOut, MessageSquare, Share2, ShieldCheck, Play } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, type ComponentType } from "react";
import type { MeResponse } from "@/lib/types";
import { api, ApiError } from "@/lib/api";
import { Logo } from "./Logo";

type NavLink = { href: string; label: string; icon: ComponentType<{ size?: number; className?: string }> };

const links: NavLink[] = [
  { href: "/chat", label: "Chat", icon: MessageSquare },
  { href: "/documents", label: "Documents", icon: FileText },
  { href: "/graph", label: "Graph", icon: Share2 },
  { href: "/runs", label: "Agent Runs", icon: Play },
  { href: "/settings/providers", label: "Providers", icon: KeyRound },
  { href: "/usage", label: "Usage", icon: Activity },
];

function NavItem({ link, active }: { link: NavLink; active: boolean }) {
  const Icon = link.icon;
  return (
    <Link
      href={link.href}
      className={`relative rounded-full px-3 py-1.5 text-sm transition-colors duration-200 ${
        active ? "text-white" : "text-zinc-400 hover:text-white"
      }`}
    >
      {active && (
        <motion.span
          layoutId="nav-active-pill"
          className="absolute inset-0 rounded-full border border-white/15 bg-white/10 shadow-[inset_0_1px_0_rgba(255,255,255,0.12)]"
          transition={{ type: "spring", stiffness: 420, damping: 34 }}
        />
      )}
      <span className="relative z-10 flex items-center gap-1.5">
        <Icon size={15} className={active ? "text-brand-300" : ""} />
        <span className="hidden sm:inline">{link.label}</span>
      </span>
    </Link>
  );
}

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
    <motion.header
      initial={{ opacity: 0, y: -12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.5, ease: [0.22, 1, 0.36, 1] }}
      className="sticky top-3 z-40 px-3 sm:px-4"
    >
      <div className="glass mx-auto flex max-w-6xl items-center gap-2 rounded-full py-2 pl-4 pr-2 shadow-card">
        <Link href="/chat" aria-label="Telvyn home" className="shrink-0">
          <Logo />
        </Link>
        <nav className="mx-auto flex items-center gap-1 overflow-x-auto" aria-label="Primary">
          {links.map((link) => (
            <NavItem key={link.href} link={link} active={pathname.startsWith(link.href)} />
          ))}
          {isAdmin && (
            <NavItem
              link={{ href: "/admin", label: "Audit", icon: ShieldCheck }}
              active={pathname.startsWith("/admin")}
            />
          )}
        </nav>
        <div className="flex shrink-0 items-center gap-2">
          <span className="hidden max-w-36 truncate text-sm text-zinc-400 lg:block">{me.user.name}</span>
          <motion.button
            type="button"
            whileTap={{ scale: 0.94 }}
            className="btn px-3 py-1.5 text-sm"
            onClick={signOut}
            disabled={signingOut}
          >
            <LogOut size={15} />
            <span className="hidden sm:inline">{signingOut ? "Signing out…" : "Sign out"}</span>
          </motion.button>
        </div>
      </div>
    </motion.header>
  );
}
