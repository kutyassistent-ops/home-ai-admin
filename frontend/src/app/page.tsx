"use client";

import { useRouter } from "next/navigation";
import * as React from "react";

import { useAuth } from "@/components/AuthProvider";

export default function HomePage() {
  const auth = useAuth();
  const router = useRouter();

  React.useEffect(() => {
    if (auth.loading) return;
    if (auth.setupRequired) {
      router.replace("/setup");
    } else if (!auth.user) {
      router.replace("/login");
    } else {
      router.replace("/dashboard");
    }
  }, [auth.loading, auth.setupRequired, auth.user, router]);

  return (
    <main className="flex min-h-screen items-center justify-center p-8">
      <div className="text-sm text-slate-500">Загрузка…</div>
    </main>
  );
}