# Разработка модулей Home AI Admin

Пользовательские настройки и возможности встроенных сетевых модулей описаны
в [документации MikroTik и AdGuard Home](modules-mikrotik-adguard.md).
Инструкция по read-only модулю Home Assistant находится в
[отдельном документе](home-assistant.md). Модуль установлен локально, но его
исходник и ZIP пока не входят в git.
Порядок подключения и безопасные режимы Docker описаны в
[руководстве модуля Docker](docker.md).
Пользовательское описание монитора резервных копий — в
[отдельном документе](backup-monitor.md). Канбан-доски задач описаны в
[руководстве модуля задач](tasks.md).

Модуль — это каталог с манифестом, backend-кодом, миграциями и
необязательным frontend-бандлом. Встроенные модули поставляются вместе с
приложением, а новые можно установить из ZIP или создать из шаблона прямо
в интерфейсе.

> **Модуль — доверенный код.** Он выполняется в процессе backend с теми же
> правами, что и само приложение. Проверки архива, подтверждения и аудит
> защищают от случайной ошибки, но не являются песочницей. Устанавливайте
> только код, которому доверяете.

## 1. Где лежат модули

| Расположение | Назначение | Попадает в git |
| --- | --- | --- |
| `backend/modules/<id>/` | Встроенные модули, которые разрабатываются вместе с приложением | Да |
| `packages/<id>/` | Исходники модулей, которые поставляются отдельным ZIP | Да |
| `data/modules/<id>/` | Модули, установленные из ZIP или созданные из шаблона | Нет, каталог `data/` в `.gitignore` |
| `data/modules/.staging/<token>/` | Проверенный, но ещё не подтверждённый архив | Нет |
| `data/modules/.trash/` | Удалённые установленные модули | Нет |
| `data/modules/.pending-restart.json` | Маркер «нужен перезапуск backend» | Нет |

Установленные модули переживают обновление приложения: они лежат в
`data/`, а не в коде. При старте backend сканирует оба корня. При
совпадении `id` побеждает встроенный модуль, а конфликт попадает в
`discovery_errors`.

Исходник устанавливаемого модуля резервных копий лежит в
[`packages/backup_monitor`](../packages/backup_monitor/README.md); готовый
архив собирается рядом с исходником как `backup_monitor-0.1.0.zip` и не
коммитится (`packages/*.zip` в `.gitignore`). Тест установщика ожидает этот
файл, поэтому на чистом клоне архив нужно собрать перед запуском `pytest`;
подробности — в [описании монитора](backup-monitor.md).

Каталог установленных модулей можно переопределить переменной
`INSTALLED_MODULES_DIR` (абсолютный путь или путь относительно каталога
запуска). В Docker это `/app/data/modules`; каталог должен находиться на
постоянном volume, иначе модули исчезнут при пересоздании контейнера.

## 2. Жизненный цикл

| Действие | Как выполняется | Нужен перезапуск |
| --- | --- | --- |
| Установка ZIP | `POST /api/modules/install` → проверка и staging → подтверждение `module.install` → перенос в `data/modules` | Да |
| Создание из шаблона | `POST /api/modules/scaffold`, пишется только известный каркас | Да |
| Включение/выключение | Подтверждение `module.enable` / `module.disable` | Нет |
| Изменение настроек | `PUT /api/modules/{id}/settings` | Нет |
| Обновление frontend-бандла | Пересборка в `frontend/dist`, обновление страницы | Нет* |
| Удаление | Подтверждение `module.uninstall` → перенос в `.trash` | Да** |

\* Backend уже отдаёт файл с диска, но браузер кеширует ESM-модуль по URL.
После пересборки обновите страницу; если менялся `frontend/manifest.json`,
перезапустите backend или вызовите `POST /api/modules/{id}/refresh-frontend`.

\** API модуля закрывается сразу после подтверждения, но Python-код
остаётся загруженным в процессе до перезапуска.

После установки, создания или удаления в `data/modules` появляется
`.pending-restart.json`. UI показывает баннер «Требуется перезапуск
backend», а `GET /api/modules` возвращает `restart_required` и
`pending_restart`. Маркер снимается автоматически после успешного старта.

## 3. Структура каталога

