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

| Rol | Dónde | Qué hace |
|---|---|---|
| `servidor` | Oracle Cloud (Ubuntu, `/opt/jarvis/app`, systemd `jarvis`, Caddy en `jarvis-erick.duckdns.org`) | Cerebro: chat e IA, Telegram, horario, base de datos, scheduler, frontend. Login obligatorio. |
| `agente` | PC Windows (`pythonw -m backend.agente`, tarea programada «Jarvis Agente», como administrador) | Solo lo del computador: apps, filtro y bloqueos, música en el PC, grabar reuniones, actas, documentos de GBA, Claude Code. |
| `local` | PC, para desarrollo | Todo en un proceso: `uvicorn backend.main:app --reload --reload-dir backend` desde la raíz, como administrador (`start-jarvis.bat`). |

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
    - `estudio_service.py` (Fase ESTUDIO): rutas de estudio desde CSV (DataCamp principal, Backend secundaria, Servidores complemento). `importar()` siempre con vista previa y sin borrar avance (lo que no viene queda archivado); repetidos entre rutas por enlace + capítulo (se estudian una vez); fuentes de pago (Coursera, Udemy) en espera hasta «activé Coursera por N meses». CSV iniciales en `backend/estudio_inicial/`. API en `routers/estudio.py`; CSV por Telegram con botón «Aplicar».
    - `estudio_franjas.py` (Fase ESTUDIO, etapas 2 y 3): la jornada laboral se parte en franjas de 75 min (pausa 5; clave «trabajo», columnas `franja_tipo`, `ruta_id`, `estudio_bloque_id`, `estudio_items`, `descripcion`, `proyecto` en `bloques_dia`). `asignar_rango()` (lo llama `planificador.guardar`) decide trabajo/estudio: meta semanal por intensidad (normal 8 · intenso 13 · máximo 17), ~55 % ruta principal, secundaria rotando 2 módulos de Backend : 1 de Servidores (con Coursera pago, siempre Backend), mínimo 2 franjas de trabajo al día. Lo que elige el señor queda en `estudio_eleccion` (se respeta al rehacer). El contenido solo avanza con confirmación (etapa 5); los bloques largos van por sesiones. Recall 7:45 a. m. (bloque silencioso «recall» + mensaje del scheduler lun–vie con preguntas, refuerzos y «Para hoy tiene…», botones `est:*`). Viernes 2:00 p. m. «Cierre semanal de estudio» (90 min). Frases: «en esta franja voy a estudiar …», «la franja de las 2 es de trabajo en SolidarIA», «nuevo proyecto: …», «nivel de estudio intenso», «fallé en …» / «refuerzo: …».
    - `estudio_guia.py` (Fase ESTUDIO, etapa 4): microbloques dentro de cada franja. Protocolos: Conceptos (K1 exploración 10 · K2 mapa 30 · K3 resumen 20 · K4 recall 15 con las preguntas del CSV) para Servidores y cursos teóricos; Código (C0 recall en código 10 · C1 ver con pausa activa 25 · C2 reescribir sin copiar 20 · C3 variar 15 · C4 commit + resumen 5) para Java/Python/SQL; Trabajo con IA por nivel A aprender / B entender / C trámite (T1 plan · T2 primero usted · T3 con la IA · T4 revisar · T5 cerrar; columna `nivel_ia`, B por defecto). Se escalan a la duración real de la franja. `tic()` (desde `horario_service.revisar`) manda la guía cuando la franja arranca y avisa cada cambio de paso (respeta el silencio; «sin avisos de pasos» los apaga). Estado en ajuste `guia:<bd_id>`. API `GET /estudio/ahora` (tarjeta «Ahora»), `POST /estudio/franjas/{id}/siguiente|nivel`. Frases: «siguiente paso», «¿en qué paso voy?», «esta tarea es nivel C». Botones `guia:sig:<id>` y `guia:niv:<id>:<A|B|C>`.
    - `estudio_avance.py` (Fase ESTUDIO, etapa 5): el temario SOLO avanza con confirmación. «terminé el capítulo» (o lección/video/bloque; «terminé 2 capítulos»; «terminé el curso/módulo» = todo el módulo; «terminé la sesión» en bloques largos, columna `sesiones_hechas`) marca hecho en orden y dice qué sigue y en qué franja; «avancé hasta X» = avance parcial (lección del capítulo actual, «lección 3», o un capítulo del mismo módulo; por nombre exacto en cualquier módulo). Contexto: franja de estudio en curso o de las últimas 4 h, la ruta nombrada o la última de la bitácora. Tras cada avance se reacomodan las franjas de la semana. Tablas `estudio_bitacora` (hecho/avance/sesion/nota/concepto/entendido) y `estudio_conceptos` («no entendí X» solo con franja de estudio reciente; «concepto pendiente: X», «ya entendí X», «conceptos pendientes», «bitácora: …», «mi bitácora de hoy/de la semana»). Los conceptos pendientes salen en el mensaje de las 7:45. Botones `guia:term|av|fin:<id>`; API `POST /estudio/franjas/{id}/termine|avance|terminar`, `/estudio/conceptos`, `/estudio/bitacora`.
    - `estudio_cierre.py` (Fase ESTUDIO, etapa 6): resumen semanal (franjas cumplidas, horas y capítulos por ruta, recall, refuerzos, conceptos) que el scheduler manda el viernes 1:50 p. m. si hay «Cierre semanal de estudio»; el bloque usa la guía `estudio_guia` con el protocolo «cierre» (W1 conceptos 25 · W2 refuerzos 20 · W3 mapa 20 · W4 plan 15 · W5 bitácora 10). Fechas estimadas: ritmo real (bitácora, últimas 4 semanas, desde 1 semana de datos) o planeado (intensidad × 55 % principal + bloques de DataCamp; secundaria 2/3 y complemento 1/3, o todo a Backend con Coursera activo); alerta si una fuente de pago no alcanza antes de vencer. Frases: «¿cuándo termino datacamp?», «fechas estimadas», «resumen de la semana de estudio». API `GET /estudio/estimados`, `/estudio/semana`.
    - `notas_voz.py` (etapa 6): nota de voz de Telegram sin «acta» → `data/notas_voz/` + tabla `notas_voz` → se transcribe en el PC (agente, `MODULOS_FN` incluye `notas_voz`; usa `actas_service._transcribir`, el mismo proyecto Transcripciones con faster-whisper) al conectar el PC, al llegar la nota o cada 15 min. Transcrita en ≤ 10 min → se procesa como mensaje escrito (`telegram_bot.procesar_texto_de_voz`); más vieja → se muestra con botones `voz:msg|bit|con|ok:<id>` (no se ejecutan órdenes viejas sin preguntar). Máx. 5 MB. Frases: «mis notas de voz», «transcribe las notas de voz». API `/estudio/voz`.
    - Frontend (Fase ESTUDIO, etapa 7): `core/services/estudio.service.ts` (API /estudio), `shared/components/ahora-card` (tarjeta «Ahora»: franja en curso, paso actual con cuenta regresiva, pasos, capítulos de la franja con ✓, botones Siguiente paso / Terminé el capítulo / Avancé hasta… o nivel A/B/C y Terminé en trabajo; refresca cada 30 s; versión compacta en el inicio, oculta al conversar) y la página `/estudio` «Plan de estudio» (intensidad, franjas de hoy con selector trabajo/proyecto/ruta, rutas con avance, ETA, fuentes de pago, árbol fase → módulo → capítulos con ✓/▶/↩, conceptos, refuerzos, proyectos, importar CSV con vista previa y bitácora). `POST /estudio/bloques/{id}` pasa por el flujo de avance (bitácora + reacomodar franjas). `GET /estudio/ahora` trae `items` de la franja con su estado.
    - IA (Fase ESTUDIO, etapa 8): herramientas `ver_estudio` (ahora/hoy/rutas/estimados/semana/bitacora/conceptos), `cambiar_franja`, `avance_estudio` (termine/avance; el temario solo avanza con confirmación) y `gestionar_estudio` (concepto, entendi, refuerzo, reforzado, nota, intensidad, activar/pausar fuente, proyecto, siguiente_paso, nivel_ia); reglas en `ai_service.PERSONALIDAD` y una línea por ruta + la franja actual en `_contexto_estudio()`. Integración: las franjas (clave «trabajo» y «cierre_estudio») terminan a su hora aunque empiecen tarde (`horario_reglas.intervalo`, `comenzar` y la guía usan el tiempo que queda); algo iniciado tarde que choca con un bloque fijo se acorta (`ordenar_dia`); el modo pomodoro no se pasa del tiempo pedido (`modes_service._plan`); un modo de otra franja no da por iniciada la siguiente; «comenzaré con …» ignora sesiones viejas. En el trabajo la guía solo avisa al empezar (los pasos T1–T5 con «con avisos de pasos en el trabajo»).
    - Ajustes dic 2026 (descanso, lectura, música, familia): la franja antes del almuerzo (`estudio_franjas.es_pre_almuerzo`) pregunta a las 12 «¿bloque o descanso?» si quedan descansos (`DESCANSOS_SEMANA` = 2, lun–dom; elección tipo «descanso», franja_tipo «descanso»); si era estudio se repone en los días siguientes o, si era el último día laboral, el sábado en la tarde (clave `estudio_repuesto`, sin avisos). Planificador: «Lectura» 30 min justo después del almuerzo y la loza (rota Literatura/Medicina/Ajedrez, domingo libre; objetivo «Lectura de la tarde»), cierre del viernes después de la lectura, guitarra y piano 30 min sábado y domingo en la tarde (objetivos «Guitarra» y «Piano» 2/semana), «🌙 Descanso y desconexión» de 7:30 a 9:30 p. m. (REGLAS_HORARIO = 5). Días tranquilos (`dia_tranquilo`: sábado, domingo, festivo, descanso): solo `FIJOS_FINDE` (misa, aseo general, ayudar a mamá, Sacha) y eventos avisan, una vez y suave; nada de preaviso, rescate ni bloqueo; en la verificación lo demás es «opcional» (si lo hizo suma, si no, no cuenta) y el cierre del día no muestra riesgos. `tarde_familia.py`: «mañana en la tarde comparto con mi mamá» / botón de la revisión de las 8 p. m. / herramienta `tarde_en_familia`: bloque evento desde que termina la jornada hasta 7:30 p. m. (o hasta la misa); entre semana lo de esa tarde pasa al día siguiente si cabe (si no, se cancela); si mañana es fin de semana o festivo se ofrece con botones `fam:<id>` (única excepción con DataCamp en fin de semana); en fin de semana solo se cancela.
    - `agenda.py` (dic 2026): recordatorios, tareas, actividades y eventos (tabla `agenda`). Recordatorio y tarea NO son bloques: con hora se avisan a esa hora (botones `agl` listo · `agp` +1 h · `agm` mañana); sin hora salen a las 8:01 a. m. y 2:01 p. m. (`lista_texto`) y lo no marcado sigue en los días siguientes (`agx` = ya no). Sin hora Jarvis pregunta «¿Desea que lo registre a una hora específica?»; a los 10 min repregunta y 10 min después queda «durante el día» (actividad: Jarvis busca el espacio; evento sin hora: recordatorio del día). Evento sin fin: 1 h y pregunta la duración (`agd`). Actividad: sin duración pregunta (1 h por defecto); de trabajo (proyectos, caracterizaciones…) va en las franjas (`estudio_eleccion` con proyecto); personal en horas de trabajo pregunta «¿desea que reemplace el bloque de trabajo…?» (`agy`/`agz`). Repetición solo si se dice («cada mes el 5», «todos los lunes»: plantilla + instancias diarias). 9:02 p. m.: «¿Las hizo?» para tareas y actividades (`ags`/`agn` → mañana / otro día / ya no va). Respuestas cortas («a las 6 pm», «2 horas», «el lunes») se toman para la última pregunta (25 min). Herramienta IA `agenda` (reemplaza `crear_tarea`); «recuerda que…» sigue siendo memoria. `/tasks` (página Tareas) lee y escribe la agenda.
      Tareas con vencimiento (columna `vence`): por defecto 7 días después de su fecha; «vence el 12 de diciembre», «fecha límite…», «a más tardar el viernes» lo fijan (`buscar_vence`). Las listas muestran «vence…», «⏳ vence mañana», «⚠️ vence HOY»; al vencer sin hacerse se avisa una vez (desde las 8 a. m.) con hoy / mañana / otro día / ya no va y sale de la lista (estado `vencida`); reprogramarla después del vencimiento lo corre a ese día. En la app, «fecha límite» = vencimiento.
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
