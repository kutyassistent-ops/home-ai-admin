import type { Metadata } from "next";
import Script from "next/script";
import type { ReactNode } from "react";

import { AuthProvider } from "@/components/AuthProvider";

import "./globals.css";

export const metadata: Metadata = {
  title: "Home AI Admin",
  description: "Локальная админка домашней сети",
};

export default function RootLayout({
  children,
}: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="ru" className="h-full" suppressHydrationWarning>
      <body className="min-h-full">
        <Script src="/theme-init.js" strategy="beforeInteractive" />
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}
