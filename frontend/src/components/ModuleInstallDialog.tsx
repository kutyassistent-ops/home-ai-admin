"use client";

/**
 * Диалог добавления модуля.
 *
 * Два пути, как в MikoPBX:
 * - загрузить ZIP: архив проверяется на сервере, распаковывается в
 *   staging и ждёт подтверждения администратора;
 * - создать из шаблона: сервер пишет готовый каркас с бандлом.
 *
 * В обоих случаях backend-код модуля запускается только после рестарта.
 */

import Link from "next/link";
import {
  AlertTriangle,
  FileArchive,
  Loader2,
  Plus,
  Sparkles,
  X,
} from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";

import { apiRequest } from "@/lib/api";

interface StagedInfo {
  module_id: string;
  name: string;
  version: string;
  files: number;
  size: number;
  has_frontend: boolean;
  tab_title: string | null;
}

interface InstallResponse {
  staged: StagedInfo;
  confirmation: { id: string; status: string };
}

interface ScaffoldResponse {
  module_id: string;
  name: string;
  path: string;
  restart_required: boolean;
}

type Result =
  | { kind: "install"; staged: StagedInfo; confirmationId: string }
  | { kind: "scaffold"; data: ScaffoldResponse }
  | null;

interface Props {
  onClose: () => void;
  onChanged: () => void;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} Б`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} КБ`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} МБ`;
}

export function ModuleInstallDialog({ onClose, onChanged }: Props) {
  const [mode, setMode] = useState<"zip" | "scaffold">("zip");
  const [file, setFile] = useState<File | null>(null);
  const [scaffold, setScaffold] = useState({
    id: "",
    name: "",
    description: "",
    author: "",
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<Result>(null);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  function switchMode(next: "zip" | "scaffold") {
    setMode(next);
    setError(null);
    setResult(null);
  }

  async function submitZip(event: FormEvent) {
    event.preventDefault();
    if (!file) {
      setError("Выберите ZIP-архив модуля");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const form = new FormData();
      form.append("file", file, file.name);
      const data = await apiRequest<InstallResponse>("/api/modules/install", {
        method: "POST",
        body: form,
      });
      setResult({
        kind: "install",
        staged: data.staged,
        confirmationId: data.confirmation.id,
      });
      onChanged();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Не удалось загрузить архив",
      );
    } finally {
      setBusy(false);
    }
  }

  async function submitScaffold(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const data = await apiRequest<ScaffoldResponse>("/api/modules/scaffold", {
        method: "POST",
        json: {
          id: scaffold.id.trim(),
          name: scaffold.name.trim(),
          description: scaffold.description.trim(),
          author: scaffold.author.trim(),
        },
      });
      setResult({ kind: "scaffold", data });
      onChanged();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Не удалось создать модуль",
      );
    } finally {
      setBusy(false);
    }
  }

  const field =
    "mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-950";

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-slate-950/50 p-4 sm:p-8"
      role="dialog"
      aria-modal="true"
      aria-label="Добавить модуль"
    >
      <div className="w-full max-w-2xl rounded-2xl border border-slate-200 bg-white shadow-xl dark:border-slate-800 dark:bg-slate-900">
        <header className="flex items-start justify-between gap-4 border-b border-slate-200 p-5 dark:border-slate-800">
          <div>
            <h2 className="font-semibold">Добавить модуль</h2>
            <p className="mt-1 text-xs text-slate-500">
              Установите готовый архив или создайте каркас для разработки.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label="Закрыть"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-50 dark:hover:bg-slate-800 dark:hover:text-slate-200"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </header>

        <div className="flex gap-1 border-b border-slate-200 px-5 pt-3 dark:border-slate-800">
          <button
            type="button"
            onClick={() => switchMode("zip")}
            className={[
              "inline-flex items-center gap-2 border-b-2 px-3 py-2 text-sm font-medium",
              mode === "zip"
                ? "border-slate-900 text-slate-900 dark:border-slate-100 dark:text-slate-100"
                : "border-transparent text-slate-500 hover:text-slate-800 dark:hover:text-slate-200",
            ].join(" ")}
          >
            <FileArchive size={15} aria-hidden="true" />
            Загрузить ZIP
          </button>
          <button
            type="button"
            onClick={() => switchMode("scaffold")}
            className={[
              "inline-flex items-center gap-2 border-b-2 px-3 py-2 text-sm font-medium",
              mode === "scaffold"
                ? "border-slate-900 text-slate-900 dark:border-slate-100 dark:text-slate-100"
                : "border-transparent text-slate-500 hover:text-slate-800 dark:hover:text-slate-200",
            ].join(" ")}
          >
            <Sparkles size={15} aria-hidden="true" />
            Из шаблона
          </button>
        </div>

        <div className="space-y-5 p-5">
          {error ? (
            <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
              {error}
            </div>
          ) : null}

          {result?.kind === "install" ? (
            <div className="space-y-4">
              <div className="rounded-lg border border-emerald-300 bg-emerald-50 p-4 text-sm text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-100">
                <div className="font-semibold">
                  Запрос на установку создан
                </div>
                <p className="mt-1">
                  {result.staged.name} v{result.staged.version} (
                  {result.staged.files} файлов,{" "}
                  {formatSize(result.staged.size)}). Архив проверен и
                  распакован во временный каталог.
                </p>
              </div>
              <p className="text-sm text-slate-600 dark:text-slate-300">
                Установка начнётся после подтверждения.{" "}
                <Link
                  href="/confirmations"
                  className="font-medium underline underline-offset-2"
                >
                  Перейти к подтверждению
                </Link>
                . После установки перезапустите backend.
              </p>
              <div className="flex justify-end">
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 dark:bg-white dark:text-slate-900 dark:hover:bg-slate-200"
                >
                  Готово
                </button>
              </div>
            </div>
          ) : null}

          {result?.kind === "scaffold" ? (
            <div className="space-y-4">
              <div className="rounded-lg border border-emerald-300 bg-emerald-50 p-4 text-sm text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-100">
                <div className="font-semibold">Модуль создан</div>
                <p className="mt-1">
                  Каталог <code>{result.data.path}</code> содержит манифест,
                  backend-роутер, исходник интерфейса и готовый бандл.
                </p>
              </div>
              <p className="text-sm text-slate-600 dark:text-slate-300">
                Перезапустите backend, чтобы модуль появился в списке и стал
                доступен. Дальнейшие шаги описаны в README внутри каталога
                модуля.
              </p>
              <div className="flex justify-end">
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 dark:bg-white dark:text-slate-900 dark:hover:bg-slate-200"
                >
                  Готово
                </button>
              </div>
            </div>
          ) : null}

          {!result && mode === "zip" ? (
            <form onSubmit={submitZip} className="space-y-4">
              <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100">
                <div className="flex items-start gap-2">
                  <AlertTriangle
                    className="mt-0.5 shrink-0"
                    size={16}
                    aria-hidden="true"
                  />
                  <p>
                    Модуль — это доверенный код с доступом к backend. Установка
                    проходит через подтверждение и аудит, но не делает чужой код
                    безопасным. Загружайте только архивы из проверенного
                    источника.
                  </p>
                </div>
              </div>

              <label className="block text-sm">
                <span className="font-medium">ZIP-архив</span>
                <input
                  type="file"
                  accept=".zip,application/zip"
                  onChange={(event) =>
                    setFile(event.target.files?.[0] ?? null)
                  }
                  className="mt-1 block w-full cursor-pointer rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm file:mr-3 file:rounded-md file:border-0 file:bg-slate-100 file:px-3 file:py-1.5 file:text-sm file:font-medium dark:border-slate-700 dark:bg-slate-950 dark:file:bg-slate-800"
                />
              </label>

              {file ? (
                <p className="text-xs text-slate-500">
                  {file.name} · {formatSize(file.size)}
                </p>
              ) : null}

              <p className="text-xs text-slate-500">
                В корне архива должен быть <code>manifest.json</code>. Для
                модуля с вкладкой нужен собранный бандл{" "}
                <code>frontend/dist/index.js</code>. Лимит — 8 МБ.
              </p>

              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={onClose}
                  disabled={busy}
                  className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
                >
                  Отмена
                </button>
                <button
                  type="submit"
                  disabled={busy || !file}
                  className="inline-flex items-center gap-2 rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-white dark:text-slate-900 dark:hover:bg-slate-200"
                >
                  {busy ? (
                    <Loader2
                      className="animate-spin"
                      size={15}
                      aria-hidden="true"
                    />
                  ) : (
                    <FileArchive size={15} aria-hidden="true" />
                  )}
                  Загрузить и проверить
                </button>
              </div>
            </form>
          ) : null}

          {!result && mode === "scaffold" ? (
            <form onSubmit={submitScaffold} className="space-y-4">
              <div className="grid gap-4 sm:grid-cols-2">
                <label className="block text-sm">
                  <span className="font-medium">id модуля</span>
                  <input
                    required
                    value={scaffold.id}
                    onChange={(event) =>
                      setScaffold((current) => ({
                        ...current,
                        id: event.target.value.toLowerCase(),
                      }))
                    }
                    pattern="[a-z][a-z0-9_]{2,31}"
                    placeholder="my_module"
                    className={field}
                  />
                  <span className="mt-1 block text-xs text-slate-500">
                    Строчные латинские буквы, цифры и подчёркивание.
                  </span>
                </label>

                <label className="block text-sm">
                  <span className="font-medium">Название</span>
                  <input
                    required
                    maxLength={128}
                    value={scaffold.name}
                    onChange={(event) =>
                      setScaffold((current) => ({
                        ...current,
                        name: event.target.value,
                      }))
                    }
                    placeholder="Мой модуль"
                    className={field}
                  />
                </label>
              </div>

              <label className="block text-sm">
                <span className="font-medium">Описание</span>
                <textarea
                  maxLength={4000}
                  rows={3}
                  value={scaffold.description}
                  onChange={(event) =>
                    setScaffold((current) => ({
                      ...current,
                      description: event.target.value,
                    }))
                  }
                  className={field}
                />
              </label>

              <label className="block text-sm">
                <span className="font-medium">Автор</span>
                <input
                  maxLength={128}
                  value={scaffold.author}
                  onChange={(event) =>
                    setScaffold((current) => ({
                      ...current,
                      author: event.target.value,
                    }))
                  }
                  placeholder="local"
                  className={field}
                />
              </label>

              <p className="text-xs text-slate-500">
                Будет создан каталог <code>data/modules/&lt;id&gt;</code> с
                манифестом, примером API, исходником вкладки и готовым
                ESM-бандлом. Модуль включится после перезапуска backend.
              </p>

              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={onClose}
                  disabled={busy}
                  className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
                >
                  Отмена
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex items-center gap-2 rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-white dark:text-slate-900 dark:hover:bg-slate-200"
                >
                  {busy ? (
                    <Loader2
                      className="animate-spin"
                      size={15}
                      aria-hidden="true"
                    />
                  ) : (
                    <Plus size={15} aria-hidden="true" />
                  )}
                  Создать модуль
                </button>
              </div>
            </form>
          ) : null}
        </div>
      </div>
    </div>
  );
}
