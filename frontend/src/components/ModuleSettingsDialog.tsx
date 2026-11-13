"use client";

/**
 * Диалог настроек модуля.
 *
 * Секреты никогда не приходят с сервера: показываем только флаг is_set.
 * Пустое поле секрета означает «не менять». Остальные значения
 * отправляются одним PUT, сервер проверяет типы по манифесту.
 */

import { useEffect, useState, type FormEvent } from "react";
import { Loader2, X } from "lucide-react";

import { apiRequest } from "@/lib/api";
import type { ModuleInfo } from "@/lib/module-types";

interface SettingValue {
  key: string;
  type: "string" | "integer" | "number" | "boolean" | "json" | "secret";
  label: string;
  description: string;
  required: boolean;
  is_set: boolean;
  value: unknown;
}

interface Draft {
  [key: string]: string | boolean;
}

interface Props {
  module: ModuleInfo;
  onClose: () => void;
  onSaved?: () => void;
}

function toDraft(settings: SettingValue[]): Draft {
  const draft: Draft = {};
  for (const setting of settings) {
    if (setting.type === "boolean") {
      draft[setting.key] = Boolean(setting.value);
    } else if (setting.type === "json") {
      draft[setting.key] =
        setting.value === null || setting.value === undefined
          ? ""
          : JSON.stringify(setting.value, null, 2);
    } else if (setting.type === "secret") {
      draft[setting.key] = "";
    } else {
      draft[setting.key] =
        setting.value === null || setting.value === undefined
          ? ""
          : String(setting.value);
    }
  }
  return draft;
}

export function ModuleSettingsDialog({ module, onClose, onSaved }: Props) {
  const [settings, setSettings] = useState<SettingValue[] | null>(null);
  const [draft, setDraft] = useState<Draft>({});
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    apiRequest<{ settings: SettingValue[] }>(
      `/api/modules/${encodeURIComponent(module.id)}/settings`,
    )
      .then((data) => {
        if (cancelled) return;
        setSettings(data.settings);
        setDraft(toDraft(data.settings));
      })
      .catch((cause: unknown) => {
        if (!cancelled) {
          setError(cause instanceof Error ? cause.message : "Ошибка загрузки");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [module.id]);

  function update(key: string, value: string | boolean) {
    setDraft((current) => ({ ...current, [key]: value }));
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!settings) return;
    setSaving(true);
    setError(null);

    const values: Record<string, unknown> = {};
    try {
      for (const setting of settings) {
        const raw = draft[setting.key];
        if (setting.type === "secret") {
          const secret = String(raw ?? "");
          if (secret.trim()) values[setting.key] = secret;
          continue;
        }
        if (setting.type === "boolean") {
          values[setting.key] = Boolean(raw);
          continue;
        }
        const text = String(raw ?? "");
        if (setting.type === "integer") {
          if (!text.trim()) {
            if (setting.required) throw new Error(`${setting.label}: обязательное поле`);
            values[setting.key] = null;
            continue;
          }
          const parsed = Number(text);
          if (!Number.isInteger(parsed)) {
            throw new Error(`${setting.label}: ожидается целое число`);
          }
          values[setting.key] = parsed;
        } else if (setting.type === "number") {
          if (!text.trim()) {
            if (setting.required) throw new Error(`${setting.label}: обязательное поле`);
            values[setting.key] = null;
            continue;
          }
          const parsed = Number(text);
          if (!Number.isFinite(parsed)) {
            throw new Error(`${setting.label}: ожидается число`);
          }
          values[setting.key] = parsed;
        } else if (setting.type === "json") {
          if (!text.trim()) {
            if (setting.required) throw new Error(`${setting.label}: обязательное поле`);
            values[setting.key] = null;
            continue;
          }
          try {
            values[setting.key] = JSON.parse(text);
          } catch {
            throw new Error(`${setting.label}: некорректный JSON`);
          }
        } else {
          if (!text.trim() && setting.required) {
            throw new Error(`${setting.label}: обязательное поле`);
          }
          values[setting.key] = text;
        }
      }

      const response = await apiRequest<{ settings: SettingValue[] }>(
        `/api/modules/${encodeURIComponent(module.id)}/settings`,
        { method: "PUT", json: { values } },
      );
      setSettings(response.settings);
      setDraft(toDraft(response.settings));
      onSaved?.();
      onClose();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка сохранения");
    } finally {
      setSaving(false);
    }
  }

  const field =
    "mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-950";

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-slate-950/50 p-4 sm:p-8"
      role="dialog"
      aria-modal="true"
      aria-label={`Настройки модуля ${module.name}`}
    >
      <div className="w-full max-w-2xl rounded-2xl border border-slate-200 bg-white shadow-xl dark:border-slate-800 dark:bg-slate-900">
        <header className="flex items-start justify-between gap-4 border-b border-slate-200 p-5 dark:border-slate-800">
          <div>
            <h2 className="font-semibold">Настройки: {module.name}</h2>
            <p className="mt-1 text-xs text-slate-500">
              Изменения применяются сразу и записываются в аудит.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </header>

        <form onSubmit={save} className="space-y-5 p-5">
          {error ? (
            <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
              {error}
            </div>
          ) : null}

          {!settings ? (
            <div className="flex items-center gap-2 text-sm text-slate-500">
              <Loader2 className="animate-spin" size={16} aria-hidden="true" />
              Загрузка настроек…
            </div>
          ) : settings.length === 0 ? (
            <p className="text-sm text-slate-500">У модуля нет настроек.</p>
          ) : (
            settings.map((setting) => (
              <div key={setting.key}>
                <label className="block text-sm font-medium">
                  {setting.label || setting.key}
                  {setting.required ? (
                    <span className="ml-1 text-red-500" aria-hidden="true">
                      *
                    </span>
                  ) : null}
                </label>
                {setting.description ? (
                  <p className="mt-0.5 text-xs text-slate-500">
                    {setting.description}
                  </p>
                ) : null}

                {setting.type === "boolean" ? (
                  <label className="mt-2 inline-flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={Boolean(draft[setting.key])}
                      onChange={(event) =>
                        update(setting.key, event.target.checked)
                      }
                      className="h-4 w-4 rounded border-slate-300"
                    />
                    Включено
                  </label>
                ) : setting.type === "json" ? (
                  <textarea
                    rows={5}
                    value={String(draft[setting.key] ?? "")}
                    onChange={(event) =>
                      update(setting.key, event.target.value)
                    }
                    className={`${field} font-mono text-xs`}
                  />
                ) : setting.type === "secret" ? (
                  <input
                    type="password"
                    autoComplete="new-password"
                    placeholder={setting.is_set ? "Секрет задан — оставьте пустым" : "Не задан"}
                    value={String(draft[setting.key] ?? "")}
                    onChange={(event) =>
                      update(setting.key, event.target.value)
                    }
                    className={field}
                  />
                ) : (
                  <input
                    type={
                      setting.type === "integer" || setting.type === "number"
                        ? "number"
                        : "text"
                    }
                    step={setting.type === "integer" ? 1 : "any"}
                    value={String(draft[setting.key] ?? "")}
                    onChange={(event) =>
                      update(setting.key, event.target.value)
                    }
                    className={field}
                  />
                )}
              </div>
            ))
          )}

          <div className="flex justify-end gap-2 border-t border-slate-200 pt-4 dark:border-slate-800">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
            >
              Отмена
            </button>
            <button
              type="submit"
              disabled={saving || !settings}
              className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-white dark:text-slate-900"
            >
              {saving ? "Сохранение…" : "Сохранить"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
