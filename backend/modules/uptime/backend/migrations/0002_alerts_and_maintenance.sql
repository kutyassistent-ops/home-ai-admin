-- Настройки предупреждений и окна обслуживания. Все поля добавляются
-- без изменения существующих целей и истории проверок.

ALTER TABLE uptime_targets
    ADD COLUMN tls_warning_days INTEGER NOT NULL DEFAULT 30;

ALTER TABLE uptime_targets
    ADD COLUMN latency_warning_ms INTEGER;

ALTER TABLE uptime_targets
    ADD COLUMN maintenance_start_at TEXT;

ALTER TABLE uptime_targets
    ADD COLUMN maintenance_end_at TEXT;

ALTER TABLE uptime_targets
    ADD COLUMN notification_cooldown_seconds INTEGER NOT NULL DEFAULT 300;

ALTER TABLE uptime_targets
    ADD COLUMN last_warning TEXT;

ALTER TABLE uptime_targets
    ADD COLUMN last_tls_expires_at TEXT;

ALTER TABLE uptime_targets
    ADD COLUMN last_tls_days_remaining INTEGER;

ALTER TABLE uptime_targets
    ADD COLUMN last_notified_state TEXT;

ALTER TABLE uptime_targets
    ADD COLUMN last_notification_at TEXT;

ALTER TABLE uptime_checks
    ADD COLUMN warning TEXT;

ALTER TABLE uptime_checks
    ADD COLUMN tls_expires_at TEXT;

ALTER TABLE uptime_checks
    ADD COLUMN tls_days_remaining INTEGER;

-- Совпадающее исходное состояние сохраняет прежнюю логику переходов и не
-- создаёт повторное уведомление при первом тике после обновления.
UPDATE uptime_targets
SET last_notified_state = CASE
    WHEN last_status IN ('up', 'down') THEN last_status
    ELSE 'unknown'
END;
