"use client";

import { useParams } from "next/navigation";

import { ModuleHost } from "@/components/ModuleRegistry";

export default function ModulePage() {
  const params = useParams<{ moduleId: string | string[] }>();
  const value = params?.moduleId;
  const moduleId = Array.isArray(value) ? value[0] : value;

  if (!moduleId) {
    return (
      <div className="rounded-xl border border-red-300 bg-red-50 p-4 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
        Некорректный адрес модуля
      </div>
    );
  }

  return <ModuleHost moduleId={moduleId} />;
}