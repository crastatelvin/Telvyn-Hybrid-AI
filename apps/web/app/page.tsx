"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

export default function HomePage() {
  const router = useRouter();
  useEffect(() => {
    router.replace("/chat");
  }, [router]);
  return (
    <main className="flex min-h-dvh items-center justify-center">
      <p className="text-sm text-slate-400">Opening Telvyn…</p>
    </main>
  );
}
