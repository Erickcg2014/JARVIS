@echo off
title Jarvis 2.0 - Launcher

REM ── Pedir permisos de administrador (necesarios para el bloqueo y el filtro) ──
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Solicitando permisos de administrador...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

REM Al elevar, Windows cambia la carpeta actual: volvemos a la del proyecto
cd /d "%~dp0"

echo.
echo  ============================================
echo   JARVIS 2.0 - Iniciando servicios...
echo   (modo administrador: bloqueo y filtro activos)
echo  ============================================
echo.

REM ── Backend (FastAPI) ──────────────────────────────────────────────────────
start "Jarvis Backend" cmd /k "cd /d %~dp0 && call venv\Scripts\activate && uvicorn backend.main:app --reload --reload-dir backend --host 0.0.0.0 --port 8000"

timeout /t 2 /nobreak >nul

REM ── Frontend (Angular) ─────────────────────────────────────────────────────
start "Jarvis Frontend" cmd /k "cd /d %~dp0frontend && ng serve --host 0.0.0.0 --open"

echo.
echo  Backend  :  http://localhost:8000
echo  Frontend :  http://localhost:4200
echo.
echo  Cierra las ventanas de terminal para detener los servicios.
echo.
pause