/**
 * Единый клиент API.
 *
 * - работает только с relative-путями /api/... (same-origin);
 * - автоматически добавляет CSRF-заголовок для небезопасных методов;
 * - разбирает RFC 7807 problem+json;
 * - никогда не кеширует ответы.
 */

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details?: Record<string, unknown>;
  readonly correlationId?: string;

  constructor(
    status: number,
    message: string,
    options: {
      code?: string;
      details?: Record<string, unknown>;
      correlationId?: string;
    } = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = options.code ?? "HTTP_ERROR";
    this.details = options.details;
    this.correlationId = options.correlationId;
  }
}

export interface ApiOptions extends Omit<RequestInit, "body"> {
  json?: unknown;
  body?: BodyInit | null;
}

let csrfToken: string | null = null;

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
  if (typeof window !== "undefined") {
    if (token) {
      window.__HOME_AI_CSRF__ = token;
    } else {
      delete window.__HOME_AI_CSRF__;
    }
  }
}

function unsafeMethod(method: string): boolean {
  return !["GET", "HEAD", "OPTIONS"].includes(method.toUpperCase());
}

function problemMessage(payload: unknown, status: number): string {
  if (payload && typeof payload === "object") {
    const detail = (payload as Record<string, unknown>).detail;
    if (typeof detail === "string" && detail.trim()) return detail;
    const title = (payload as Record<string, unknown>).title;
    if (typeof title === "string" && title.trim()) return title;
  }
  return `Ошибка запроса (${status})`;
}

export async function apiRequest<T>(
  path: string,
  options: ApiOptions = {},
): Promise<T> {
  if (!path.startsWith("/api/")) {
    throw new Error("apiRequest разрешён только для путей /api/");
  }

  const headers = new Headers(options.headers);
  headers.set("Accept", "application/json");
  const method = (options.method ?? "GET").toUpperCase();
  if (unsafeMethod(method)) {
    const token =
      csrfToken ??
      (typeof window !== "undefined" ? window.__HOME_AI_CSRF__ ?? null : null);
    if (token) headers.set("X-CSRF-Token", token);
  }

  let body = options.body;
  if (options.json !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(options.json);
  }

  let response: Response;
  try {
    response = await fetch(path, {
      ...options,
      method,
      headers,
      body,
      credentials: "include",
      cache: "no-store",
    });
  } catch {
    throw new ApiError(0, "Нет связи с сервером", { code: "NETWORK_ERROR" });
  }

  const contentType = response.headers.get("content-type") ?? "";
  let payload: unknown = null;
  if (response.status !== 204) {
    if (contentType.includes("json")) {
      payload = await response.json().catch(() => null);
    } else {
      payload = await response.text().catch(() => null);
    }
  }

  if (!response.ok) {
    const problem =
      payload && typeof payload === "object"
        ? (payload as Record<string, unknown>)
        : {};
    throw new ApiError(response.status, problemMessage(payload, response.status), {
      code: typeof problem.code === "string" ? problem.code : "HTTP_ERROR",
      details:
        problem.details && typeof problem.details === "object"
          ? (problem.details as Record<string, unknown>)
          : undefined,
      correlationId:
        typeof problem.correlation_id === "string"
          ? problem.correlation_id
          : undefined,
    });
  }

  return payload as T;
}

/**
 * Публикует минимальный runtime для несвязанных ESM-бандлов модулей.
 * React публикует ModuleRegistry, здесь — только API-клиент.
 */
export function installModuleRuntime(): void {
  if (typeof window === "undefined") return;
  window.__HOME_AI__ = {
    request: apiRequest,
    setCsrfToken,
  };
}