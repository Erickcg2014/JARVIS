@echo off
title Jarvis - Quitar bloqueos (emergencia)

REM Quita del archivo hosts TODO lo que agregó Jarvis (bloqueo de modos y filtro).
REM Tus propias líneas del hosts no se tocan. Úsalo solo si algo falla.

net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
cd /d "%~dp0"

echo Deteniendo el modo activo y quitando bloqueos...
if exist backend\data\modo_activo.json del backend\data\modo_activo.json
call venv\Scripts\activate
python -c "from backend.services import blocker; print('Listo, bloqueos quitados.' if blocker.restaurar_hosts_original() else 'No pude editar hosts (¿administrador?).')"
echo.
echo Nota: el filtro de contenido volvera a activarse la proxima vez que inicies Jarvis.
pause