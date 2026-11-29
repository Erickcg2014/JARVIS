# JARVIS 2.0 — Asistente personal de productividad de Erick

Instrucciones para Claude Code cuando trabaja en este proyecto. Valen en tres casos:

- cuando el señor usa Claude Code a mano;
- en las mejoras que Jarvis se pide a sí mismo con «agrega a jarvis …»;
- cuando trabaja el **agente programador**: «Jarvis, pídele al agente que …» y la revisión nocturna de errores.

## Idioma y estilo

- Todo en español: comentarios, docstrings, mensajes al usuario y commits.
- Jarvis trata al usuario de «señor» / «señor Erick», en tono sereno y breve.
- Horas siempre en formato de 12 h: «7:30 a. m.», «1:00 p. m.», «12:00 m.». Usa `planificador.h12`. Nunca muestres «13:00» al señor.
- Los textos que se leen en voz alta no llevan markdown ni tablas.
- Zona horaria `America/Bogota`. El contenido de fe es católico.

## Arquitectura: 3 roles, mismo código

`JARVIS_ROL` en `.env` decide qué hace cada proceso (`services/seguridad.py`):

| Rol        | Dónde                                                                                           | Qué hace                                                                                                                             |
| ---------- | ----------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `servidor` | Oracle Cloud (Ubuntu, `/opt/jarvis/app`, systemd `jarvis`, Caddy en `jarvis-erick.duckdns.org`) | Cerebro: chat e IA, Telegram, horario, base de datos, scheduler, frontend. Login obligatorio.                                        |
| `agente`   | PC Windows (`pythonw -m backend.agente`, tarea programada «Jarvis Agente», como administrador)  | Solo lo del computador: apps, filtro y bloqueos, música en el PC, grabar reuniones, actas, documentos de GBA, Claude Code.           |
| `local`    | PC, para desarrollo                                                                             | Todo en un proceso: `uvicorn backend.main:app --reload --reload-dir backend` desde la raíz, como administrador (`start-jarvis.bat`). |

- **Puente** (`services/pc_puente.py`): el agente abre un WebSocket saliente a `wss://jarvis-erick.duckdns.org/api/agente`, autenticado con `AGENTE_TOKEN`. Por ahí:
  - el servidor le pide:
    - `atajos`: los de `ATAJOS_PC` = gba, reunion, agente, pc, actas;
    - `herramienta`: las de `HERRAMIENTAS_PC`;
    - `fn`: funciones del PC llamadas desde el servidor (blocker, music_service, reunion_service, pc_control);
    - `http`: el relay de `/reunion`;
  - el agente le envía: `estado`, `notificar`, `documento` y `errores`;
  - si el PC está apagado, el servidor responde `pc_puente.APAGADO`.
- **Despliegue:** un push a `main` activa `jarvis-actualizar.timer`, que cada 2 min corre `deploy/desplegar.sh`: pull, pip, build del frontend y reinicio.
  - Si el backend no arranca, vuelve solo a la versión anterior y avisa por Telegram.
  - **El agente del PC NO se actualiza solo:** necesita `git pull` y reiniciar la tarea.
- Lo que bloquea (archivos, red, audio) va con `asyncio.to_thread` o en un proceso aparte. Si el agente congela su event loop, el servidor lo da por desconectado. Por eso `grabador_reunion` corre en su propio proceso.

## Backend (`backend/`, FastAPI, Python 3.12)

- `main.py`: arranque por rol (`startup` para servidor y local; `iniciar_agente` para el PC), middleware de tiempos, avisos (`notify_all`, que va al WebSocket y a Telegram) y tareas en segundo plano.
- `agente.py`: el proceso del PC (WebSocket con reconexión, cola de avisos, log en `backend/data/agente.log`).
- `routers/`: endpoints. `chat.py` hace esto con cada mensaje:
  1. recorre `ATAJOS` (caminos rápidos sin IA), en este orden: personas → identidad → dichos → gba → reunion → agente → errores → bienestar → registro → pc → finanzas → actas → lecturas → modos → horario → música;
  2. si el PC está apagado y el mensaje lo necesita (`PIDE_PC`), responde `APAGADO`;
  3. si nada de lo anterior aplica, usa la IA;
  4. `_separar_voz` deja las `[etiquetas]` de tono solo en la voz.
