@echo off
rem ============================================================
rem  Home AI Admin - остановка backend и frontend на Windows
rem ============================================================
setlocal EnableExtensions
chcp 65001 >nul
title Home AI Admin - остановка
cd /d "%~dp0"
set "ROOT=%CD%"

echo.
echo  Останавливаю Home AI Admin ...
echo.

call :stop_service backend "Backend"
call :stop_service frontend "Frontend"

rem Резервный вариант для окон, запущенных старой версией bat.
taskkill /FI "WINDOWTITLE eq Home AI Admin - Backend*" /T /F >nul 2>&1
taskkill /FI "WINDOWTITLE eq Home AI Admin - Frontend*" /T /F >nul 2>&1

echo.
echo Ollama не останавливается: она может использоваться другими программами.
echo Если сервисы запускались вручную, закройте их окна.
echo.
if /I not "%~1"=="/nopause" pause
exit /b 0

:stop_service
set "SVC_ID=%~1"
set "SVC_LABEL=%~2"
set "PIDFILE=%ROOT%\.run\%SVC_ID%.pid"
if not exist "%PIDFILE%" (
    echo %SVC_LABEL%: PID-файл не найден.
    exit /b 0
)
set "SVC_PID="
set /p SVC_PID=<"%PIDFILE%"
if not defined SVC_PID (
    echo %SVC_LABEL%: PID-файл пуст.
    del /Q "%PIDFILE%" >nul 2>&1
    exit /b 0
)
tasklist /FI "PID eq %SVC_PID%" 2>nul | find /I "powershell.exe" >nul
if errorlevel 1 (
    echo %SVC_LABEL%: PID %SVC_PID% уже занят другим процессом - не трогаю.
    del /Q "%PIDFILE%" >nul 2>&1
    exit /b 0
)
taskkill /PID %SVC_PID% /T /F >nul 2>&1
if errorlevel 1 (
    echo %SVC_LABEL%: процесс уже не запущен.
) else (
    echo %SVC_LABEL% остановлен.
)
del /Q "%PIDFILE%" >nul 2>&1
exit /b 0
