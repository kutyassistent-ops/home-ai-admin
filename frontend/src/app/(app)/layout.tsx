import { AppShell } from "@/components/AppShell";
import { AuthGuard } from "@/components/AuthGuard";
import { ModuleRegistryProvider } from "@/components/ModuleRegistry";
import { PendingConfirmationsProvider } from "@/components/PendingConfirmationsProvider";
import type { ReactNode } from "react";

export default function AppLayout({
  children,
}: Readonly<{ children: ReactNode }>) {
  return (
    <AuthGuard>
      <ModuleRegistryProvider>
        <PendingConfirmationsProvider>
          <AppShell>{children}</AppShell>
        </PendingConfirmationsProvider>
      </ModuleRegistryProvider>
    </AuthGuard>
  );
}
