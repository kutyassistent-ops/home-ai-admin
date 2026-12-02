@echo off
rem ============================================================
rem  Home AI Admin - запуск на Windows
rem  Двойной клик или:
rem    start-windows.bat [/nopause] [/nobrowser]
rem    start-windows.bat /prod        - production-сборка Next.js
rem    start-windows.bat /autostart   - добавить в автозапуск Windows
rem    start-windows.bat /noautostart - убрать из автозапуска
rem ============================================================
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
title Home AI Admin
cd /d "%~dp0"
set "ROOT=%CD%"
set "PAUSE_AT_END=1"
set "OPEN_BROWSER=1"
set "PROD=0"
set "AUTOSTART="

:parse_args
if "%~1"=="" goto :args_done
if /I "%~1"=="/nopause" set "PAUSE_AT_END=0"
if /I "%~1"=="--no-pause" set "PAUSE_AT_END=0"
if /I "%~1"=="/nobrowser" set "OPEN_BROWSER=0"
if /I "%~1"=="--no-browser" set "OPEN_BROWSER=0"
if /I "%~1"=="/prod" set "PROD=1"
if /I "%~1"=="--prod" set "PROD=1"
if /I "%~1"=="/autostart" set "AUTOSTART=install"
if /I "%~1"=="--autostart" set "AUTOSTART=install"
if /I "%~1"=="/noautostart" set "AUTOSTART=remove"
if /I "%~1"=="--no-autostart" set "AUTOSTART=remove"
shift
goto :parse_args
:args_done

if defined AUTOSTART (
    call :set_autostart "%AUTOSTART%"
    set "AUTOSTART_RESULT=!errorlevel!"
    if "%PAUSE_AT_END%"=="1" pause
    exit /b !AUTOSTART_RESULT!
)

echo.
echo  Home AI Admin - локальный запуск
echo  Корень проекта: %ROOT%
if "%PROD%"=="1" echo  Режим: production
echo.

rem ---------- 1. Python ----------
set "PY=%ROOT%\.venv\Scripts\python.exe"
set "NEED_PY_DEPS="
if exist "%PY%" goto :python_ready

call :find_base_python
if not defined BASE_PY goto :no_python

echo [1/6] Создаю виртуальное окружение .venv ...
%BASE_PY% -m venv "%ROOT%\.venv"
if errorlevel 1 goto :fail
set "PY=%ROOT%\.venv\Scripts\python.exe"
set "NEED_PY_DEPS=1"

:python_ready
if not exist "%PY%" goto :no_python
if defined NEED_PY_DEPS (
    call :install_py_deps
) else (
    "%PY%" -c "import fastapi, uvicorn, sqlalchemy, aiosqlite, pydantic, cryptography, httpx" >nul 2>&1
    if errorlevel 1 call :install_py_deps
)

rem ---------- 2. .env ----------
if exist "%ROOT%\.env" (
    echo [2/6] .env уже есть - оставляю как есть.
) else (
    echo [2/6] Создаю .env и генерирую ключи ...
    copy /Y "%ROOT%\.env.example" "%ROOT%\.env" >nul
    if errorlevel 1 goto :fail
    "%PY%" -c "import base64,pathlib,re,secrets; p=pathlib.Path('.env'); s=p.read_text(encoding='utf-8'); s=re.sub(r'(?m)^SECRET_KEY=.*$','SECRET_KEY='+secrets.token_urlsafe(48),s); s=re.sub(r'(?m)^SECRETS_ENCRYPTION_KEY=.*$','SECRETS_ENCRYPTION_KEY='+base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),s); p.write_text(s,encoding='utf-8')"
    if errorlevel 1 goto :fail
)

rem ---------- 3. Node.js ----------
echo [3/6] Проверяю Node.js ...
call :find_node
if not defined NODE_DIR (
    call :offer_node_install
    call :find_node
)
if not defined NODE_DIR goto :no_node
set "PATH=%NODE_DIR%;%PATH%"
set "NODE_EXE=%NODE_DIR%node.exe"
echo [3/6] Node.js найден: %NODE_EXE%

rem ---------- 4. npm ----------
if exist "%ROOT%\frontend\node_modules\next\dist\bin\next" (
    echo [4/6] npm-зависимости уже установлены.
) else (
    echo [4/6] Устанавливаю npm-зависимости - это может занять несколько минут ...
    pushd "%ROOT%\frontend"
    if exist "%ROOT%\frontend\package-lock.json" (
        call npm ci
    ) else (
        call npm install
    )
    if errorlevel 1 (
        popd
        goto :fail
    )
    popd
)

echo Собираю бандлы модулей ...
"%NODE_EXE%" "%ROOT%\frontend\scripts\build-modules.mjs"
if errorlevel 1 goto :fail

