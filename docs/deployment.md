# Развёртывание

Документ описывает локальный запуск, Windows-лаунчер, Docker Compose и
безопасную настройку reverse proxy. Compose, Caddy и TLS в этой рабочей копии
не запускались: команды ниже являются инструкцией, а не отчётом о проверке.

## Локальный запуск

Требования: Python 3.12+, Node.js 20+ для frontend, Ollama — по желанию.

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r backend/requirements.txt -r backend/requirements-dev.txt
Copy-Item .env.example .env
```

Сгенерируйте ключи и запишите их в `.env`:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Backend запускается из корня проекта:

```powershell
python -m backend.main
```

Frontend — отдельно:

```powershell
cd frontend
npm install
npm run dev
```

Приложение: <http://127.0.0.1:3000>. Next.js проксирует `/api/*` и
`/module-assets/*` на backend, поэтому отдельный CORS не нужен. При первом
запуске в лог печатается `SETUP_TOKEN`; откройте `/setup` и создайте
администратора.

## Windows-лаунчер

`start-windows.bat` создаёт `.venv`, устанавливает зависимости, готовит `.env`,
собирает бандлы модулей, запускает Ollama (если найдена), backend и frontend.
Остановка — `stop-windows.bat`.

| Флаг | Действие |
| --- | --- |
| `/nopause` | Не ждать Enter в конце |
| `/nobrowser` | Не открывать браузер |
| `/prod` | Собрать и запустить production-сборку Next.js |
| `/autostart` | Добавить ярлык в автозагрузку Windows |
| `/noautostart` | Убрать ярлык из автозагрузки |

Автозапуск использует ярлык в папке «Автозагрузка» текущего пользователя и
запускает `start-windows.bat /nopause /nobrowser`. После изменения интерфейса
перезапустите лаунчер с `/prod`, иначе production-сборка останется старой.

Если Node.js не установлен в систему, положите portable-сборку в
`tools\node` — лаунчер найдёт её автоматически.

## Docker Compose

```powershell
Copy-Item .env.example .env
# Задайте SECRET_KEY, SECRETS_ENCRYPTION_KEY и при необходимости APP_ENV.
docker compose up --build
```

Приложение: <http://127.0.0.1:8080>. Внутри Compose работают три сервиса:

- `backend` — FastAPI на `8000`, наружу не публикуется;
- `frontend` — Next.js на `3000`, наружу не публикуется;
- `caddy` — единый origin на `8080`, проксирует `/api/*` и
  `/module-assets/*` на backend, остальное — на frontend.

Compose задаёт `APP_ENV=production`, `DATABASE_URL` в `/app/data/app.db` и
`TRUSTED_PROXY=true`. Каталог `./data` смонтирован в контейнер и переживает
пересборку. Встроенные модули монтируются только для чтения из
`./backend/modules`; установленные через интерфейс лежат в `./data/modules`.

`Caddyfile` в репозитории слушает только HTTP на порту 80. Домен, HTTPS и
TLS в нём не настроены. Compose не монтирует `docker.sock` и не запускает
socket proxy, поэтому Docker-модуль нужно направлять на отдельный
ограниченный прокси, SSH или HTTPS.

### Обновление стека

```powershell
docker compose build
docker compose up -d
```

Данные в `./data` сохраняются. После установки, обновления или удаления
модуля через интерфейс перезапустите backend-контейнер, чтобы выгрузить или
загрузить Python-код:

```powershell
docker compose restart backend
```

## HTTPS и reverse proxy

Текущая конфигурация Caddy — HTTP-only. Для доступа по HTTPS:

1. Направьте DNS-имя на хост и откройте порты 80 и 443.
2. Измените проброс портов Caddy, например `80:80` и `443:443`.
3. Укажите домен в `Caddyfile` вместо `:80`. Caddy сможет получить
   сертификат автоматически, если имя разрешается и порты доступны.
4. Включите `SESSION_COOKIE_SECURE=true` и оставьте `TRUSTED_PROXY=true`
   только при работе за прокси.
5. Не публикуйте backend и frontend напрямую: единственный вход — Caddy.

Пример для домена (не проверялся в этой рабочей копии):

```text
home.example.com {
	encode zstd gzip

	handle /api/* {
		reverse_proxy backend:8000 {
			flush_interval -1
		}
	}

	handle /module-assets/* {
		reverse_proxy backend:8000
	}

	handle {
		reverse_proxy frontend:3000
	}
}
```

`flush_interval -1` обязателен для SSE чата: без него Caddy может буферизовать
поток. Если TLS завершается на другом прокси, Caddy можно оставить HTTP, но
наружу должен быть опубликован только HTTPS-вход.

## Переменные окружения

| Переменная | Назначение |
| --- | --- |
| `APP_ENV` | `development` или `production` |
| `SECRET_KEY` | Подпись сессий и CSRF; в production минимум 32 символа |
| `SECRETS_ENCRYPTION_KEY` | Fernet-ключ для секретов; обязателен в production |
| `DATABASE_URL` | Путь к SQLite; по умолчанию `data/app.db` |
| `INSTALLED_MODULES_DIR` | Каталог установленных модулей; в Compose `/app/data/modules` |
| `SETUP_TOKEN` | Фиксированный токен первичной настройки |
| `SESSION_COOKIE_SECURE` | `true` только при HTTPS |
| `SESSION_TTL_HOURS` | Абсолютный срок сессии |
| `SESSION_IDLE_HOURS` | Простой, после которого сессия истекает |
| `CONFIRMATION_TTL_SECONDS` | Срок жизни подтверждения |
| `ALLOW_SELF_APPROVAL` | Разрешить администратору подтверждать свои действия |
| `TRUSTED_PROXY` | Доверять `X-Forwarded-For` только за известным прокси |
| `CORS_ORIGINS` | Список origin через запятую; нужен только при отдельном frontend |
| `OLLAMA_BASE_URL` | Адрес Ollama |
| `MCP_FILESYSTEM_URL`, `MCP_ADGUARD_URL` | Зарезервированы для будущих MCP-адаптеров |

В production приложение не стартует, если `SECRET_KEY` короче 32 символов,
остался значением по умолчанию или не задан `SECRETS_ENCRYPTION_KEY`.

## Данные и резервные копии

- `data/app.db` — основная база SQLite в режиме WAL.
- `data/backups/` — копии и sidecar-файлы.
- `data/modules/` — установленные модули, staging и trash.
- `data/modules/.pending-restart.json` — маркер перезапуска backend.

Каталог `data/` нельзя удалять при обновлении. Копии создаются вручную в
«Настройки» → «Резервные копии»; автоматического расписания нет. Для
дополнительной защиты копируйте `data/backups` на другой носитель.

## Проверка после запуска

1. `GET /api/health` возвращает HTTP 200.
2. Вход администратора и дашборд показывают состояние системы.
3. `GET /api/health/diagnostics` доступен администратору и не раскрывает
   секреты.
4. Вкладки модулей открываются, выключение модуля закрывает его API.
5. Чат получает поток SSE, а подтверждение опасного действия создаётся и
   выполняется только после решения администратора.

## Ограничения

- Compose, Caddy и TLS не проверялись в этой рабочей копии.
- Автоматический HTTPS не настроен; сертификаты и DNS остаются на
  администраторе.
- Приложение рассчитано на один worker Uvicorn: SQLite и фоновые задачи
  работают в одном процессе.
- Docker-модуль не получает доступ к `docker.sock` из Compose по умолчанию.
- `ALLOW_SELF_APPROVAL=true` удобен для одного пользователя, но снижает
  ценность подтверждений в многопользовательской установке.