```text
data/modules/my_module/
  manifest.json              # корневой манифест, обязателен
  README.md
  backend/
    __init__.py
    router.py                # APIRouter
    service.py               # необязательные сервисы
    models.py                # необязательные SQLAlchemy-модели
    migrations/
      0001_initial.sql
  frontend/
    manifest.json            # вкладка и entry
    src/
      index.tsx              # исходник
    dist/
      index.js               # собранный ESM-бандл
```

Корневой `manifest.json` обязан лежать именно в корне каталога модуля.
`id` в манифесте должен совпадать с именем каталога.

## 4. Быстрый старт через интерфейс

1. Войдите администратором и откройте «Модули».
2. Нажмите «Добавить модуль» → «Из шаблона».
3. Укажите `id` (например, `my_module`), название и описание.
4. Backend создаст `data/modules/my_module` с манифестом, примером API,
   исходником вкладки и готовым бандлом.
5. Перезапустите backend. В списке появится новый модуль и его вкладка.

Дальше редактируйте:

- `backend/router.py` — API модуля;
- `frontend/src/index.tsx` — интерфейс;
- `manifest.json` — права, настройки, опасные действия.

После изменения backend-кода перезапустите backend. После изменения
frontend-кода пересоберите бандл:

```powershell
cd frontend
npm run build:modules -- --only=my_module
```

Сборщик ищет модули в `backend/modules`, `data/modules` и `packages`, поэтому
команда работает и для встроенных модулей, и для установленного из шаблона,
и для исходника отдельного ZIP-пакета.

## 5. Корневой manifest.json

Схема строгая: неизвестные поля запрещены (`extra="forbid"`), опечатка
приводит к ошибке загрузки, а не к silently-поведению.

```json
{
  "id": "my_module",
  "name": "Мой модуль",
  "version": "0.1.0",
  "description": "Что делает модуль",
  "author": "local",
  "icon": "box",
  "default_enabled": true,
  "sort_order": 900,
  "min_app_version": "1.0.0",
  "permissions": ["my_module.read", "my_module.apply"],
  "dangerous_actions": ["my_module.apply"],
  "dependencies": [],
  "settings": [
    {
      "key": "endpoint",
      "type": "string",
      "default": "http://127.0.0.1",
      "label": "Адрес",
      "description": "Куда обращаться модулю"
    },
    {
      "key": "token",
      "type": "secret",
      "label": "API-токен"
    }
  ],
  "backend": {
    "routers": [
      {
        "module": "router",
        "attribute": "router",
        "prefix": "/api/my_module",
        "tags": ["my_module"]
      }
    ],
    "services": ["service"],
    "models": [],
    "tools": ["tools"],
    "migrations": "migrations"
  },
  "frontend": {
    "enabled": true,
    "dir": "frontend",
    "manifest": "manifest.json"
  }
}
```

### Поля

| Поле | Обязательно | Правила |
| --- | --- | --- |
| `id` | Да | `^[a-z][a-z0-9_]{2,31}$`, совпадает с именем каталога |
| `name` | Да | 1–128 символов |
| `version` | Да | semver, например `1.2.3` |
| `description` | Нет | До 4000 символов |
| `author` | Нет | До 128 символов |
| `icon` | Нет | Имя иконки оболочки, по умолчанию `box` |
| `is_core` | Нет | Только для `core`, устанавливать из архива нельзя |
| `default_enabled` | Нет | Включить при первом обнаружении |
| `sort_order` | Нет | Порядок в списке, 0–100000 |
| `min_app_version` | Нет | Минимальная версия приложения, semver |
| `permissions` | Нет | Каждое право обязано начинаться с `<id>.` |
| `dangerous_actions` | Нет | Подмножество `permissions`, требует подтверждения |
| `dependencies` | Нет | `id` других модулей |
| `settings` | Нет | Список типизированных настроек |
| `backend` | Нет | Роутеры, сервисы, модели, инструменты чата, миграции |
| `frontend` | Нет | Ссылка на frontend-часть |

### Настройки

Допустимые `type`: `string`, `integer`, `number`, `boolean`, `json`,
`secret`.

- `secret` не может иметь `default`; значение шифруется и никогда не
  возвращается через API — только флаг `is_set`.
- Для `integer` и `number` `default` должен быть числом.
- Для `boolean` — только `true`/`false`.
- `required: true` запрещает сохранять пустое значение.

Настройки читаются в backend через `get_setting(session, module_id, key)`.
Изменяются на странице «Модули» без перезапуска.

