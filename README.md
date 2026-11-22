# Home AI Admin

Локальная веб-админка домашней сети с ИИ-помощником. Всё работает на своём
железе: без облачных сервисов, телеметрии и внешних API.

## Возможности

- **Модульная архитектура.** Модуль — каталог с манифестом, backend-роутером,
  миграциями и frontend-бандлом. Включение и выключение меняют вкладки и API
  без перезапуска процесса.
- **Чат с локальной моделью** через Ollama: потоковые ответы (SSE), история
  диалогов в SQLite, удаление только через подтверждение.
- **Подтверждения опасных действий.** Любое изменение состояния проходит
  через единый шлюз с TTL и защитой от повторного выполнения.
- **Аудит.** Кто, что, когда, с каким результатом; `audit_log` защищён
  триггерами SQLite от изменения и удаления.
- **Разграничение прав.** Роли `admin`, `operator`, `viewer`, проверка
  разрешений на каждом маршруте.
- **Единая оболочка.** Модули и основные разделы — в постоянной левой панели;
  обзорный дашборд показывает состояние системы, очередь подтверждений и
  последние события аудита. Поиск по приложению открывается по `Ctrl+K`,
  тема (светлая/тёмная/системная) запоминается в браузере.
- **Секреты** шифруются Fernet и не возвращаются через API.
- **Локальный стек:** FastAPI, Next.js, SQLite (WAL), Ollama, MikroTik
  RouterOS 7 REST, AdGuard Home REST. MCP-адаптеры (AdGuard, filesystem)
  запланированы и пока не входят в MVP.

## Быстрый старт (Windows / Linux / macOS)

Требования: Python 3.12+, Node.js 20+ (для frontend), Ollama — по желанию.

```powershell
# 1. Виртуальное окружение
python -m venv .venv
.venv\Scripts\activate            # Linux/macOS: source .venv/bin/activate

# 2. Зависимости
pip install -r backend/requirements.txt -r backend/requirements-dev.txt

# 3. Конфигурация
Copy-Item .env.example .env       # Linux/macOS: cp .env.example .env
# Сгенерируйте ключи и впишите в .env:
python -c "import secrets; print(secrets.token_urlsafe(48))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

# 4. Backend (из корня проекта!)
python -m backend.main
```

Backend: <http://127.0.0.1:8000>. При первом запуске в лог печатается
`SETUP_TOKEN` — откройте `/setup` и создайте администратора. Если пользователи
уже есть, токен не нужен.

Frontend:

```powershell
cd frontend
npm install
npm run dev
```

Откройте <http://127.0.0.1:3000>. Next.js проксирует `/api/*` и
`/module-assets/*` на backend, поэтому отдельный CORS не нужен.

## Docker Compose

```powershell
Copy-Item .env.example .env
# Задайте SECRET_KEY, SECRETS_ENCRYPTION_KEY и APP_ENV=production.
docker compose up --build
```

Приложение: <http://127.0.0.1:8080>. Caddy обслуживает единый origin и
отключает буферизацию SSE.

> **Один worker.** MVP рассчитан на один процесс Uvicorn: SQLite + фоновые
> задачи в общем event loop. Не увеличивайте `--workers` без перехода на
> внешнюю БД и распределённые блокировки.

## Структура проекта

```text
backend/
  main.py                 # FastAPI, lifespan, middleware, обработчики ошибок
  api/routers/            # auth, modules, confirmations, audit, settings, health
  core/                   # загрузчик модулей, реестр, безопасность, БД, аудит
  modules/<id>/           # подключаемые модули
    manifest.json
    backend/router.py
    backend/migrations/*.sql
    frontend/manifest.json
    frontend/src/index.tsx
frontend/
  src/app/                # страницы Next.js
  src/components/         # оболочка, ModuleRegistry, AuthProvider
  scripts/build-modules.mjs
data/app.db               # SQLite (не коммитится)
```

## Модули

Базовая поставка:

| Модуль | Состояние | Что уже работает |
| --- | --- | --- |
| `chat` | Работает | Ollama SSE, история в `chats`/`messages`, удаление чата и очистка истории через подтверждение |
| `rag` | Работает | загрузка документов, чанкинг, эмбеддинги Ollama, поиск по косинусу; запись/удаление через подтверждение |
| `hosts` | Работает | инвентарь, зашифрованные учётные данные, SSH/WinRM-команды, whitelist, закрепление SSH-ключа; CRUD и изменения whitelist через подтверждение |
| `mikrotik` | Работает | RouterOS 7 REST: информация, интерфейсы; перезагрузка через подтверждение |
| `adguard` | Работает | AdGuard Home REST: статус, статистика, фильтры; включение защиты через подтверждение |

`core`, `audit` и `confirm` — это сервисы ядра, а не подключаемые модули:
реестр модулей, журнал аудита и шлюз подтверждений доступны всегда.

### Выполнение команд на хостах

Модуль `hosts` поддерживает SSH (`asyncssh`) и WinRM (`pywinrm`).
Порядок безопасной настройки:

1. Создайте хост с типом `ssh` или `winrm` и укажите пользователя.
2. Для SSH проверьте ключ сервера и закрепите отпечаток `SHA256:...`.
   Проверка не требует сохранённых учётных данных и не отправляет их
   серверу. Ключ проверяется до аутентификации, поэтому пароль не
   уходит серверу с подменённым ключом. Закрепить можно только отпечаток,
   полученный этой проверкой за последние 5 минут; запись одноразовая и
   привязана к адресу и порту. Без закреплённого отпечатка выполнение
   запрещено.
