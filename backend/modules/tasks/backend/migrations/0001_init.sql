-- Папки и задачи канбан-доски.
-- Временные метки хранятся в UTC в формате ISO 8601 с миллисекундами,
-- чтобы текстовое сравнение сроков в SQLite было корректным.

CREATE TABLE IF NOT EXISTS task_folders (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
    name_key TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '' CHECK (length(description) <= 1000),
    color TEXT NOT NULL DEFAULT 'sky'
        CHECK (color IN ('sky', 'emerald', 'violet', 'amber', 'rose', 'slate')),
    position INTEGER NOT NULL DEFAULT 0,
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_task_folders_name_key
    ON task_folders(name_key);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    folder_id TEXT NOT NULL REFERENCES task_folders(id) ON DELETE CASCADE,
    title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    description TEXT NOT NULL DEFAULT '' CHECK (length(description) <= 5000),
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'in_progress', 'testing', 'done')),
    priority TEXT NOT NULL DEFAULT 'normal'
        CHECK (priority IN ('low', 'normal', 'high')),
    position INTEGER NOT NULL DEFAULT 0,
    scheduled_at TEXT,
    due_at TEXT,
    completed_at TEXT,
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_tasks_folder_status
    ON tasks(folder_id, status, position);
CREATE INDEX IF NOT EXISTS ix_tasks_due_at
    ON tasks(due_at);