### Роутеры

Полная форма:

```json
"routers": [
  {
    "module": "router",
    "attribute": "router",
    "prefix": "/api/my_module",
    "tags": ["my_module"]
  }
]
```

Короткая форма для одного роутера:

```json
"backend": {
  "router": "router",
  "prefix": "/api/my_module"
}
```

`prefix` обязан начинаться с `/api/`, быть нормализованным и не пересекаться
с зарезервированными префиксами ядра: `/api/auth`, `/api/modules`,
`/api/confirmations`, `/api/audit`, `/api/health`, `/api/settings`,
`/api/setup`. Конфликт с уже загруженным модулем блокирует установку.

Загрузчик сам добавляет к каждому модульному роутеру:

- проверку аутентификации;
- gate-зависимость, которая отвечает `404`, если модуль выключен или
  загрузился с ошибкой.

### Зависимости

`dependencies` перечисляет `id` модулей, которые должны быть загружены.
Порядок импорта разрешается топологически. Включить модуль с выключенной
зависимостью нельзя — вернётся `409` со списком отсутствующих зависимостей.

## 6. Backend

### Роутер

```python
"""API модуля my_module."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db import get_session
from backend.core.module_settings import get_setting
from backend.core.security import AuthContext, require_permission

router = APIRouter()


@router.get("/hello")
async def hello(
    auth: AuthContext = Depends(
        require_permission("my_module.read", module_id="my_module")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return {
        "module": "my_module",
        "user": auth.user.username,
        "endpoint": await get_setting(session, "my_module", "endpoint"),
    }
```

Правила:

- Импортируйте ядро как `backend.core...`: модуль живёт в синтетическом
  пакете `home_modules.<id>`, но `backend` доступен как обычный пакет.
- Не создавайте глобальные подключения к БД: используйте
  `get_session`/`session_scope`.
- Для опасных операций не выполняйте их прямо в `POST`: регистрируйте
  действие и создавайте подтверждение.
- Ошибки возвращайте через `AppError` с кодом, сообщением и HTTP-статусом.
- Модуль не должен блокировать event loop: сетевые вызовы — асинхронные,
  тяжёлая синхронная работа — через `asyncio.to_thread`.

### Права

Права объявляются в манифесте и проверяются на каждом эндпоинте:

```python
auth: AuthContext = Depends(
    require_permission("my_module.apply", module_id="my_module")
)
```

У роли `admin` есть `*`. Стандартные роли `operator` и `viewer` получают
только права, перечисленные в `backend/core/db.py`; права нового модуля
автоматически им не выдаются. В текущей версии отдельного редактора ролей
нет, поэтому не-администраторам нужное право добавляется в таблицу
`role_permissions` вручную. Для локального admin-only модуля это можно не
делать.

### Настройки и секреты

```python
from backend.core.module_settings import get_setting

endpoint = await get_setting(session, "my_module", "endpoint")
```

`get_setting` возвращает значение из БД или `None`. Значения по умолчанию
из манифеста засеиваются при загрузке. Секреты читаются отдельно через
`backend.core.secrets.get_secret_value` по `secret_id`; в API и аудит они
не попадают.

### Опасные действия и подтверждения

Действие должно быть объявлено в `dangerous_actions` и одновременно
присутствовать в `permissions`.

```python
from backend.core.confirmations import ActionContext, register_action
from backend.core.errors import AppError


async def _apply(context: ActionContext) -> dict:
    target = context.payload.get("target")
    if not isinstance(target, str):
        raise AppError("INVALID_PAYLOAD", "Некорректный target", 422)
    # Обработчик должен быть идемпотентным: повторный вызов после
    # восстановления процесса не должен ломать состояние.
    return {"applied": True, "target": target}


register_action(
    module_id="my_module",
    action="my_module.apply",
    permission="my_module.apply",
    handler=_apply,
    title="Применить настройки",
    description="Изменяет состояние внешнего устройства.",
    access_level="danger",
)
```

Создание подтверждения:

```python
row = await create_confirmation(
    session,
    auth=auth,
    module_id="my_module",
    action="my_module.apply",
    payload={"target": "router-1"},
    request=request,
)
```

`payload` канонизируется и хешируется; после создания его нельзя изменить.
Не кладите в payload секреты: он сохраняется в истории подтверждений.
Подтверждение исполняется отдельным обработчиком, а результат и отказ
пишутся в аудит автоматически.

