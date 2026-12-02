const SECRET_KEY =
  /(?:password|passwd|secret|token|api[_-]?key|authorization|cookie|credential)/i;
const SECRET_ASSIGNMENT =
  /((?<![\w-])[\w.-]*(?:password|passwd|secret|token|api[_-]?key|authorization|cookie|credential)[\w.-]*["']?\s*[:=]\s*)("[^"]*"|'[^']*'|[^,\s;}\]]+)/gi;
const BEARER = /(\bBearer\s+)[A-Za-z0-9._~+/-]+=*/gi;
const URL_CREDENTIALS = /([a-z][a-z0-9+.-]*:\/\/)[^/@\s:]+(?::[^/@\s]*)?@/gi;

function redactText(value) {
  return value
    .replace(SECRET_ASSIGNMENT, (_match, prefix, rawValue) => {
      const quote = rawValue[0] === '"' || rawValue[0] === "'" ? rawValue[0] : "";
      return `${prefix}${quote}[REDACTED]${quote}`;
    })
    .replace(BEARER, "$1[REDACTED]")
    .replace(URL_CREDENTIALS, "$1[REDACTED]@");
}

/** Redacts secret-shaped fields and values before a diagnostic report is copied. */
export function sanitizeDiagnosticReport(value) {
  if (Array.isArray(value)) {
    return value.map((item) => sanitizeDiagnosticReport(item));
  }
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [
        key,
        SECRET_KEY.test(key) ? "[REDACTED]" : sanitizeDiagnosticReport(item),
      ]),
    );
  }
  return typeof value === "string" ? redactText(value) : value;
}
