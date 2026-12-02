import assert from "node:assert/strict";
import test from "node:test";

import { sanitizeDiagnosticReport } from "../src/lib/diagnostics-redaction.mjs";

test("diagnostic copy redacts secret fields, assignments, bearer tokens and URL credentials", () => {
  const report = {
    checks: { status: "ok" },
    settings: { SECRET_KEY: "top-secret-value", timeout: 2 },
    recent_errors: [
      {
        message:
          'request failed password="hidden pass" API_TOKEN=abc123 Bearer eyJhbGci https://admin:pw@example.local/api',
      },
    ],
  };

  const copied = JSON.stringify(sanitizeDiagnosticReport(report));
  assert.match(copied, /"timeout":2/);
  assert.equal((copied.match(/\[REDACTED\]/g) || []).length, 5);
  assert.doesNotMatch(copied, /top-secret-value|hidden pass|abc123|eyJhbGci|admin:pw/);
});