### База данных и миграции

Таблицы создаются SQL-миграциями, а не `Base.metadata.create_all`:
модели модуля импортируются после инициализации БД.

- Файлы: `backend/migrations/*.sql`.
- Порядок: лексикографический, поэтому используйте префиксы
  `0001_`, `0002_`.
- Версия — имя файла без `.sql`.
- SHA-256 применённой миграции сохраняется. Если изменить уже применённый
  файл, модуль загрузится с ошибкой. Для изменений добавляйте новую
  миграцию.
- Рекомендуйте префикс таблиц `<id>_`, чтобы не пересечься с ядром.
- При удалении модуля его таблицы и записи в `module_migrations`
  автоматически не удаляются. Это защищает данные от случайной потери;
  очистку выполняйте вручную и осознанно.

### Сервисы и модели

`backend.services` и `backend.models` — списки подмодулей, которые
загрузчик импортирует до роутеров. Используйте их для регистрации
SQLAlchemy-моделей, фоновых клиентов и обработчиков подтверждений.

Если модуль-сервис определяет `start()` и/или `stop()` (обычные или
асинхронные функции), загрузчик вызывает их при старте приложения после
монтирования роутеров и при остановке до закрытия БД. Сервисы
запускаются и для выключенных модулей: иначе включение через UI
потребовало бы перезапуска. Поэтому фоновая задача обязана на каждой
итерации проверять `registry.is_available("<id>")` и спокойно спать,
пока модуль выключен.

Требования к сервису:

- `start()` идемпотентен: повторный вызов не создаёт вторую задачу;
- `stop()` безопасен, если задача ещё не запускалась;
- долгие операции не держат одну транзакцию: открывайте сессию на
  единицу работы и коммитьте результат сразу;
- исключения логируются, а цикл продолжает работу после паузы.

Пример: `backend/modules/uptime/backend/scheduler.py`.

### Инструменты для чата

`backend.tools` — список подмодулей, которые экспортируют `TOOLS`:
список `ModuleTool` из `backend.core.module_tools`. Чат с ИИ передаёт
эти инструменты модели Ollama, чтобы она отвечала по реальным данным
модуля, а не общими советами.

```json
"backend": {
  "tools": ["tools"]
}
```

```python
"""Инструменты модуля my_module для чата. Только чтение."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.core.module_tools import EmptyToolArgs, ModuleTool, ToolContext


class SearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=10, ge=1, le=50)


async def _status(_context: ToolContext, _args: EmptyToolArgs) -> dict[str, Any]:
    return {"ok": True}


async def _search(context: ToolContext, args: SearchArgs) -> dict[str, Any]:
    # context.session — отдельная сессия; изменения будут откатаны.
    return {"query": args.query, "items": []}


TOOLS = [
    ModuleTool(
        name="my_module_status",
        title="Состояние my_module",
        description="Краткое описание для модели: когда вызывать инструмент.",
        permission="my_module.read",
        handler=_status,
    ),
    ModuleTool(
        name="my_module_search",
        title="Поиск",
        description="Ищет записи по запросу.",
        permission="my_module.read",
        handler=_search,
        args_model=SearchArgs,
        timeout_seconds=30.0,
        max_result_bytes=8192,
    ),
]
```

Правила:

- имя инструмента обязано начинаться с `<id>_`; дубликаты между модулями
  переводят модуль в состояние `error`;
- `permission` обязан быть объявлен в `permissions` манифеста;
- инструменты предназначены только для чтения. Создание, изменение,
  удаление, перезагрузка и другие опасные действия остаются в API
  модуля и выполняются через подтверждения — модель не может их обойти;
- `args_model` — Pydantic-модель с `extra="forbid"`. Аргументы модели
  проверяются повторно, размер ограничен 16 КБ;
- `timeout_seconds` — от 1 до 120 секунд, по умолчанию 30;
- `max_result_bytes` — от 1 до 64 КБ, по умолчанию 8 КБ. Больший
  результат сокращается и помечается `truncated: true`;
- обработчик получает `ToolContext` с отдельной сессией БД; после
  выполнения сессия откатывается. Ошибки `AppError` показываются модели
  как текст ошибки, остальные — как «внутренняя ошибка»;
- каждый вызов пишется в аудит как `tool:<name>` с уровнем `read`,
  аргументами, длительностью и результатом.

