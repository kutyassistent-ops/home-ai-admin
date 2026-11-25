"use client";

/**
 * Настройки без перезапуска и резервные копии SQLite.
 *
 * Опасные операции защищены подтверждением на backend: восстановление
 * создаёт запрос, который нужно одобрить в разделе «Подтверждения».
 */

import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  DatabaseBackup,
  Download,
  Loader2,
  RefreshCw,
  RotateCcw,
  Save,
  Trash2,
  Upload,
} from "lucide-react";
import * as React from "react";

import { apiRequest } from "@/lib/api";

type SettingValue = string | number | boolean;

interface SettingItem {
  key: string;
  label: string;
  description: string;
  category: string;
  type: "integer" | "boolean" | "string";
  default: SettingValue;
  value: SettingValue;
  is_set: boolean;
  minimum: number | null;
  maximum: number | null;
  max_length: number | null;
  requires_restart: boolean;
  updated_at: string | null;
}

interface BackupItem {
  name: string;
  created_at: string;
  size: number;
  sha256: string;
  reason: string;
  source?: string;
  original_name?: string;
  download_url: string;
}

interface RestorePending {
  backup?: string;
  requested_at?: string;
  username?: string;
  status?: string;
}

interface BackupsResponse {
  items: BackupItem[];
  restore_pending: RestorePending | null;
  max_import_bytes: number;
  retention: number;
}

const inputClass =
  "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-950";

const secondaryButton =
  "inline-flex items-center justify-center gap-1.5 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs font-medium hover:bg-slate-50 disabled:opacity-40 dark:border-slate-700 dark:hover:bg-slate-800";

const primaryButton =
  "inline-flex items-center justify-center gap-2 rounded-lg bg-slate-900 px-3 py-2 text-sm font-semibold text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-white dark:text-slate-900 dark:hover:bg-slate-200";

const dangerButton =
  "inline-flex items-center justify-center gap-1.5 rounded-lg border border-red-300 px-2.5 py-1.5 text-xs font-medium text-red-700 hover:bg-red-50 disabled:opacity-40 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950";

function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "—";
  return parsed.toLocaleString("ru-RU");
}

