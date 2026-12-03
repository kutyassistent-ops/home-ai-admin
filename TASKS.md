# Текущее состояние и задачи

Обновлено: 03.12.2026. Репозиторий:
<https://github.com/kutyassistent-ops/home-ai-admin>, ветка `master`.
Проверенная ревизия кода: `10283ac`; обновление документации — отдельный
коммит.

## Что готово и проверено

- **Ядро.** Пользователи, роли, сессии, аудит, подтверждения, настройки,
  резервные копии SQLite и самодиагностика. Опасные действия проходят через
  общий шлюз подтверждений и записываются в аудит.
- **Встроенные модули.** `chat`, `rag`, `hosts`, `uptime`, `mikrotik`,
  `docker`, `adguard`. Вкладки, API, права и настройки подключены к общему
  реестру модулей.
- **Docker-модуль.** Состояние демона, контейнеры, детали, логи и перезапуск
  через подтверждение. Поддерживаются HTTP(S), Unix-сокет и SSH; по умолчанию
  `allow_restart = false`. Проверено на mock Docker API, без живого Engine.
- **`backup_monitor`.** Read-only монитор `data/backups`: свежесть, размер,
  причина, sidecar и проверка SHA-256/SQLite. Исходник и тесты находятся в
  `packages/backup_monitor`; готовый ZIP локально собран, но не коммитится.
- **`home_assistant`.** Read-only REST-интеграция: состояние, поиск сущностей
  и инструменты чата. Модуль установлен локально в `data/modules`; исходник в
  git пока не опубликован.
- **Публикация.** Текущее состояние опубликовано в `origin/master`; `data/`,
  `.env`, `artifacts/` и zip-сборки в репозиторий не попадают.
- **Backend-тесты.** `pytest backend/tests -q` — 184 теста прошло.
- **Линтер.** `ruff check backend` — ошибок нет.
- **Frontend.** `npm run typecheck`, `npm run typecheck:modules`,
  `npm run test:network` и `npm run test:diagnostics` проходят.
- **Сборка.** `npm run build` проходит; ESM-бандлы встроенных модулей
  собираются.
- **Браузер.** Проверены вход, дашборд `9 / 9`, вкладка Docker, русская
  ошибка при недоступном Docker и полный сценарий перезапуска через
  подтверждение с записью в аудит.
- **Windows-лаунчер.** Проверены запуск и остановка `start-windows.bat`;
  production-сборка frontend проверена отдельно командой `npm run build`.

## Требует проверки в реальной среде

- [ ] Подключить Docker-модуль к живому Docker Engine и проверить HTTP,
      Unix-сокет, HTTPS/mTLS и SSH на реальном хосте.
- [ ] Проверить `docker-compose.yml` и `Caddyfile` в чистом окружении:
      сборку образов, volume `./data`, healthcheck и проксирование SSE.
- [ ] Настроить HTTPS/TLS перед Caddy и проверить `SESSION_COOKIE_SECURE=true`
      и `TRUSTED_PROXY=true` за реальным reverse proxy.
- [ ] Проверить реальные подключения к Ollama, MikroTik, AdGuard Home и
      Home Assistant; в этой рабочей копии они не запускались.
- [ ] Проверить production-режим `start-windows.bat /prod`, автозапуск Windows
      после повторного входа в систему и запуск из чистого клона без заранее
      созданных `.venv`, `node_modules` и `.env`.
- [ ] Добавить CI на чистом checkout: backend-тесты, `ruff`, frontend-проверки
      и сборка. Сейчас все проверки выполнялись локально.

## Известные ограничения и незавершённые функции

1. **Home Assistant не воспроизводится из чистого клона.** Каталог
   `data/modules/home_assistant` и ZIP `artifacts/home_assistant-0.1.0.zip`
   исключены из git, а `packages/home_assistant` отсутствует. Для публикации
   нужно перенести исходник в `packages/home_assistant`, собрать frontend и
   приложить ZIP или инструкцию его сборки.
2. **У Home Assistant нет отдельных автоматических тестов.** Модуль читался и
   документировался, но его клиент, API и инструменты чата не покрыты
   `pytest`; live-подключение тоже не проверялось.
3. **ZIP `backup_monitor` не коммитится.** Тест
   `test_backup_monitor.py::test_release_zip_passes_module_installer_validation`
   ожидает `packages/backup_monitor-0.1.0.zip`. На чистом клоне архив нужно
   собрать перед запуском тестов.
4. **Docker проверен только на mock API.** Не проверены реальные версии
   Docker Engine, socket proxy, права пользователя SSH и поведение логов на
   больших объёмах.
5. **Docker Compose, Caddy и TLS не запускались.** `Caddyfile` слушает только
   HTTP; автоматический HTTPS и домен не настроены.
6. **Docker-модуль не управляет Compose, образами, сетями и volumes.**
   Доступны только просмотр и перезапуск контейнера через подтверждение.
7. **MCP-адаптеры не реализованы.** В `.env.example` остаются
   `MCP_FILESYSTEM_URL` и `MCP_ADGUARD_URL`, но готовых адаптеров в MVP нет.
8. **Один worker.** SQLite и фоновые задачи рассчитаны на один процесс
   Uvicorn; увеличивать `--workers` без внешней БД нельзя.
9. **Нет автоматических резервных копий по расписанию.** Ядро создаёт копии
   вручную и перед восстановлением; отдельный планировщик не реализован.
10. **Нет двухфакторной аутентификации.** Для локального однопользовательского
    контура она сознательно отложена.

## Намеренно вне текущего контура

- Автоматические резервные копии по расписанию.
- Двухфакторная аутентификация.
- Управляющие действия Docker, кроме перезапуска контейнера.
- Публикация `artifacts/` и готовых zip-архивов в git.

## Команды проверки

```powershell
.venv\Scripts\python.exe -m pytest backend/tests -q
.venv\Scripts\python.exe -m ruff check backend
```

```powershell
cd frontend
npm run test:network
npm run test:diagnostics
npm run typecheck
npm run typecheck:modules
npm run build
```
