# Монитор резервных копий

Устанавливаемый read-only модуль Home AI Admin. Он читает файлы SQLite-копий
из каталога `backups` рядом с основной базой приложения и их JSON sidecar.

Показывает свежесть, размер, причину создания и состояние метаданных. Также
распознаёт старые `pre-uptime-extensions-*.sqlite3` копии. По запросу
администратора проверяет SHA-256, SQLite `integrity_check`, внешние ключи и
совместимость схемы с текущим восстановлением приложения. У старой копии без
sidecar можно проверить SQLite, но SHA-256 будет отмечен как отсутствующий.

Модуль не создаёт, не загружает, не скачивает, не удаляет и не восстанавливает
копии. Новую копию можно создать на странице «Настройки» → «Резервные копии».
Срок свежести по умолчанию — 7 дней; порог можно изменить в настройках модуля.
Подробное описание — в [`docs/backup-monitor.md`](../../docs/backup-monitor.md).

Права: `backup_monitor.read`.

## Сборка и установка

Соберите frontend-бандл из каталога `frontend`:

```powershell
npm run build:modules -- --packages-only --only=backup_monitor
```

Затем упакуйте содержимое каталога `packages/backup_monitor` в ZIP так, чтобы
`manifest.json` оказался в корне архива:

```powershell
Compress-Archive -Path .\packages\backup_monitor\* `
  -DestinationPath .\packages\backup_monitor-0.1.0.zip -Force
```

Архив `packages/backup_monitor-0.1.0.zip` не коммитится: `.gitignore`
исключает `packages/*.zip`. Тест
`backend/tests/test_backup_monitor.py::test_release_zip_passes_module_installer_validation`
ожидает этот файл, поэтому на чистом клоне его нужно собрать перед `pytest`.

Установите ZIP через «Модули» → «Добавить модуль», подтвердите действие и
перезапустите backend. После установки модуль появится в левой панели.
