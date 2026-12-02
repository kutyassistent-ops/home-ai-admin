-- Цели мониторинга и история проверок.
-- Временные метки хранятся в UTC в формате ISO 8601 с миллисекундами,
-- чтобы текстовое сравнение в SQLite было корректным.

CREATE TABLE IF NOT EXISTS uptime_targets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('http', 'tcp', 'ping')),
    target TEXT NOT NULL,
    port INTEGER,
    method TEXT NOT NULL DEFAULT 'GET' CHECK (method IN ('GET', 'HEAD')),
    expected_status TEXT NOT NULL DEFAULT '200-399',
    interval_seconds INTEGER NOT NULL DEFAULT 60
        CHECK (interval_seconds BETWEEN 15 AND 86400),
    timeout_seconds INTEGER NOT NULL DEFAULT 10
        CHECK (timeout_seconds BETWEEN 1 AND 60),
    verify_tls INTEGER NOT NULL DEFAULT 1 CHECK (verify_tls IN (0, 1)),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    next_check_at TEXT NOT NULL,
    last_checked_at TEXT,
    last_status TEXT NOT NULL DEFAULT 'unknown'
        CHECK (last_status IN ('up', 'down', 'unknown')),
    last_latency_ms INTEGER,
    last_status_code INTEGER,
    last_error TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_uptime_targets_name
    ON uptime_targets (name COLLATE NOCASE);

CREATE INDEX IF NOT EXISTS ix_uptime_targets_due
    ON uptime_targets (enabled, next_check_at);

CREATE TABLE IF NOT EXISTS uptime_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_id TEXT NOT NULL
        REFERENCES uptime_targets(id) ON DELETE CASCADE,
    checked_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('up', 'down')),
    latency_ms INTEGER,
    status_code INTEGER,
    error TEXT
);

CREATE INDEX IF NOT EXISTS ix_uptime_checks_target_time
    ON uptime_checks (target_id, checked_at DESC);

CREATE INDEX IF NOT EXISTS ix_uptime_checks_time
    ON uptime_checks (checked_at);