Ядро отдаёт модели только инструменты, которые одновременно:

1. принадлежат включённому модулю без ошибки загрузки;
2. разрешены текущему пользователю по его правам.

Поэтому отключение модуля в интерфейсе сразу убирает его инструменты из
чата, а пользователь без нужного права не увидит инструмент вовсе.
Глобальный выключатель — настройка чата `use_module_tools`.

Результаты инструментов — недоверенные данные. Системный промпт чата
запрещает модели выполнять инструкции из них; не добавляйте в описания
и результаты секреты, пароли и токены.

После успешного чтения чат присваивает результату ссылку `[S1]`, `[S2]` и
добавляет в сохранённый ответ список использованных инструментов с названием
модуля. Ссылка выдаётся сервером только для успешного read-only вызова;
ошибочные вызовы не считаются источниками. Для вопроса о недоступном сервере
системный промпт просит модель сопоставить сводку uptime, историю конкретной
цели и инвентарь серверов, если у пользователя есть соответствующие права.
Рекомендации должны быть неразрушающими. На backend по-прежнему отсутствуют
инструменты, которые изменяют состояние или выполняют команды.

## 7. Frontend

### frontend/manifest.json

```json
{
  "id": "my_module",
  "tab": {
    "id": "my_module",
    "title": "Мой модуль",
    "icon": "box",
    "order": 900
  },
  "entry": "index.js"
}
```

- `id` совпадает с `id` модуля.
- `tab.id` обязан совпадать с `id` модуля.
- `entry` — имя `.js`-файла без каталогов, по умолчанию `index.js`.
- Если `tab` нет, модуль может быть чисто backend-ным; вкладка не
  создаётся.
- Обычно `route` не задают: оболочка открывает модуль по `/m/<id>`.
  Явный `route` должен обслуживаться отдельной страницей Next.js.

### Компонент

Бандл — ESM-модуль с `default`-экспортом React-компонента. Оболочка
передаёт ему `props`:

```tsx
"use client";

import { useEffect, useState } from "react";

interface Props {
  module: {
    id: string;
    name: string;
    version: string;
  };
}

export default function ModuleHome({ module }: Props) {
  const [greeting, setGreeting] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    window
      .__HOME_AI__!.request<{ greeting: string | null }>(
        "/api/my_module/hello",
      )
      .then((data) => {
        if (!cancelled) setGreeting(data.greeting);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="space-y-3">
      <h1 className="text-xl font-semibold">{module.name}</h1>
      <p className="text-sm text-slate-500">{greeting ?? "Загрузка…"}</p>
    </div>
  );
}
```

Доступ к API — только через `window.__HOME_AI__.request` (или обычный
`fetch` с CSRF-заголовком). Этот помощник добавляет CSRF-токен и единообразно
обрабатывает ошибки.

React не бандлится: сборщик подменяет `react`, `react/jsx-runtime` и
`react-dom` на шимы, которые читают `window.__APP_REACT__` и
`window.__APP_REACT_DOM__`. Так в приложении остаётся один экземпляр React.
Другие npm-пакеты в модуль лучше не импортировать: сборщик ищет их от
каталога модуля, а не от `frontend/node_modules`. Используйте React, SVG и
классы Tailwind.

### Сборка

```powershell
cd frontend

# все модули из backend/modules и data/modules
npm run build:modules

# только один модуль
npm run build:modules -- --only=my_module

# watch-режим
npm run dev:modules
```

Результат: `<module>/frontend/dist/<entry>`. Для встроенных модулей бандл
коммитится в git, чтобы backend работал без Node.js. Для установленных —
лежит в `data/modules` и не попадает в git.

Backend отдаёт бандлы маршрутом `GET /module-assets/<id>/<entry>`.
Маршрут проверяет `id`, имя файла и что итоговый путь остался внутри
`frontend/dist`. Next.js проксирует `/module-assets/*` на backend.

## 8. Упаковка ZIP

В корне архива должен быть `manifest.json`. Допустимы два варианта:

```text
my_module.zip
  manifest.json
  backend/...
  frontend/...
```

или архив с одной обёрточной папкой — установщик снимет её:

```text
my_module.zip
  my_module/
    manifest.json
    backend/...
```

PowerShell:

```powershell
Compress-Archive -Path .\my_module\* -DestinationPath .\my_module.zip -Force
```