3. Задайте пароль или закрытый SSH-ключ в разделе «Доступ». Значение
   шифруется Fernet и не возвращается через API. SSH использует только
   этот секрет: ssh-agent, ключи по умолчанию и `~/.ssh/config` не
   применяются.
4. Добавьте шаблон whitelist (регулярное выражение, полное совпадение).
   Шаблон и его изменения проходят через подтверждение. Изменять можно
   только шаблоны модуля `hosts`.
5. Команда выполняется напрямую только при `read_only`-хосте и
   `read_only`-шаблоне. Остальные случаи создают подтверждение; на
   `danger`-хосте подтверждается даже чтение. Подтверждение привязано к
   адресу, порту, пользователю, ключу и шаблону whitelist: после их
   изменения команду нужно запросить заново.

Для WinRM по умолчанию используется HTTPS (порт 5986). HTTP (5985)
включается только явным выбором схемы и передаёт NTLM-учётные данные
без шифрования. При смене адреса, порта, типа или пользователя хоста
сохранённые секрет и SSH-отпечаток очищаются.

Ограничения: парольная фраза SSH-ключа не поддерживается, вывод команды
ограничивается 64 КиБ на поток уже после получения от адаптера,
регулярные выражения whitelist выполняются синхронно.

Что пока намеренно не входит в MVP:

- MCP-интеграции AdGuard Home и filesystem (сейчас AdGuard работает через
  собственный REST API);
- управление пользователями через UI (роли и разрешения уже действуют);
- несколько Uvicorn-воркеров (SQLite и фоновый sweeper рассчитаны на один).

Манифест описывает только явные возможности; неизвестные поля запрещены.

```json
{
  "id": "demo",
  "name": "Demo",
  "version": "0.1.0",
  "permissions": ["demo.read", "demo.apply"],
  "dangerous_actions": ["demo.apply"],
  "dependencies": [],
  "settings": [
    { "key": "endpoint", "type": "string", "default": "http://127.0.0.1" },
    { "key": "token", "type": "secret", "label": "API-токен" }
  ],
  "backend": {
    "routers": [
      { "module": "router", "attribute": "router", "prefix": "/api/demo" }
    ],
    "migrations": "migrations"
  },
  "frontend": { "enabled": true }
}
```

Backend-роутер подключается к приложению при старте. Отключённый модуль
отвечает `404`: маршруты не размонтируются, но gate-зависимость закрывает
доступ. Включение/выключение выполняется через подтверждение
`module.enable` / `module.disable`.

Frontend-модуль собирается в ESM:

```powershell
cd frontend
npm run build:modules           # один раз
npm run dev:modules             # watch-режим
npm run build:modules -- --only=chat
```

Бандлы кладутся в `frontend/public/module-assets/<id>/index.js`. React
подключается через `window.__APP_REACT__`, чтобы не дублировать экземпляр.

### Опасные действия

```python
from backend.core.confirmations import ActionContext, register_action

async def apply(context: ActionContext) -> dict:
    # Обработчик обязан быть идемпотентным: повторный вызов после
    # восстановления процесса не должен ломать состояние.
    return {"applied": True}

register_action(
    module_id="demo",
    action="demo.apply",
    permission="demo.apply",
    handler=apply,
    title="Применить настройки",
    access_level="danger",
)
```

Создание подтверждения:

```python
row = await create_confirmation(
    session,
    auth=auth,
    module_id="demo",
    action="demo.apply",
    payload={"target": "router"},
    request=request,
)
```

Payload хешируется; после создания его нельзя изменить. Повторное
одобрение возвращает `409`.

## Безопасность

- Пароли — Argon2id; в cookie только случайный токен, в БД — SHA-256.
- CSRF-токен выводится из токена сессии через HMAC и обязателен для всех
  небезопасных методов.
- Сессия: TTL + idle timeout + отзыв при смене пароля.
- Ограничение попыток входа в памяти процесса.
- Заголовки CSP, `X-Frame-Options`, `nosniff`, `no-referrer`.
- Аудит append-only; отказы в доступе также фиксируются.
- Секреты хранятся только зашифрованными; API отдаёт флаг `is_set`.
- В production обязательны `SECRET_KEY` и `SECRETS_ENCRYPTION_KEY`.
- Модули — доверенный код в процессе приложения. Проверки прав и аудит
  являются ограничителями, а не песочницей. Устанавливайте только
  проверенные модули.

## Тесты и линтер

Backend:

```powershell
.venv\Scripts\python.exe -m pytest backend/tests -q
.venv\Scripts\python.exe -m ruff check backend
```

Frontend (из каталога `frontend`):

```powershell
npm run typecheck          # Next.js-код
npm run typecheck:modules  # исходники модулей из backend/modules/*/frontend
npm run build              # production-сборка Next.js и бандлов модулей
```

Тестовая база создаётся во временном каталоге и не затрагивает `data/app.db`.

## Переменные окружения

См. [`.env.example`](.env.example). Ключевые:

| Переменная | Назначение |
| --- | --- |
| `APP_ENV` | `development` или `production` |
| `SECRET_KEY` | Подпись CSRF/сессий, минимум 32 символа |
| `SECRETS_ENCRYPTION_KEY` | Fernet-ключ для секретов (обязателен в production) |
| `DATABASE_URL` | По умолчанию `data/app.db` |
| `SETUP_TOKEN` | Фиксированный токен первичной настройки |
| `OLLAMA_BASE_URL` | Адрес локальной Ollama |
| `TRUSTED_PROXY` | Доверять `X-Forwarded-For` только за Caddy |

## Лицензия

Личный проект; распространяется без гарантий. Используйте на свой риск.