function formatBytes(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return "0 Б";
  const units = ["Б", "КБ", "МБ", "ГБ"];
  const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1);
  const size = value / 1024 ** index;
  return `${size.toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
}

function settingsSignature(items: SettingItem[]): Record<string, SettingValue> {
  return Object.fromEntries(items.map((item) => [item.key, item.value]));
}

export default function SettingsPage() {
  const [items, setItems] = React.useState<SettingItem[]>([]);
  const [draft, setDraft] = React.useState<Record<string, SettingValue>>({});
  const [backups, setBackups] = React.useState<BackupsResponse | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [saving, setSaving] = React.useState(false);
  const [busyBackup, setBusyBackup] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const fileInput = React.useRef<HTMLInputElement | null>(null);

  const load = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [settingsData, backupsData] = await Promise.all([
        apiRequest<{ items: SettingItem[] }>("/api/settings"),
        apiRequest<BackupsResponse>("/api/backups"),
      ]);
      setItems(settingsData.items);
      setDraft(settingsSignature(settingsData.items));
      setBackups(backupsData);
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : "Не удалось загрузить настройки",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  React.useEffect(() => {
    void load();
  }, [load]);

  function changedValues(): Record<string, SettingValue> {
    const original = settingsSignature(items);
    return Object.fromEntries(
      Object.entries(draft).filter(([key, value]) => original[key] !== value),
    );
  }

  async function saveSettings(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const changes = changedValues();
    setError(null);
    setNotice(null);
    if (Object.keys(changes).length === 0) {
      setNotice("Изменений нет");
      return;
    }
    setSaving(true);
    try {
      const data = await apiRequest<{ items: SettingItem[] }>("/api/settings", {
        method: "PUT",
        json: { values: changes },
      });
      setItems(data.items);
      setDraft(settingsSignature(data.items));
      setNotice(`Сохранено настроек: ${Object.keys(changes).length}. Применено без перезапуска.`);
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Не удалось сохранить настройки",
      );
    } finally {
      setSaving(false);
    }
  }

  async function resetSetting(item: SettingItem) {
    setError(null);
    setNotice(null);
    setSaving(true);
    try {
      const data = await apiRequest<{ items: SettingItem[] }>("/api/settings", {
        method: "PUT",
        json: { values: { [item.key]: null } },
      });
      setItems(data.items);
      setDraft(settingsSignature(data.items));
      setNotice(`«${item.label}» возвращено к значению по умолчанию`);
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Не удалось сбросить настройку",
      );
    } finally {
      setSaving(false);
    }
  }

  async function createBackup() {
    setBusyBackup("create");
    setError(null);
    setNotice(null);
    try {
      const data = await apiRequest<{ backup: BackupItem; pruned: string[] }>(
        "/api/backups",
        { method: "POST" },
      );
      setNotice(
        `Создана копия ${data.backup.name} (${formatBytes(data.backup.size)})` +
          (data.pruned.length ? `, удалено старых: ${data.pruned.length}` : ""),
      );
      await load();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Не удалось создать копию",
      );
    } finally {
      setBusyBackup(null);
    }
  }

  async function importBackup(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (backups && file.size > backups.max_import_bytes) {
      setError(
        `Файл больше допустимого размера (${formatBytes(backups.max_import_bytes)})`,
      );
      return;
    }
    setBusyBackup("import");
    setError(null);
    setNotice(null);
    try {
      const buffer = await file.arrayBuffer();
      const info = await apiRequest<{ backup: BackupItem }>(
        `/api/backups/import?filename=${encodeURIComponent(file.name)}`,
        {
          method: "POST",
          headers: { "Content-Type": "application/octet-stream" },
          body: buffer,
        },
      );
      setNotice(`Копия импортирована как ${info.backup.name}`);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Не удалось импортировать копию");
    } finally {
      setBusyBackup(null);
    }
  }

  async function restoreBackup(backup: BackupItem) {
    if (
      !window.confirm(
        `Запланировать восстановление из ${backup.name}? Текущая база будет заменена при следующем запуске backend после подтверждения.`,
      )
    ) {
      return;
    }
    setBusyBackup(backup.name);
    setError(null);
    setNotice(null);
    try {
      const confirmation = await apiRequest<{ id: string }>(
        `/api/backups/${backup.name}/restore`,
        { method: "POST", json: {} },
      );
      setNotice(
        `Создан запрос на восстановление (${confirmation.id}). Откройте раздел «Подтверждения» и одобрите его.`,
      );
      await load();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Не удалось запланировать восстановление",
      );
    } finally {
      setBusyBackup(null);
    }
  }

  async function deleteBackup(backup: BackupItem) {
    if (!window.confirm(`Удалить резервную копию ${backup.name}? Это необратимо.`)) {
      return;
    }
    setBusyBackup(backup.name);
    setError(null);
    setNotice(null);
    try {
      await apiRequest(`/api/backups/${backup.name}`, { method: "DELETE" });
      setNotice(`Копия ${backup.name} удалена`);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Не удалось удалить копию");
    } finally {
      setBusyBackup(null);
    }
  }

  const categories = React.useMemo(() => {
    const map = new Map<string, SettingItem[]>();
    for (const item of items) {
      const list = map.get(item.category) ?? [];
      list.push(item);
      map.set(item.category, list);
    }
    return [...map.entries()];
  }, [items]);

  const changedCount = Object.keys(changedValues()).length;

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Настройки</h1>
          <p className="mt-1 text-sm text-slate-500">
            Параметры применяются без перезапуска. Секреты и ключи здесь не
            хранятся — для них есть хранилище модулей.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-white disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-900"
        >
          <RefreshCw size={15} aria-hidden="true" />
          Обновить
        </button>
      </header>

      {error ? (
        <div
          role="alert"
          className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
        >
          {error}
        </div>
      ) : null}
      {notice ? (
        <div className="flex items-start gap-2 rounded-lg border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200">
          <CheckCircle2 size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
          {notice}
        </div>
      ) : null}

      {loading && items.length === 0 ? (
        <div className="flex items-center gap-2 text-sm text-slate-500">
          <Loader2 className="animate-spin" size={16} aria-hidden="true" />
          Загрузка…
        </div>
      ) : null}

      {backups?.restore_pending ? (
        <div className="flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100">
          <AlertTriangle size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
          <div>
            <div className="font-semibold">Запланировано восстановление базы</div>
            <div className="mt-0.5 text-xs">
              Копия: {backups.restore_pending.backup ?? "—"} · Запрошено:{" "}
              {formatDate(backups.restore_pending.requested_at)}. Перезапустите
              backend, чтобы применить её. Перед заменой будет создана
              страховочная копия.
            </div>
          </div>
        </div>
      ) : null}

      <form onSubmit={saveSettings} className="space-y-5">
        {categories.map(([category, categoryItems]) => (
          <section
            key={category}
            className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900"
          >
            <h2 className="mb-3 text-sm font-semibold">{category}</h2>
            <div className="space-y-4">
              {categoryItems.map((item) => (
                <div
                  key={item.key}
                  className="grid gap-2 border-t border-slate-100 pt-3 first:border-0 first:pt-0 sm:grid-cols-[1fr_minmax(0,20rem)] sm:items-start dark:border-slate-800"
                >
                  <div>
                    <div className="flex flex-wrap items-center gap-2 text-sm font-medium">
                      {item.label}
                      {item.is_set ? (
                        <span className="rounded-full border border-sky-300 bg-sky-50 px-1.5 py-0.5 text-[10px] font-medium text-sky-700 dark:border-sky-900 dark:bg-sky-950 dark:text-sky-200">
                          изменено
                        </span>
                      ) : null}
                    </div>
                    <p className="mt-0.5 text-xs text-slate-500">
                      {item.description}
                    </p>
                    <div className="mt-1 font-mono text-[10px] text-slate-400">
                      {item.key} · по умолчанию: {String(item.default)}
                      {item.updated_at ? ` · обновлено: ${formatDate(item.updated_at)}` : ""}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    {item.type === "boolean" ? (
                      <label className="flex flex-1 items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-700">
                        <input
                          type="checkbox"
                          checked={Boolean(draft[item.key])}
                          aria-label={item.label}
                          onChange={(event) =>
                            setDraft((current) => ({
                              ...current,
                              [item.key]: event.target.checked,
                            }))
                          }
                          className="h-4 w-4"
                        />
                        {draft[item.key] ? "Включено" : "Выключено"}
                      </label>
                    ) : item.type === "integer" ? (
                      <input
                        type="number"
                        required
                        min={item.minimum ?? undefined}
                        max={item.maximum ?? undefined}
                        aria-label={item.label}
                        value={String(draft[item.key] ?? "")}
                        onChange={(event) =>
                          setDraft((current) => ({
                            ...current,
                            [item.key]: event.target.value === "" ? "" : Number(event.target.value),
                          }))
                        }
                        className={inputClass}
                      />
                    ) : (
                      <input
                        type="text"
                        required
                        maxLength={item.max_length ?? undefined}
                        aria-label={item.label}
                        value={String(draft[item.key] ?? "")}
                        onChange={(event) =>
                          setDraft((current) => ({
                            ...current,
                            [item.key]: event.target.value,
                          }))
                        }
                        className={inputClass}
                      />
                    )}
                    <button
                      type="button"
                      onClick={() => void resetSetting(item)}
                      disabled={saving || !item.is_set}
                      title="Вернуть значение по умолчанию"
                      aria-label={`Сбросить настройку «${item.label}»`}
                      className={secondaryButton}
                    >
                      <RotateCcw size={13} aria-hidden="true" />
                      Сброс
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </section>
        ))}

        <div className="flex flex-wrap items-center justify-between gap-3">
          <span className="text-xs text-slate-500">
            {changedCount > 0
              ? `Несохранённых изменений: ${changedCount}`
              : "Все изменения сохранены"}
          </span>
          <button type="submit" disabled={saving || changedCount === 0} className={primaryButton}>
            {saving ? (
              <Loader2 className="animate-spin" size={15} aria-hidden="true" />
            ) : (
              <Save size={15} aria-hidden="true" />
            )}
            Сохранить настройки
          </button>
        </div>
      </form>

      <section className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold">
              <DatabaseBackup size={16} aria-hidden="true" />
              Резервные копии
            </h2>
            <p className="mt-1 text-xs text-slate-500">
              Онлайн-копия SQLite с SHA-256. Хранится последних копий:{" "}
              {backups?.retention ?? "—"}. Максимальный размер импорта:{" "}
              {backups ? formatBytes(backups.max_import_bytes) : "—"}.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => void createBackup()}
              disabled={busyBackup !== null}
              className={primaryButton}
            >
              {busyBackup === "create" ? (
                <Loader2 className="animate-spin" size={15} aria-hidden="true" />
              ) : (
                <Archive size={15} aria-hidden="true" />
              )}
              Создать копию
            </button>
            <button
              type="button"
              onClick={() => fileInput.current?.click()}
              disabled={busyBackup !== null}
              className={secondaryButton}
            >
              {busyBackup === "import" ? (
                <Loader2 className="animate-spin" size={13} aria-hidden="true" />
              ) : (
                <Upload size={13} aria-hidden="true" />
              )}
              Импортировать
            </button>
            <input
              ref={fileInput}
              type="file"
              accept=".db,application/octet-stream,application/x-sqlite3"
              onChange={(event) => void importBackup(event)}
              className="hidden"
            />
          </div>
        </div>

        <p className="mt-2 text-[11px] text-slate-500">
          Восстановление двухфазное: после подтверждения копия проверяется и
          применяется при следующем запуске backend. Перед заменой создаётся
          страховочная копия текущей базы.
        </p>

        {backups && backups.items.length === 0 ? (
          <div className="mt-4 rounded-xl border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500 dark:border-slate-700">
            Резервных копий пока нет.
          </div>
        ) : null}

        {backups && backups.items.length > 0 ? (
          <div className="mt-4 overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm dark:divide-slate-800">
              <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500 dark:bg-slate-900">
                <tr>
                  <th className="px-3 py-2">Файл</th>
                  <th className="px-3 py-2">Создана</th>
                  <th className="px-3 py-2">Размер</th>
                  <th className="px-3 py-2">SHA-256</th>
                  <th className="px-3 py-2 text-right">Действия</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white dark:divide-slate-800 dark:bg-slate-950">
                {backups.items.map((backup) => (
                  <tr key={backup.name} className="align-top">
                    <td className="px-3 py-2 text-xs">
                      <div className="font-mono">{backup.name}</div>
                      <div className="text-[10px] text-slate-500">
                        {backup.reason === "manual" ? "вручную" : backup.reason}
                        {backup.original_name ? ` · ${backup.original_name}` : ""}
                      </div>
                    </td>
                    <td className="whitespace-nowrap px-3 py-2 text-xs text-slate-500">
                      {formatDate(backup.created_at)}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2 text-xs text-slate-500">
                      {formatBytes(backup.size)}
                    </td>
                    <td className="px-3 py-2 font-mono text-[10px] text-slate-400">
                      {backup.sha256.slice(0, 16)}…
                    </td>
                    <td className="px-3 py-2">
                      <div className="flex flex-wrap justify-end gap-1.5">
                        <a
                          href={backup.download_url}
                          download
                          className={secondaryButton}
                        >
                          <Download size={13} aria-hidden="true" />
                          Скачать
                        </a>
                        <button
                          type="button"
                          onClick={() => void restoreBackup(backup)}
                          disabled={busyBackup !== null || Boolean(backups.restore_pending)}
                          className={secondaryButton}
                        >
                          {busyBackup === backup.name ? (
                            <Loader2 className="animate-spin" size={13} aria-hidden="true" />
                          ) : (
                            <RotateCcw size={13} aria-hidden="true" />
                          )}
                          Восстановить
                        </button>
                        <button
                          type="button"
                          onClick={() => void deleteBackup(backup)}
                          disabled={busyBackup !== null}
                          className={dangerButton}
                        >
                          <Trash2 size={13} aria-hidden="true" />
                          Удалить
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </section>
    </div>
  );
}