if "%PROD%"=="1" (
    echo [4/6] Собираю production-бандл Next.js - это может занять минуту ...
    pushd "%ROOT%\frontend"
    call "%NODE_EXE%" "%ROOT%\frontend\node_modules\next\dist\bin\next" build
    if errorlevel 1 (
        popd
        goto :fail
    )
    popd
)

rem ---------- 5. Ollama ----------
call :start_ollama

rem ---------- 6. Backend + frontend ----------
if not exist "%ROOT%\.run" mkdir "%ROOT%\.run"
call :port_busy 8000
if not errorlevel 1 (
    echo Backend уже слушает порт 8000.
) else (
    echo [5/6] Запускаю backend ...
    start "Home AI Admin - Backend" /D "%ROOT%" powershell -NoExit -NoProfile -Command "Set-Content -Path '.run\backend.pid' -Value $PID -Encoding Ascii; & '%PY%' -m uvicorn backend.main:app --host 127.0.0.1 --port 8000"
)
call :wait_backend
if errorlevel 1 goto :backend_failed

call :port_busy 3000
if not errorlevel 1 (
    echo Frontend уже слушает порт 3000.
) else (
    echo [6/6] Запускаю frontend ...
    if "%PROD%"=="1" (
        start "Home AI Admin - Frontend" /D "%ROOT%\frontend" powershell -NoExit -NoProfile -Command "Set-Content -Path '..\.run\frontend.pid' -Value $PID -Encoding Ascii; & '%NODE_EXE%' 'node_modules\next\dist\bin\next' start -p 3000"
    ) else (
        start "Home AI Admin - Frontend" /D "%ROOT%\frontend" powershell -NoExit -NoProfile -Command "Set-Content -Path '..\.run\frontend.pid' -Value $PID -Encoding Ascii; & '%NODE_EXE%' 'node_modules\next\dist\bin\next' dev -p 3000"
    )
)
call :wait_frontend
if errorlevel 1 goto :frontend_failed

set "SETUP="
powershell -NoProfile -Command "$v='unknown'; try { $v=(Invoke-RestMethod 'http://127.0.0.1:8000/api/auth/status' -TimeoutSec 3).setup_required } catch {}; Set-Content -Path '%TEMP%\hai-setup.txt' -Value $v -Encoding Ascii"
set /p SETUP=<"%TEMP%\hai-setup.txt"
del /Q "%TEMP%\hai-setup.txt" >nul 2>&1
if /I "%SETUP%"=="True" (
    echo.
    echo  ПЕРВЫЙ ЗАПУСК
    echo  Откройте http://127.0.0.1:3000/setup
    echo  Токен настройки напечатан в окне "Home AI Admin - Backend".
)

set "MODELS="
powershell -NoProfile -Command "$v=-1; try { $m=(Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 3).models; if ($m) { $v=$m.Count } else { $v=0 } } catch {}; Set-Content -Path '%TEMP%\hai-models.txt' -Value $v -Encoding Ascii"
set /p MODELS=<"%TEMP%\hai-models.txt"
del /Q "%TEMP%\hai-models.txt" >nul 2>&1
if "%MODELS%"=="0" echo [ВНИМАНИЕ] В Ollama нет моделей. Загрузите: ollama pull qwen3:8b
if "%MODELS%"=="-1" echo [ВНИМАНИЕ] Ollama недоступна - чат будет работать без модели.

if "%OPEN_BROWSER%"=="1" start "" "http://127.0.0.1:3000"

echo.
echo  Готово: http://127.0.0.1:3000
echo  Backend: http://127.0.0.1:8000/docs
if "%PROD%"=="1" echo  Режим: production (next start). Для изменений перезапустите с /prod.
echo  Окна "Backend" и "Frontend" должны оставаться открытыми.
echo.
if "%PAUSE_AT_END%"=="1" pause
exit /b 0

rem ============================================================
rem  Подпрограммы
rem ============================================================

:set_autostart
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\scripts\windows-autostart.ps1" -Action %~1 -Root "%ROOT%"
if errorlevel 1 (
    echo.
    echo [ОШИБКА] Не удалось изменить автозапуск.
    echo Проверьте права на папку автозагрузки Windows.
    exit /b 1
)
if /I "%~1"=="install" (
    echo.
    echo Автозапуск включён.
    echo Ярлык добавлен в папку автозагрузки Windows.
    echo При входе в систему приложение запустится без открытия браузера.
) else (
    echo.
    echo Автозапуск отключён.
)
exit /b 0

:find_base_python
set "BASE_PY="
py -3.12 -c "import sys" >nul 2>&1
if not errorlevel 1 (
    set "BASE_PY=py -3.12"
    exit /b 0
)
py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "BASE_PY=py -3"
    exit /b 0
)
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "BASE_PY=python"
    exit /b 0
)
exit /b 0