- `services/`: la lógica.
  - **Conversación:**
    - `ai_service.py`: Claude Haiku con herramientas, memoria (`conversacion`, `memoria`), personalidad (`PERSONALIDAD`) y búsqueda web.
      Si una respuesta se corta por `CLAUDE_MAX_TOKENS` antes de actuar, pregunta «¿desea que continúe?» (estimado) y sigue solo con el «sí» (`ia_pendiente`). Si ya ejecutó herramientas, cierra sin repetirlas y nunca dice que hizo lo que no hizo.
    - `herramientas.py`: las herramientas de Claude (`TOOLS` y `ejecutar`). Las que cambian algo van en `MUTANTES`, porque se simulan en modo prueba.
    - `identidad.py`: «preséntate».
    - `personas_service.py`: familia e invitados. El **modo invitado** nunca revela datos ni actividades del señor.
    - `familia.py`: árbol genealógico. Guarda solo relaciones directas (padre o madre, pareja, hermano) y deduce el resto: abuelos, tíos, primos, sobrinos, suegros, yernos, cuñados, y el lado paterno o materno. El señor Erick es el nodo 0.
    - `dichos.py`.
  - **PC:**
    - `pc_atajos.py`, `pc_control.py` (apps; Gmail trabajo, personal y personal2), `proyectos.py` (proyectos, git, terminales, Claude Code), `music_service.py`.
    - `reunion_service.py` y `grabador_reunion.py`: graban en un proceso aparte.
    - `actas_service.py` (de Whisper a un acta en Word) y `documentos.py`.
  - **Productividad:**
    - `planificador.py`: horario v3. La plantilla está en `data/plantilla_horario.json`; tiene `planear`, `armar_semana`, cumplimiento y rachas.
    - `horario_edicion.py`: agregar, mover, renombrar, quitar y `cambiar_plantilla`.
    - `horario_atajos.py`: «acabo de despertarme», «comenzaré con…».
    - `horario_reglas.py`: las reglas que el horario nunca rompe. Todo cambio de hora pasa por aquí (`colocar`, `despejar`, `insertar_evento`) y `ordenar_dia` corre cada minuto y antes de guardar el calendario de mañana:
      - Nunca dos bloques a la vez: gana el de más prioridad; el otro va a un hueco DENTRO de su ventana o ese día no va (incumplido; justificado si lo canceló un evento). Nunca se encima ni se amontona.
      - Ventanas en `planificador.ventanas_para`: desde las 7:30 p. m. descanso; fines de semana sin DataCamp; gimnasio solo el sábado de 8 a 12 si no lleva 3 días; ayudar a mamá de 10:00 a 12:30; aseo general el sábado de 8:00 a 1:00 p. m.; estudio solo el sábado en la tarde; el domingo es descanso total (sin estudio, inglés ni ejercicio; el inglés no cuenta ese día). Pasado el plazo → incumplido.
      - Encima de algo fijo (ancla, reunión, evento, comida) no se agrega nada: se propone otra hora. Un evento sí cancela lo que había.
    - `horario_service.py`: avisos, procrastinación y bloqueo. Reglas que no se rompen:
      - Si el señor está ocupado, solo se corre lo que empieza DURANTE la ocupación y sigue en su hora, en cadena (`_hueco_desde`). Lo pasado nunca se mueve: queda para el reporte o la verificación de la noche.
      - Varios avisos en el mismo minuto van en un solo mensaje. Tras 2 avisos sin respuesta, silencio hasta que escriba (`marcar_interaccion` en chat y botones). Despertar, verificación y cama siempre avisan.
      - El bloqueo automático solo si interactuó hace menos de 2 h. Check-ins de reporte a las 12:30 y 5:30 p. m. si lleva ~3 h sin escribir.
      - Estudio y trabajo cuentan SOLO con confirmación: lo que Jarvis activa solo (origen `horario` / `procrastinacion`) no suma hasta «Ya estoy» / «ya estoy estudiando» (cuenta desde ahí) o «Sí, los N min» al final. `reportar_dia` aplica un reporte libre del día.
    - `objetivos_service.py`.
    - `scheduler.py` (APScheduler): 12:30 y 5:30 p. m. check-in de reporte, 8 p. m. horario de mañana, 9 p. m. cumplimiento, 10 p. m. Google Calendar, 8:40 p. m. errores.
    - `gcal.py`.
  - **Dominios:** `registro_rapido.py`, `bienestar_service.py`, `crecimiento_service.py` (lecturas bíblicas), `modes_service.py`, `blocker.py`.
  - **GBA (trabajo):**
    - `cuentas_cobro.py`: cuenta de cobro e informe, el día 25.
    - `actividades_gba.py`: el correo de los miércoles **solo se redacta, nunca se envía**.
  - **Finanzas:** `finanzas_service.py` y `finanzas_atajos.py`. Nunca registres montos ni cabeceras en los logs, y confirma antes de escribir.
  - `voz_service.py`: voz Fish Audio con caché en disco. `partir()` divide la respuesta en trozos crecientes. Si falla, se usa la voz del navegador.
  - `metricas.py`: tiempos y costos. El encabezado `X-Jarvis-Prueba: 1` activa el modo prueba (`es_prueba()`).
  - `productividad_db.py`: SQLite (`backend/data/productividad.db`), con los helpers `filas`, `fila`, `ejecutar`, `ajuste`, `guardar_ajuste`.
  - `telegram_bot.py`: bot con python-telegram-bot 21.
    - Los botones usan `callback_data` con prefijo (`obj:`, `blq:`, `pc:`, `chat:` …).
    - Si el texto pasa de 64 bytes, se guarda con `_cb`.
    - Los botones de las respuestas son `{"texto", "data": "chat:<mensaje>"}`.
  - **Celular:** `nextdns_service.py` bloquea con la API de NextDNS (DNS privado del celular) según el modo, el SOS, la noche (10:00 p. m. a 6:00 a. m.), los límites diarios (2 h por red social) y la detección por registros. Nunca bloquea WhatsApp, llamadas, Spotify ni Jarvis. Usa `NEXTDNS_API_KEY` y `NEXTDNS_PERFIL` del `.env`.
  - **Agente programador:**
    - `agente_dev.py`: trabaja en un worktree aparte, lanza Claude Code y deja los botones Aplicar, Ver cambios y Descartar.
    - `errores.py`: captura las líneas con «❌» y los tracebacks, y los agrupa por firma para la revisión nocturna.
