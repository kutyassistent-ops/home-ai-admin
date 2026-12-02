"use client";

import { Activity, AlertTriangle, CheckCircle2, Copy, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { apiRequest } from "@/lib/api";
import { sanitizeDiagnosticReport } from "@/lib/diagnostics-redaction.mjs";

type CheckStatus = "ok" | "error";

interface DiagnosticCheck {
  status: CheckStatus;
  detail: string;
}

interface DiagnosticModule {
  id: string;
  name: string;
  enabled: boolean;
  state: string;
  available: boolean;
  error: string | null;
}

interface DiagnosticsReport {
  status: "ok" | "degraded";
  generated_at: string;
  checks: {
    sqlite: DiagnosticCheck;
    ollama: DiagnosticCheck;
    modules: {
      status: CheckStatus;
      total: number;
      enabled: number;
      errors: number;
      items: DiagnosticModule[];
      discovery_errors: { id: string; error: string }[];
    };
  };
  recent_errors: { occurred_at: string; source: string; message: string }[];
  recommendations: string[];
}

function StatusMark({ status }: { status: CheckStatus }) {
  return status === "ok" ? (
    <CheckCircle2 className="text-emerald-600 dark:text-emerald-400" size={19} aria-hidden="true" />
  ) : (
    <AlertTriangle className="text-amber-600 dark:text-amber-400" size={19} aria-hidden="true" />
  );
}

export default function DiagnosticsPage() {
  const [report, setReport] = useState<DiagnosticsReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setError(null);
    setNotice(null);
    setRefreshing(true);
    try {
      const data = await apiRequest<DiagnosticsReport>("/api/health/diagnostics");
      setReport(data);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Не удалось получить диагностику.");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function copyReport() {
    if (!report) return;
    try {
      const safe = sanitizeDiagnosticReport(report);
      await navigator.clipboard.writeText(JSON.stringify(safe, null, 2));
      setNotice("Безопасный отчёт скопирован. Секреты удалены перед копированием.");
    } catch {
      setError("Не удалось скопировать отчёт. Проверьте разрешение браузера на буфер обмена.");
    }
  }

  const card = "rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900";

  return (
    <section className="mx-auto w-full max-w-5xl space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <Activity size={20} className="text-sky-600 dark:text-sky-400" aria-hidden="true" />
            <h1 className="text-xl font-semibold">Самодиагностика</h1>
          </div>
          <p className="mt-1 text-sm text-slate-500">
            Проверка SQLite, Ollama и состояния модулей. Адреса и значения конфигурации не показываются.
          </p>
          {report ? (
            <p className="mt-1 text-xs text-slate-400">
              Проверено: {new Date(report.generated_at).toLocaleString()}
            </p>
          ) : null}
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => void refresh()}
            disabled={refreshing}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            <RefreshCw size={15} className={refreshing ? "animate-spin" : ""} aria-hidden="true" />
            Обновить
          </button>
          <button
            type="button"
            onClick={() => void copyReport()}
            disabled={!report}
            className="inline-flex items-center gap-2 rounded-lg bg-slate-900 px-3 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-white dark:text-slate-900"
          >
            <Copy size={15} aria-hidden="true" />
            Скопировать безопасный отчёт
          </button>
        </div>
      </header>

      {error ? <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">{error}</div> : null}
      {notice ? <div role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200">{notice}</div> : null}
      {loading && !report ? <div className={card}>Проверяю состояние сервисов…</div> : null}

      {report ? (
        <>
          <div className={`rounded-xl border p-4 text-sm ${report.status === "ok" ? "border-emerald-200 bg-emerald-50 text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950/30 dark:text-emerald-100" : "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950/30 dark:text-amber-100"}`}>
            Состояние системы: <strong>{report.status === "ok" ? "в норме" : "требует внимания"}</strong>
          </div>

          <div className="grid gap-3 md:grid-cols-3">
            {([
              ["SQLite", report.checks.sqlite],
              ["Ollama", report.checks.ollama],
              ["Модули", { status: report.checks.modules.status, detail: `${report.checks.modules.enabled} включено из ${report.checks.modules.total}; ошибок: ${report.checks.modules.errors}` }],
            ] as const).map(([title, check]) => (
              <article key={title} className={card}>
                <div className="flex items-center gap-2 font-medium"><StatusMark status={check.status} />{title}</div>
                <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">{check.detail}</p>
              </article>
            ))}
          </div>

          <section className={card}>
            <h2 className="font-semibold">Подключённые модули</h2>
            {report.checks.modules.items.length ? (
              <ul className="mt-3 divide-y divide-slate-100 dark:divide-slate-800">
                {report.checks.modules.items.map((item) => (
                  <li key={item.id} className="flex flex-wrap items-start justify-between gap-2 py-2 text-sm">
                    <span><strong>{item.name}</strong> <span className="text-slate-400">({item.id})</span></span>
                    <span className={item.available ? "text-emerald-700 dark:text-emerald-300" : "text-slate-500"}>
                      {item.available ? "доступен" : item.enabled ? item.state : "выключен"}
                    </span>
                    {item.error ? <span className="basis-full text-xs text-amber-700 dark:text-amber-300">{item.error}</span> : null}
                  </li>
                ))}
              </ul>
            ) : <p className="mt-2 text-sm text-slate-500">Модули ещё не загружены.</p>}
            {report.checks.modules.discovery_errors.length ? (
              <ul className="mt-3 space-y-1 text-xs text-amber-700 dark:text-amber-300">
                {report.checks.modules.discovery_errors.map((item, index) => <li key={`${item.id}-${index}`}>{item.id}: {item.error}</li>)}
              </ul>
            ) : null}
          </section>

          <div className="grid gap-3 md:grid-cols-2">
            <section className={card}>
              <h2 className="font-semibold">Последние ошибки</h2>
              {report.recent_errors.length ? (
                <ul className="mt-3 space-y-3">
                  {report.recent_errors.map((item, index) => (
                    <li key={`${item.occurred_at}-${item.source}-${index}`} className="border-l-2 border-amber-400 pl-3">
                      <div className="text-xs text-slate-500">{new Date(item.occurred_at).toLocaleString()} · {item.source}</div>
                      <p className="mt-1 break-words text-sm">{item.message}</p>
                    </li>
                  ))}
                </ul>
              ) : <p className="mt-2 text-sm text-slate-500">Ошибок в текущем журнале нет.</p>}
            </section>
            <section className={card}>
              <h2 className="font-semibold">Рекомендации</h2>
              <ul className="mt-3 list-disc space-y-2 pl-5 text-sm text-slate-600 dark:text-slate-300">
                {report.recommendations.map((item) => <li key={item}>{item}</li>)}
              </ul>
            </section>
          </div>
        </>
      ) : null}
    </section>
  );
}