:install_py_deps
echo [*] Устанавливаю Python-зависимости - это может занять несколько минут ...
"%PY%" -m pip install --upgrade pip
if errorlevel 1 goto :fail
"%PY%" -m pip install -r "%ROOT%\backend\requirements.txt"
if errorlevel 1 goto :fail
exit /b 0

:find_node
set "NODE_DIR="
if defined NODE_EXE (
    if exist "%NODE_EXE%" for %%I in ("%NODE_EXE%") do set "NODE_DIR=%%~dpI"
)
if defined NODE_DIR exit /b 0
where node >nul 2>&1
if not errorlevel 1 (
    for /f "delims=" %%N in ('where node') do (
        for %%I in ("%%N") do set "NODE_DIR=%%~dpI"
        goto :find_node_done
    )
)
if exist "%ProgramFiles%\nodejs\node.exe" set "NODE_DIR=%ProgramFiles%\nodejs\"
if not defined NODE_DIR if exist "%LOCALAPPDATA%\Programs\nodejs\node.exe" set "NODE_DIR=%LOCALAPPDATA%\Programs\nodejs\"
if not defined NODE_DIR if exist "%ROOT%\tools\node\node.exe" set "NODE_DIR=%ROOT%\tools\node\"
:find_node_done
exit /b 0

:offer_node_install
echo.
echo  Node.js 20+ не найден - он нужен для интерфейса.
where winget >nul 2>&1
if errorlevel 1 exit /b 0
choice /C YN /N /M "Установить Node.js LTS через winget? [Y/N] "
if errorlevel 2 exit /b 0
echo Устанавливаю Node.js LTS ...
winget install --id OpenJS.NodeJS.LTS -e --accept-source-agreements --accept-package-agreements
exit /b 0

:start_ollama
powershell -NoProfile -Command "try { Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 2 | Out-Null; exit 0 } catch { exit 1 }"
if not errorlevel 1 (
    echo Ollama уже запущена.
    exit /b 0
)
set "OLLAMA_EXE="
where ollama >nul 2>&1
if not errorlevel 1 (
    for /f "delims=" %%O in ('where ollama') do (
        set "OLLAMA_EXE=%%O"
        goto :ollama_found
    )
)
if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" set "OLLAMA_EXE=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
:ollama_found
if not defined OLLAMA_EXE (
    echo [ВНИМАНИЕ] Ollama не найдена. Чат будет недоступен, остальное работает.
    exit /b 0
)
echo Запускаю Ollama ...
start "Ollama" /min "%OLLAMA_EXE%" serve
powershell -NoProfile -Command "$d=(Get-Date).AddSeconds(30); while ((Get-Date) -lt $d) { try { Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 2 | Out-Null; exit 0 } catch {}; Start-Sleep -Milliseconds 500 }; exit 1"
if errorlevel 1 echo [ВНИМАНИЕ] Ollama не ответила за 30 секунд - смотрите её окно.
exit /b 0

:port_busy
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort %1 -State Listen -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
exit /b %errorlevel%

:wait_backend
powershell -NoProfile -Command "$d=(Get-Date).AddSeconds(90); while ((Get-Date) -lt $d) { try { $r=Invoke-RestMethod 'http://127.0.0.1:8000/api/health' -TimeoutSec 2; if ($r.status -eq 'ok') { exit 0 } } catch {}; Start-Sleep -Milliseconds 700 }; exit 1"
exit /b %errorlevel%

:wait_frontend
powershell -NoProfile -Command "$d=(Get-Date).AddSeconds(150); while ((Get-Date) -lt $d) { try { $r=Invoke-WebRequest 'http://127.0.0.1:3000' -TimeoutSec 3 -UseBasicParsing; if ($r.StatusCode -eq 200) { exit 0 } } catch {}; Start-Sleep -Milliseconds 1000 }; exit 1"
exit /b %errorlevel%

rem ============================================================
rem  Ошибки
rem ============================================================

:no_python
echo.
echo [ОШИБКА] Python 3.12+ не найден.
echo Установите Python: winget install Python.Python.3.12
goto :end_error

:no_node
echo.
echo [ОШИБКА] Node.js 20+ не найден.
echo Установите Node.js LTS: winget install OpenJS.NodeJS.LTS
echo Либо распакуйте portable Node в tools\node.
goto :end_error

:backend_failed
echo.
echo [ОШИБКА] Backend не ответил на http://127.0.0.1:8000/api/health.
echo Откройте окно "Home AI Admin - Backend" и посмотрите ошибку.
goto :end_error

:frontend_failed
echo.
echo [ОШИБКА] Frontend не ответил на http://127.0.0.1:3000.
echo Откройте окно "Home AI Admin - Frontend" и посмотрите ошибку.
goto :end_error

:fail
echo.
echo [ОШИБКА] Предыдущая команда завершилась с ошибкой.
goto :end_error

:end_error
echo.
if "%PAUSE_AT_END%"=="1" pause
exit /b 1