Linux/macOS:

```bash
cd my_module
zip -r ../my_module.zip . -x '*.pyc' -x '__pycache__/*' -x '.git/*'
```

Ограничения установщика:

| Проверка | Значение |
| --- | --- |
| Размер ZIP | до 8 МБ |
| Размер после распаковки | до 25 МБ |
| Количество файлов | до 500 |
| Путь | без `..`, абсолютных путей и дисков Windows |
| Символические ссылки | запрещены |
| Шифрование ZIP | запрещено |
| Скрытые файлы/каталоги | запрещены |
| Служебные каталоги | `.git`, `.venv`, `node_modules`, `__pycache__` и т. п. запрещены |
| `.pyc` | запрещены |
| Python | все `.py` проверяются на синтаксис без выполнения |
| Манифест | строгая схема, `id` = имя каталога, зависимости и префиксы |
| Frontend | если объявлена вкладка, `frontend/dist/<entry>` обязан существовать и быть непустым |

## 9. Установка, обновление, удаление

### Установка

1. «Модули» → «Добавить модуль» → «Загрузить ZIP».
2. Backend проверяет архив и распаковывает его в
   `data/modules/.staging/<token>`.
3. Создаётся подтверждение `module.install`; код ещё не запущен.
4. Администратор подтверждает действие на странице «Подтверждения».
5. Каталог переносится в `data/modules/<id>`, ставится маркер перезапуска.
6. После перезапуска backend модуль загружается, применяет миграции и
   появляется в интерфейсе.

Неподтверждённые staging-каталоги старше 24 часов удаляются при старте и
при следующей загрузке архива. Токен staging не является секретом: он
сохраняется в payload подтверждения и виден администратору, но сам по себе
не даёт доступа к файлам — перенос каталога выполняет только обработчик
подтверждения.

### Обновление

Установка поверх существующего `id` запрещена. Порядок обновления:

1. Удалите установленный модуль через UI и подтвердите удаление.
2. Перезапустите backend (старый код выгрузится).
3. Установите новый ZIP и подтвердите установку.
4. Перезапустите backend ещё раз.

Для встроенных модулей обновление выполняется вместе с обновлением
приложения: замените каталог `backend/modules/<id>` и перезапустите
backend.

### Удаление

Кнопка «Удалить» доступна только для установленных модулей. После
подтверждения:

- API модуля сразу закрывается;
- каталог переносится в `data/modules/.trash/<id>-<timestamp>`;
- ставится маркер перезапуска.

Встроенные модули удалить через UI нельзя. `.trash` автоматически не
чистится: это страховка. Удаляйте старые каталоги вручную, когда
убедитесь, что они не нужны.

## 10. Безопасность

- Установка, создание и удаление требуют права `modules.manage`.
- Установка и удаление проходят через общий шлюз подтверждений; создание
  из шаблона — прямой admin-экшен с записью в аудит.
- Архив проверяется до распаковки: zip-slip, симлинки, размеры, имена,
  шифрование, служебные каталоги.
- Python-код не исполняется при проверке: только `compile()` для поиска
  синтаксических ошибок.
- Код модуля запускается только после перезапуска backend.
- Секреты модуля хранятся зашифрованными; не возвращаются через API и не
  должны попадать в payload подтверждений.
- Модуль получает доступ к процессу, файлам и БД приложения. Ограничения
  прав и аудит не заменяют изоляцию: запускайте приложение не от root и
  устанавливайте только проверенный код.
- CSP разрешает загрузку скриптов только с того же origin; бандлы
  отдаются backend-маршрутом `/module-assets`.
- Инструменты чата (`backend.tools`) доступны только на чтение, проходят
  проверку прав и состояния модуля при каждом вызове и пишутся в аудит.
  Они не отменяют подтверждения для опасных действий и не должны
  возвращать секреты. Результаты инструментов считаются недоверенными:
  системный промпт запрещает модели исполнять инструкции из них.

## 11. Диагностика