- `data/*.json`: configuración que edita el usuario (`apps.json`, `proyectos.json`, `musica.json`, `bloqueos.json`, `gba.json`…).
  Nunca borres entradas del usuario: agrega, o migra con un campo `version`.

## Frontend (`frontend/`)

- Angular 18+ standalone, signals, `@if`/`@for` y PWA.
- No uses funciones flecha dentro de las plantillas; usa métodos del componente.
- Diseño futurista y sobrio, sin colores chillones.
- Páginas en `src/app/pages` (home, semana, objetivos, calendar, readings, tasks, notes, habits, login).
- `core/conexion.ts` reescribe las URLs a `/api` y agrega el token.
- El wake word «Jarvis» está en `core/services/wake-word.service.ts`; la voz, en `voice.service.ts`.

## Cómo agregar una función

1. **Orden frecuente y predecible:** atajo en el servicio que corresponda. Es una función `manejar(texto, origen)`
   que devuelve `{"respuesta", "accion"}` o `None` y normaliza con `music_service.norm`. Regístralo en `ATAJOS` de
   `routers/chat.py`, en el orden correcto. Si toca el PC, agrégalo también a `pc_puente.ATAJOS_PC`.
2. **Necesita interpretar lenguaje libre:** herramienta nueva en `herramientas.py`, con una descripción clara en español.
   Si cambia algo, agrégala a `MUTANTES`. Si corre en el PC, agrégala a `pc_puente.HERRAMIENTAS_PC`.
3. **Programada:** job en `scheduler.py`. Los avisos pasan por `_notify`, que respeta «no molestar».
4. Respeta el **modo prueba**: con `es_prueba()`, no cambies nada real.
5. Agrega de 1 a 3 casos a `backend/pruebas/bateria.py`.
6. Si usas una librería nueva, añádela a `requirements.txt`, y también a `deploy/requirements-servidor.txt` si corre en el servidor.

## Reglas de seguridad

- Los secretos van solo en `.env` (ANTHROPIC_API_KEY, TELEGRAM_TOKEN, AGENTE_TOKEN, FINANZAS_TOKEN, FISH_API_KEY…).
  Nunca en el código ni en commits.
- Nunca leas ni muestres `.env`, `credentials/`, `backend/data/` (son datos personales), los `*.db` ni las llaves.
- Nunca automatices **pagos** (seguridad social, PSE) ni el **envío** de correos: solo redacta.
- Avisa a los participantes cuando se graba una reunión.
- Nunca ejecutes comandos de shell armados con texto del usuario; usa listas de argumentos y catálogos cerrados.
- Las acciones delicadas (commit, push, borrar, editar código) piden confirmación con `_pedir_confirmacion` de `pc_atajos.py`.
- No toques el bloqueo del archivo hosts ni el DNS para familias, salvo que la tarea lo pida explícitamente.
- No hagas `git push` ni reescribas el historial. Con el agente programador, el señor aprueba cada cambio con «Aplicar».

## Si eres el agente programador

- Trabajas en una **copia** del repo (worktree en `%LOCALAPPDATA%\JarvisAgente`), en tu propia rama. No hay `.env`, ni `backend/data`, ni `node_modules`.
- No llames APIs reales. Revisa el frontend con cuidado, porque no puedes compilarlo.
- Haz **un** commit al terminar, con un mensaje que empiece por «Agente: ».
- Si la tarea es imposible, riesgosa o ambigua, no cambies nada y explica por qué.
- Si te pasan errores para revisar, separa los que son bugs del código (los arreglas) de los externos o pasajeros (red, PC apagado, límites de la API), que solo explicas.

## Verificación antes de terminar

- `python -m py_compile` sobre los archivos Python que tocaste.
- Si tocaste el frontend y existe `node_modules`, corre `ng build --configuration development` en la carpeta del frontend.
- Al terminar, resume en 3 a 5 viñetas qué cambiaste, qué archivos tocaste y cómo probarlo (por ejemplo, «diga “Jarvis, …”»).
  El agente programador manda ese resumen por Telegram, así que debe ser corto.
