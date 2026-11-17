"use client";

/**
 * Интерфейс инвентаря хостов.
 *
 * Опасные изменения (хосты, whitelist, выполнение изменяющих команд)
 * создают запрос подтверждения. Секреты передаются отдельным запросом,
 * сразу шифруются на сервере и никогда не возвращаются в ответах.
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";

interface HostInfo {
  id: string;
  name: string;
  address: string;
  kind: string;
  port: number | null;
  username: string | null;
  access_level: string;
  verify_tls: boolean;
  enabled: boolean;
  tags: string[];
  has_secret: boolean;
  has_credential: boolean;
  auth_method: string;
  ssh_fingerprint: string | null;
  winrm_scheme: "http" | "https" | null;
  last_seen_at: string | null;
}

interface HostsInfo {
  total: number;
  enabled: number;
  kinds: string[];
  permissions: string[];
  can_create: boolean;
  can_update: boolean;
  can_delete: boolean;
  can_execute: boolean;
  can_manage_credentials: boolean;
  can_manage_whitelist: boolean;
}

interface WhitelistEntry {
  id: number;
  module_id: string | null;
  host_id: string | null;
  pattern: string;
  description: string;
  access_level: string;
  enabled: boolean;
  created_at: string | null;
}

interface ExecutionOutput {
  stdout: string;
  stderr: string;
  exit_status: number | null;
  truncated: boolean;
  duration_ms: number;
}

interface ExecuteResponse {
  executed: boolean;
  access_level?: string;
  whitelist_id?: number;
  result?: ExecutionOutput;
  confirmation?: {
    id: string;
    status: string;
    access_level: string;
  };
}

interface Props {
  module: {
    id: string;
    name: string;
    version: string;
  };
}

type RequestOptions = Omit<RequestInit, "body"> & { json?: unknown };
type PanelMode = "execute" | "credential" | "trust";

async function request<T>(path: string, init?: RequestOptions): Promise<T> {
  const runtime = window.__HOME_AI__;
  if (!runtime) throw new Error("Runtime приложения не инициализирован");
  return runtime.request<T>(path, init);
}

const EMPTY_FORM = {
  name: "",
  address: "",
  kind: "ssh",
  port: "",
  username: "",
  access_level: "read_only",
  winrm_scheme: "https",
  verify_tls: true,
};

const EMPTY_WHITELIST = {
  pattern: "",
  description: "",
  access_level: "confirm",
  host_id: "",
  enabled: true,
};

const ACCESS_LABELS: Record<string, string> = {
  read_only: "Только чтение",
  confirm: "С подтверждением",
  danger: "Опасный",
};

export default function HostsModule({ module }: Props) {
  const [info, setInfo] = useState<HostsInfo | null>(null);
  const [hosts, setHosts] = useState<HostInfo[]>([]);
  const [whitelist, setWhitelist] = useState<WhitelistEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [whitelistForm, setWhitelistForm] = useState(EMPTY_WHITELIST);

  const [panelMode, setPanelMode] = useState<PanelMode | null>(null);
  const [panelHostId, setPanelHostId] = useState<string | null>(null);
  const [command, setCommand] = useState("");
  const [timeoutSeconds, setTimeoutSeconds] = useState("30");
  const [execution, setExecution] = useState<ExecuteResponse | null>(null);
  const [credentialMethod, setCredentialMethod] = useState<"password" | "key">(
    "password",
  );
  const [credentialValue, setCredentialValue] = useState("");
  const [probeFingerprint, setProbeFingerprint] = useState<string | null>(null);
  const [probeTrusted, setProbeTrusted] = useState(false);

  const panelHost = hosts.find((host) => host.id === panelHostId) ?? null;

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [hostsData, infoData, whitelistData] = await Promise.all([
        request<{ hosts: HostInfo[] }>("/api/hosts"),
        request<HostsInfo>("/api/hosts/info"),
        request<{ entries: WhitelistEntry[] }>("/api/hosts/whitelist"),
      ]);
      setHosts(hostsData.hosts);
      setInfo(infoData);
      setWhitelist(whitelistData.entries);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка загрузки");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  function closePanel() {
    setPanelMode(null);
    setPanelHostId(null);
    setExecution(null);
    setCommand("");
    setCredentialValue("");
    setProbeFingerprint(null);
    setProbeTrusted(false);
  }

  function openPanel(mode: PanelMode, host: HostInfo) {
    setPanelMode(mode);
    setPanelHostId(host.id);
    setExecution(null);
    setCommand("");
    setTimeoutSeconds("30");
    setCredentialMethod(host.auth_method === "key" ? "key" : "password");
    setCredentialValue("");
    setProbeFingerprint(null);
    setProbeTrusted(false);
    setError(null);
    setMessage(null);
  }

  async function createHost(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const port = form.port.trim() ? Number(form.port) : null;
      const confirmation = await request<{ id: string; status: string }>(
        "/api/hosts",
        {
          method: "POST",
          json: {
            name: form.name.trim(),
            address: form.address.trim(),
            kind: form.kind,
            port,
            username: form.username.trim() || null,
            access_level: form.access_level,
            verify_tls: form.verify_tls,
            winrm_scheme: form.winrm_scheme,
            enabled: true,
            tags: [],
          },
        },
      );
      setMessage(
        `Создан запрос ${confirmation.id}. Хост появится после подтверждения.`,
      );
      setForm(EMPTY_FORM);
      setShowForm(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка запроса");
    } finally {
      setBusy(false);
    }
  }

  async function deleteHost(host: HostInfo) {
    if (!window.confirm(`Удалить хост «${host.name}»?`)) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const confirmation = await request<{ id: string; status: string }>(
        `/api/hosts/${encodeURIComponent(host.id)}`,
        { method: "DELETE" },
      );
      setMessage(`Создан запрос на удаление ${confirmation.id}.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка запроса");
    } finally {
      setBusy(false);
    }
  }

  async function submitCredential(event: FormEvent) {
    event.preventDefault();
    if (!panelHost) return;
    if (!credentialValue.trim()) {
      setError("Введите пароль или ключ");
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await request(`/api/hosts/${encodeURIComponent(panelHost.id)}/credential`, {
        method: "PUT",
        json: { auth_method: credentialMethod, value: credentialValue },
      });
      setCredentialValue("");
      setMessage("Учётные данные сохранены в зашифрованном виде.");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка сохранения");
    } finally {
      setBusy(false);
    }
  }

  async function deleteCredential() {
    if (!panelHost) return;
    if (!window.confirm(`Удалить учётные данные хоста «${panelHost.name}»?`)) {
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await request(`/api/hosts/${encodeURIComponent(panelHost.id)}/credential`, {
        method: "DELETE",
      });
      setCredentialValue("");
      setMessage("Учётные данные удалены.");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка удаления");
    } finally {
      setBusy(false);
    }
  }

  async function probeKey() {
    if (!panelHost) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const response = await request<{ fingerprint: string; trusted: boolean }>(
        `/api/hosts/${encodeURIComponent(panelHost.id)}/probe`,
        { method: "POST" },
      );
      setProbeFingerprint(response.fingerprint);
      setProbeTrusted(response.trusted);
      setMessage("Ключ сервера получен. Сверьте отпечаток с устройством.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка проверки ключа");
    } finally {
      setBusy(false);
    }
  }

  async function trustKey() {
    if (!panelHost || !probeFingerprint) return;
    setBusy(true);
    setError(null);
    try {
      await request(`/api/hosts/${encodeURIComponent(panelHost.id)}/trust`, {
        method: "PUT",
        json: { fingerprint: probeFingerprint },
      });
      setProbeTrusted(true);
      setMessage("Отпечаток закреплён. Теперь SSH-команды разрешены.");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка закрепления");
    } finally {
      setBusy(false);
    }
  }

  async function untrustKey() {
    if (!panelHost) return;
    setBusy(true);
    setError(null);
    try {
      await request(`/api/hosts/${encodeURIComponent(panelHost.id)}/trust`, {
        method: "DELETE",
      });
      setProbeTrusted(false);
      setProbeFingerprint(null);
      setMessage("Доверие к SSH-ключу сброшено.");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка сброса");
    } finally {
      setBusy(false);
    }
  }

  async function submitExecution(event: FormEvent) {
    event.preventDefault();
    if (!panelHost) return;
    const timeout = Number(timeoutSeconds);
    if (!Number.isInteger(timeout) || timeout < 1 || timeout > 300) {
      setError("Таймаут должен быть целым числом от 1 до 300 секунд");
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    setExecution(null);
    try {
      const response = await request<ExecuteResponse>(
        `/api/hosts/${encodeURIComponent(panelHost.id)}/execute`,
        {
          method: "POST",
          json: { command, timeout_seconds: timeout },
        },
      );
      setExecution(response);
      if (response.executed) {
        setMessage("Команда выполнена.");
      } else {
        setMessage(
          `Создан запрос ${response.confirmation?.id ?? ""}. Команда выполнится после подтверждения.`,
        );
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка выполнения");
    } finally {
      setBusy(false);
    }
  }

  async function createWhitelist(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const confirmation = await request<{ id: string }>("/api/hosts/whitelist", {
        method: "POST",
        json: {
          pattern: whitelistForm.pattern,
          description: whitelistForm.description,
          access_level: whitelistForm.access_level,
          host_id: whitelistForm.host_id || null,
          enabled: whitelistForm.enabled,
        },
      });
      setMessage(
        `Создан запрос ${confirmation.id}. Шаблон начнёт действовать после подтверждения.`,
      );
      setWhitelistForm(EMPTY_WHITELIST);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка запроса");
    } finally {
      setBusy(false);
    }
  }

  async function toggleWhitelist(entry: WhitelistEntry) {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const confirmation = await request<{ id: string }>(
        `/api/hosts/whitelist/${entry.id}`,
        { method: "PATCH", json: { enabled: !entry.enabled } },
      );
      setMessage(`Создан запрос ${confirmation.id} на изменение шаблона.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка запроса");
    } finally {
      setBusy(false);
    }
  }

  async function deleteWhitelist(entry: WhitelistEntry) {
    if (!window.confirm(`Удалить шаблон «${entry.pattern}»?`)) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const confirmation = await request<{ id: string }>(
        `/api/hosts/whitelist/${entry.id}`,
        { method: "DELETE" },
      );
      setMessage(`Создан запрос ${confirmation.id} на удаление шаблона.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка запроса");
    } finally {
      setBusy(false);
    }
  }

  const field =
    "mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-950";
  const button =
    "rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800";
  const primary =
    "rounded-lg bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-white dark:text-slate-900";
  const danger =
    "rounded-lg border border-red-300 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50 disabled:opacity-50 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950";

  const scopeName = (hostId: string | null) =>
    hostId
      ? (hosts.find((host) => host.id === hostId)?.name ?? "удалённый хост")
      : "все хосты";

  return (
    <section className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{module.name}</h1>
          <p className="mt-1 text-sm text-slate-500">
            Инвентарь устройств, SSH/WinRM-команды и белый список. Секреты
            хранятся в зашифрованном виде и не возвращаются в API.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" onClick={() => void load()} className={button}>
            Обновить
          </button>
          {info?.can_create ? (
            <button
              type="button"
              onClick={() => setShowForm((value) => !value)}
              className={primary}
            >
              {showForm ? "Закрыть" : "Добавить хост"}
            </button>
          ) : null}
        </div>
      </header>

      {error ? (
        <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
          {error}
        </div>
      ) : null}
      {message ? (
        <div className="rounded-lg border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200">
          {message}
        </div>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-3">
        <div className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <div className="text-xs uppercase tracking-wide text-slate-400">Всего</div>
          <div className="mt-1 text-lg font-semibold">{info?.total ?? hosts.length}</div>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <div className="text-xs uppercase tracking-wide text-slate-400">Включено</div>
          <div className="mt-1 text-lg font-semibold">{info?.enabled ?? "…"}</div>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <div className="text-xs uppercase tracking-wide text-slate-400">
            Шаблонов whitelist
          </div>
          <div className="mt-1 text-lg font-semibold">{whitelist.length}</div>
        </div>
      </div>

      {showForm && info?.can_create ? (
        <form
          onSubmit={createHost}
          className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900"
        >
          <h2 className="font-semibold">Новый хост</h2>
          <div className="mt-4 grid gap-4 md:grid-cols-2">
            <label className="text-sm">
              Имя
              <input
                required
                value={form.name}
                onChange={(event) =>
                  setForm({ ...form, name: event.target.value })
                }
                className={field}
              />
            </label>
            <label className="text-sm">
              Адрес
              <input
                required
                placeholder="192.168.1.1"
                value={form.address}
                onChange={(event) =>
                  setForm({ ...form, address: event.target.value })
                }
                className={field}
              />
            </label>
            <label className="text-sm">
              Тип
              <select
                value={form.kind}
                onChange={(event) =>
                  setForm({ ...form, kind: event.target.value })
                }
                className={field}
              >
                <option value="ssh">SSH</option>
                <option value="winrm">WinRM</option>
                <option value="routeros">RouterOS</option>
                <option value="adguard">AdGuard</option>
                <option value="http">HTTP</option>
              </select>
            </label>
            <label className="text-sm">
              Порт
              <input
                type="number"
                min={1}
                max={65535}
                value={form.port}
                onChange={(event) =>
                  setForm({ ...form, port: event.target.value })
                }
                className={field}
              />
            </label>
            <label className="text-sm">
              Пользователь
              <input
                value={form.username}
                onChange={(event) =>
                  setForm({ ...form, username: event.target.value })
                }
                className={field}
              />
            </label>
            {form.kind === "winrm" ? (
              <>
                <label className="text-sm">
                  Схема WinRM
                  <select
                    value={form.winrm_scheme}
                    onChange={(event) =>
                      setForm({ ...form, winrm_scheme: event.target.value })
                    }
                    className={field}
                  >
                    <option value="https">HTTPS (рекомендуется)</option>
                    <option value="http">HTTP (небезопасно)</option>
                  </select>
                </label>
                <label className="flex items-center gap-2 self-end text-sm">
                  <input
                    type="checkbox"
                    checked={form.verify_tls}
                    onChange={(event) =>
                      setForm({ ...form, verify_tls: event.target.checked })
                    }
                  />
                  Проверять TLS-сертификат
                </label>
                {form.winrm_scheme === "http" ? (
                  <p className="text-xs text-red-700 dark:text-red-300 md:col-span-2">
                    HTTP передаёт NTLM-учётные данные и команды без
                    шифрования. Используйте только в доверенной изолированной
                    сети.
                  </p>
                ) : null}
              </>
            ) : null}
            <label className="text-sm">
              Уровень доступа
              <select
                value={form.access_level}
                onChange={(event) =>
                  setForm({ ...form, access_level: event.target.value })
                }
                className={field}
              >
                <option value="read_only">Только чтение</option>
                <option value="confirm">С подтверждением</option>
                <option value="danger">Опасный</option>
              </select>
            </label>
          </div>
          <button type="submit" disabled={busy} className={`mt-4 ${primary}`}>
            {busy ? "Создание запроса…" : "Запросить создание"}
          </button>
        </form>
      ) : null}

      {panelMode && panelHost ? (
        <section className="rounded-xl border border-slate-300 bg-white p-5 dark:border-slate-700 dark:bg-slate-900">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 className="font-semibold">
                {panelMode === "execute"
                  ? "Выполнить команду"
                  : panelMode === "credential"
                    ? "Учётные данные"
                    : "SSH-ключ сервера"}
              </h2>
              <p className="mt-1 text-sm text-slate-500">
                {panelHost.name} · {panelHost.address}
                {panelHost.port ? `:${panelHost.port}` : ""} · {panelHost.kind}
              </p>
            </div>
            <button type="button" onClick={closePanel} className={button}>
              Закрыть
            </button>
          </div>

          {panelMode === "execute" ? (
            <form onSubmit={submitExecution} className="mt-4 space-y-4">
              <label className="block text-sm">
                Команда
                <textarea
                  required
                  rows={3}
                  value={command}
                  onChange={(event) => setCommand(event.target.value)}
                  className={`${field} font-mono`}
                  placeholder="uptime"
                />
              </label>
              <label className="block max-w-xs text-sm">
                Таймаут, секунд
                <input
                  type="number"
                  min={1}
                  max={300}
                  value={timeoutSeconds}
                  onChange={(event) => setTimeoutSeconds(event.target.value)}
                  className={field}
                />
              </label>
              <p className="text-xs text-slate-500">
                Команда должна полностью совпадать с включённым шаблоном
                whitelist. Изменяющие команды выполняются только после
                подтверждения.
              </p>
              <button
                type="submit"
                disabled={busy || !command.trim()}
                className={primary}
              >
                {busy ? "Отправка…" : "Выполнить"}
              </button>

              {execution?.executed && execution.result ? (
                <div className="space-y-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800">
                  <div className="flex flex-wrap gap-3 text-xs text-slate-500">
                    <span>Код: {execution.result.exit_status ?? "—"}</span>
                    <span>Время: {execution.result.duration_ms} мс</span>
                    {execution.result.truncated ? <span>Вывод обрезан</span> : null}
                  </div>
                  {execution.result.stdout ? (
                    <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded bg-slate-950 p-3 text-xs text-slate-100">
                      {execution.result.stdout}
                    </pre>
                  ) : null}
                  {execution.result.stderr ? (
                    <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-words rounded bg-red-950 p-3 text-xs text-red-100">
                      {execution.result.stderr}
                    </pre>
                  ) : null}
                </div>
              ) : null}

              {execution && !execution.executed ? (
                <p className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100">
                  Запрос {execution.confirmation?.id} ожидает подтверждения
                  (уровень {execution.confirmation?.access_level}).
                </p>
              ) : null}
            </form>
          ) : null}

          {panelMode === "credential" ? (
            <form onSubmit={submitCredential} className="mt-4 space-y-4">
              <label className="block max-w-xs text-sm">
                Способ входа
                <select
                  value={credentialMethod}
                  onChange={(event) =>
                    setCredentialMethod(event.target.value as "password" | "key")
                  }
                  className={field}
                  disabled={panelHost.kind !== "ssh"}
                >
                  <option value="password">Пароль</option>
                  {panelHost.kind === "ssh" ? (
                    <option value="key">Закрытый ключ SSH</option>
                  ) : null}
                </select>
              </label>
              <label className="block text-sm">
                {credentialMethod === "key" ? "Закрытый ключ" : "Пароль"}
                <textarea
                  required
                  rows={credentialMethod === "key" ? 6 : 2}
                  value={credentialValue}
                  onChange={(event) => setCredentialValue(event.target.value)}
                  className={`${field} font-mono`}
                  autoComplete="new-password"
                />
              </label>
              <p className="text-xs text-slate-500">
                Значение сразу шифруется. Оно не попадает в подтверждения,
                аудит и ответы API. Парольная фраза для ключа не сохраняется.
              </p>
              <div className="flex flex-wrap gap-2">
                <button type="submit" disabled={busy} className={primary}>
                  {busy ? "Сохранение…" : "Сохранить"}
                </button>
                {panelHost.has_credential ? (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void deleteCredential()}
                    className={danger}
                  >
                    Удалить учётные данные
                  </button>
                ) : null}
              </div>
              <p className="text-xs text-slate-500">
                Текущий способ: {panelHost.auth_method}.{" "}
                {panelHost.has_credential ? "Секрет задан." : "Секрет не задан."}
              </p>
            </form>
          ) : null}

          {panelMode === "trust" ? (
            <div className="mt-4 space-y-4">
              <p className="text-sm text-slate-500">
                Перед первой SSH-командой закрепите отпечаток ключа сервера.
                Сверьте его с устройством или его консолью.
              </p>
              <div className="rounded-lg border border-slate-200 p-3 text-sm dark:border-slate-800">
                <div className="text-xs uppercase tracking-wide text-slate-400">
                  Текущий закреплённый отпечаток
                </div>
                <div className="mt-1 break-all font-mono text-xs">
                  {panelHost.ssh_fingerprint ?? "не задан"}
                </div>
              </div>
              {probeFingerprint ? (
                <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm dark:border-amber-900 dark:bg-amber-950">
                  <div className="text-xs uppercase tracking-wide opacity-70">
                    Отпечаток, полученный от сервера
                  </div>
                  <div className="mt-1 break-all font-mono text-xs">
                    {probeFingerprint}
                  </div>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={busy || probeTrusted}
                      onClick={() => void trustKey()}
                      className={primary}
                    >
                      {probeTrusted ? "Уже закреплён" : "Доверять отпечатку"}
                    </button>
                  </div>
                </div>
              ) : null}
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void probeKey()}
                  className={button}
                >
                  {busy ? "Проверка…" : "Проверить ключ сервера"}
                </button>
                {panelHost.ssh_fingerprint ? (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void untrustKey()}
                    className={danger}
                  >
                    Сбросить доверие
                  </button>
                ) : null}
              </div>
            </div>
          ) : null}
        </section>
      ) : null}

      <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
        <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
          <thead className="bg-slate-50 dark:bg-slate-900">
            <tr>
              {["Имя", "Адрес", "Тип", "Доступ", "Учётные данные", "Статус", ""].map(
                (title) => (
                  <th
                    key={title || "actions"}
                    className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wide text-slate-500"
                  >
                    {title}
                  </th>
                ),
              )}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {hosts.map((host) => (
              <tr key={host.id}>
                <td className="px-4 py-3">
                  <div className="font-medium">{host.name}</div>
                  {host.tags.length > 0 ? (
                    <div className="mt-1 text-[11px] text-slate-400">
                      {host.tags.join(", ")}
                    </div>
                  ) : null}
                </td>
                <td className="px-4 py-3 font-mono text-xs">
                  {host.address}
                  {host.port ? `:${host.port}` : ""}
                  {host.kind === "winrm" ? (
                    <div className="mt-1 font-sans text-[11px] text-slate-400">
                      {host.winrm_scheme ?? "https"}
                      {host.verify_tls ? " · TLS проверяется" : " · TLS не проверяется"}
                    </div>
                  ) : null}
                </td>
                <td className="px-4 py-3">{host.kind}</td>
                <td className="px-4 py-3 font-mono text-xs">
                  {host.access_level}
                </td>
                <td className="px-4 py-3 text-xs">
                  {host.has_credential ? (
                    <span className="text-emerald-600 dark:text-emerald-300">
                      заданы ({host.auth_method})
                    </span>
                  ) : (
                    <span className="text-slate-400">нет</span>
                  )}
                  {host.kind === "ssh" ? (
                    <div className="mt-1 text-[11px]">
                      {host.ssh_fingerprint ? (
                        <span className="text-emerald-600 dark:text-emerald-300">
                          ключ закреплён
                        </span>
                      ) : (
                        <span className="text-amber-600 dark:text-amber-300">
                          ключ не закреплён
                        </span>
                      )}
                    </div>
                  ) : null}
                </td>
                <td className="px-4 py-3">
                  <span
                    className={
                      host.enabled
                        ? "rounded-full border border-emerald-300 bg-emerald-50 px-2 py-0.5 text-[11px] text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200"
                        : "rounded-full border border-slate-300 bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
                    }
                  >
                    {host.enabled ? "включён" : "выключен"}
                  </span>
                </td>
                <td className="px-4 py-3">
                  <div className="flex flex-wrap justify-end gap-2">
                    {info?.can_execute &&
                    host.enabled &&
                    (host.kind === "ssh" || host.kind === "winrm") ? (
                      <button
                        type="button"
                        onClick={() => openPanel("execute", host)}
                        className="rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
                      >
                        Команда
                      </button>
                    ) : null}
                    {info?.can_manage_credentials &&
                    (host.kind === "ssh" || host.kind === "winrm") ? (
                      <button
                        type="button"
                        onClick={() => openPanel("credential", host)}
                        className="rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
                      >
                        Доступ
                      </button>
                    ) : null}
                    {info?.can_manage_credentials && host.kind === "ssh" ? (
                      <button
                        type="button"
                        onClick={() => openPanel("trust", host)}
                        className="rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
                      >
                        SSH-ключ
                      </button>
                    ) : null}
                    {info?.can_delete ? (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void deleteHost(host)}
                        className={danger}
                      >
                        Удалить
                      </button>
                    ) : null}
                  </div>
                </td>
              </tr>
            ))}
            {!loading && hosts.length === 0 ? (
              <tr>
                <td colSpan={7} className="px-4 py-8 text-center text-slate-500">
                  Хосты ещё не добавлены.
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
      {loading ? <p className="text-sm text-slate-500">Загрузка…</p> : null}

      <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <div>
          <h2 className="font-semibold">Белый список команд</h2>
          <p className="mt-1 text-sm text-slate-500">
            Команда выполняется, только если целиком совпадает с одним из
            включённых шаблонов. Изменения шаблонов проходят через
            подтверждение.
          </p>
        </div>

        {info?.can_manage_whitelist ? (
          <form onSubmit={createWhitelist} className="space-y-3">
            <div className="grid gap-3 md:grid-cols-2">
              <label className="text-sm">
                Регулярное выражение
                <input
                  required
                  value={whitelistForm.pattern}
                  onChange={(event) =>
                    setWhitelistForm({
                      ...whitelistForm,
                      pattern: event.target.value,
                    })
                  }
                  className={`${field} font-mono`}
                  placeholder="^uptime$"
                />
              </label>
              <label className="text-sm">
                Описание
                <input
                  value={whitelistForm.description}
                  onChange={(event) =>
                    setWhitelistForm({
                      ...whitelistForm,
                      description: event.target.value,
                    })
                  }
                  className={field}
                />
              </label>
              <label className="text-sm">
                Область действия
                <select
                  value={whitelistForm.host_id}
                  onChange={(event) =>
                    setWhitelistForm({
                      ...whitelistForm,
                      host_id: event.target.value,
                    })
                  }
                  className={field}
                >
                  <option value="">Все хосты</option>
                  {hosts.map((host) => (
                    <option key={host.id} value={host.id}>
                      {host.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-sm">
                Уровень доступа
                <select
                  value={whitelistForm.access_level}
                  onChange={(event) =>
                    setWhitelistForm({
                      ...whitelistForm,
                      access_level: event.target.value,
                    })
                  }
                  className={field}
                >
                  <option value="read_only">Только чтение</option>
                  <option value="confirm">С подтверждением</option>
                  <option value="danger">Опасный</option>
                </select>
              </label>
            </div>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={whitelistForm.enabled}
                onChange={(event) =>
                  setWhitelistForm({
                    ...whitelistForm,
                    enabled: event.target.checked,
                  })
                }
              />
              Включён
            </label>
            <button
              type="submit"
              disabled={busy || !whitelistForm.pattern.trim()}
              className={primary}
            >
              {busy ? "Отправка…" : "Запросить добавление"}
            </button>
          </form>
        ) : null}

        <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
          <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
            <thead className="bg-slate-50 dark:bg-slate-900">
              <tr>
                {["Шаблон", "Область", "Уровень", "Статус", ""].map((title) => (
                  <th
                    key={title || "actions"}
                    className="px-3 py-2 text-left text-xs font-semibold uppercase tracking-wide text-slate-500"
                  >
                    {title}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {whitelist.map((entry) => (
                <tr key={entry.id}>
                  <td className="px-3 py-2">
                    <code className="break-all text-xs">{entry.pattern}</code>
                    {entry.description ? (
                      <div className="mt-1 text-[11px] text-slate-400">
                        {entry.description}
                      </div>
                    ) : null}
                  </td>
                  <td className="px-3 py-2 text-xs">{scopeName(entry.host_id)}</td>
                  <td className="px-3 py-2 font-mono text-xs">
                    {entry.access_level}
                  </td>
                  <td className="px-3 py-2">
                    <span
                      className={
                        entry.enabled
                          ? "rounded-full border border-emerald-300 bg-emerald-50 px-2 py-0.5 text-[11px] text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200"
                          : "rounded-full border border-slate-300 bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
                      }
                    >
                      {entry.enabled ? "включён" : "выключен"}
                    </span>
                  </td>
                  <td className="px-3 py-2">
                    {info?.can_manage_whitelist ? (
                      <div className="flex flex-wrap justify-end gap-2">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void toggleWhitelist(entry)}
                          className="rounded-lg border border-slate-300 px-2 py-1 text-xs font-medium hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
                        >
                          {entry.enabled ? "Выключить" : "Включить"}
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void deleteWhitelist(entry)}
                          className={danger}
                        >
                          Удалить
                        </button>
                      </div>
                    ) : null}
                  </td>
                </tr>
              ))}
              {whitelist.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-3 py-6 text-center text-slate-500">
                    Шаблоны ещё не добавлены. Выполнение команд запрещено.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      </section>

      <p className="text-xs text-slate-500">
        {info?.can_execute
          ? `Доступные уровни: ${Object.keys(ACCESS_LABELS).join(", ")}.`
          : "У вашей роли нет права на выполнение команд."}
      </p>
    </section>
  );
}
