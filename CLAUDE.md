# JARVIS 2.0 — Asistente personal de productividad de Erick

Instrucciones para Claude Code cuando trabaja en este proyecto (incluidas las mejoras que
Jarvis se pide a sí mismo con «agrega a jarvis …»).

## Idioma y estilo

- Todo en español: comentarios, docstrings, mensajes al usuario y commits.
- Jarvis trata al usuario de «señor» / «señor Erick», en tono sereno y breve.
- Los textos que se leen en voz alta no llevan markdown ni tablas.

## Arquitectura

- `backend/`: FastAPI (Python 3.12, Windows). Arranca con
  `uvicorn backend.main:app --reload --reload-dir backend`, desde la raíz y como administrador (`start-jarvis.bat`).
  - `main.py`: arranque, middleware de tiempos, avisos (`notify_all` → WebSocket + Telegram) y tareas en segundo plano.
  - `routers/`: endpoints. `chat.py` recorre `ATAJOS` (caminos rápidos sin IA) y, si ninguno responde, usa la IA.
  - `services/`: la lógica. Las piezas clave:
    - `ai_service.py`: Claude Haiku con herramientas, memoria (`conversacion`, `memoria`) y la personalidad.
    - `herramientas.py`: las herramientas de Claude. Las que cambian algo van en `MUTANTES`, porque se simulan en modo prueba.
    - `pc_atajos.py`, `pc_control.py`, `proyectos.py`: apps, webs, rutinas, proyectos, git, terminales y Claude Code.
    - `registro_rapido.py`, `bienestar_service.py`, `crecimiento_service.py`, `music_service.py`, `modes_service.py`: atajos por dominio.
    - `horario_service.py`, `objetivos_service.py`, `scheduler.py` (APScheduler): horario, objetivos y avisos programados.
    - `voz_service.py`: voz Fish Audio con caché en disco; si falla, se usa la voz del navegador.
    - `metricas.py`: tiempos y costos. El encabezado `X-Jarvis-Prueba: 1` activa el modo prueba.
    - `productividad_db.py`: SQLite (`backend/data/productividad.db`), con los helpers `filas`, `fila`, `ejecutar`, `ajuste`, `guardar_ajuste`.
    - `telegram_bot.py`: bot (python-telegram-bot 21). Los botones usan `callback_data` con prefijo (`obj:`, `blq:`, `pc:`…).
  - `data/*.json`: configuración que el usuario edita (`apps.json`, `proyectos.json`, `musica.json`, `bloqueos.json`…).
    Nunca borres entradas del usuario: agrega, o migra con un campo `version`.
- `frontend/` (ajusta la ruta si es distinta): Angular 18+ standalone, signals, `@if`/`@for`, PWA.
  - No uses funciones flecha dentro de las plantillas; usa métodos del componente.
  - El diseño es futurista y sobrio, sin colores chillones.

## Cómo agregar una función

1. **Orden frecuente y predecible:** atajo en el servicio que corresponda (función `manejar(texto, origen)` que devuelve
   `{"respuesta", "accion"}` o `None`) y regístralo en `ATAJOS` de `routers/chat.py`, en el orden correcto.
2. **Necesita interpretar lenguaje libre:** herramienta nueva en `herramientas.py` (descripción clara en español);
   si cambia algo, agrégala a `MUTANTES`.
3. **Programada:** job en `scheduler.py`; los avisos pasan por `_notify` (respeta «no molestar»).
4. Agrega 1 a 3 casos a `backend/pruebas/bateria.py`.
5. Si usas una librería nueva, añádela a `requirements.txt`.

## Reglas de seguridad

- Secretos solo en `.env` (ANTHROPIC_API_KEY, TELEGRAM_TOKEN, TELEGRAM_CHAT_ID, FISH_API_KEY…). Nunca en el código ni en commits.
- Nunca ejecutes comandos de shell armados con texto del usuario; usa listas de argumentos y catálogos cerrados.
- Las acciones delicadas (commit, push, borrar, editar código) piden confirmación con `_pedir_confirmacion` de `pc_atajos.py`.
- No toques el bloqueo del archivo hosts ni el DNS para familias, salvo que la tarea lo pida explícitamente.
- No hagas `git push` ni reescribas el historial.

## Verificación antes de terminar

- `python -m py_compile` sobre los archivos Python que tocaste.
- Si tocaste el frontend: `ng build --configuration development` en la carpeta del frontend.
- Al terminar, resume en 3 a 5 viñetas qué cambiaste, qué archivos tocaste y cómo probarlo
  (por ejemplo: «diga “Jarvis, …”»).