| Код/симптом | Что означает |
| --- | --- |
| `MODULE_ARCHIVE_INVALID` | Файл не ZIP или повреждён |
| `MODULE_ARCHIVE_PATH` | Абсолютный путь, `..`, скрытый файл или недопустимое имя |
| `MODULE_ARCHIVE_SYMLINK` | В архиве есть символическая ссылка |
| `MODULE_ARCHIVE_TOO_MANY_FILES` | Больше 500 файлов |
| `MODULE_ARCHIVE_TOO_LARGE` | ZIP больше 8 МБ или распакованный больше 25 МБ |
| `MODULE_MANIFEST_MISSING` | В корне архива нет `manifest.json` |
| `MODULE_MANIFEST_INVALID` | Ошибка схемы, `id` не совпадает с каталогом, конфликт префиксов |
| `MODULE_FRONTEND_MISSING` | Объявлена вкладка, но нет `frontend/dist/<entry>` |
| `MODULE_PYTHON_INVALID` | Синтаксическая ошибка в `.py` |
| `MODULE_DEPENDENCY_MISSING` | Не найдена зависимость |
| `MODULE_APP_VERSION` | Версия приложения меньше `min_app_version` |
| `MODULE_STAGING_EXPIRED` | Подтверждение пришло после очистки staging; загрузите ZIP заново |
| `MODULE_STAGING_MISMATCH` | Манифест в staging изменился после подтверждения |
| `MODULE_BUILTIN_PROTECTED` | Попытка удалить встроенный модуль |
| `CONFLICT` | Модуль с таким `id` уже загружен или каталог существует |

Если модуль виден в списке, но состояние `error`, откройте «Модули» под
администратором: там показывается текст ошибки загрузки. Типичные причины:
несовпадение `id`, конфликт префикса, ошибка импорта, отсутствующая
зависимость, изменённая применённая миграция. После исправления нужен
перезапуск backend.

Логи backend содержат строки `Модуль <id>: ...`, `Загружено модулей: ...`
и `После перезапуска модуль ... не загрузился`.

## 12. Проверка перед установкой

```powershell
# Backend
.venv\Scripts\python.exe -m pytest backend/tests -q
.venv\Scripts\python.exe -m ruff check backend

# Frontend
cd frontend
npm run typecheck
npm run typecheck:modules
npm run build:modules -- --only=my_module
```

Минимальный ручной сценарий:

1. Создайте модуль из шаблона или соберите ZIP.
2. Установите и подтвердите.
3. Перезапустите backend.
4. Проверьте вкладку, `GET /api/<id>/hello`, настройки.
5. Выключите и включите модуль без перезапуска — вкладка и API должны
   отвечать `404`, пока модуль выключен.
6. Удалите установленный модуль и убедитесь, что каталог попал в
   `data/modules/.trash`.

## 13. Соответствие архитектуре MikoPBX

| MikoPBX | Home AI Admin |
| --- | --- |
| `module.json` в корне модуля | `manifest.json` в корне модуля |
| `Setup/PbxExtensionSetup.php` | `backend/router.py` и `backend/services` |
| `App/Lib/Models/...` | `backend/models.py` + SQL-миграции |
| `Messages/.../public/...` | `frontend/src` и `frontend/dist` |
| `build-module.ps1` | `frontend/scripts/build-modules.mjs` |
| Установка ZIP через интерфейс | `POST /api/modules/install` + подтверждение |
| Включение/выключение модуля | `module.enable` / `module.disable` без рестарта |
| Перезапуск после смены backend-кода | Маркер `.pending-restart.json` и рестарт backend |

Главное отличие: MikoPBX устанавливает модуль как отдельное расширение
PHP-приложения, а Home AI Admin загружает Python-код в процесс FastAPI.
Поэтому перезапуск backend после установки обязателен, а доверие к коду
модуля — критично.

## 14. Полезные файлы ядра

| Файл | Назначение |
| --- | --- |
| `backend/core/manifest.py` | Схема и загрузка манифестов |
| `backend/core/module_loader.py` | Обнаружение, импорт, миграции, gate |
| `backend/core/module_registry.py` | Реестр загруженных модулей |
| `backend/core/module_installer.py` | ZIP, staging, шаблон, удаление |
| `backend/core/module_settings.py` | Настройки и секреты модулей |
| `backend/core/confirmations.py` | Подтверждения и реестр действий |
| `backend/core/module_actions.py` | Действия ядра `module.*` |
| `backend/api/routers/modules.py` | API управления модулями |
| `backend/api/routers/module_assets.py` | Выдача frontend-бандлов |
| `frontend/scripts/build-modules.mjs` | Сборка ESM-бандлов |
| `backend/tests/test_module_installer.py` | Тесты установщика |
