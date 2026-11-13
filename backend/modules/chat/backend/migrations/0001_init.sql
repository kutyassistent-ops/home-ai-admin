-- Служебное состояние модуля чата.
-- Реальные таблицы сообщений живут в ядре (messages/chats),
-- здесь только небольшие модульные метаданные.
CREATE TABLE IF NOT EXISTS chat_module_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    last_cleared_at TEXT
);

INSERT OR IGNORE INTO chat_module_state (id) VALUES (1);