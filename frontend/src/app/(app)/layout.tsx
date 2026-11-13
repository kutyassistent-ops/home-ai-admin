import { AppShell } from "@/components/AppShell";
import { AuthGuard } from "@/components/AuthGuard";
import { ModuleRegistryProvider } from "@/components/ModuleRegistry";
import type { ReactNode } from "react";

export default function AppLayout({
  children,
}: Readonly<{ children: ReactNode }>) {
  return (
    <AuthGuard>
      <ModuleRegistryProvider>
        <AppShell>{children}</AppShell>
      </ModuleRegistryProvider>
    </AuthGuard>
  );
}