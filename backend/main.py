"""
backend/main.py — Fase 11: objetivos, horario, bienestar, memoria, crecimiento y métricas
"""
import asyncio
import sys
import time


def _desactivar_modo_seleccion():
    """
    En Windows, si haces clic dentro de la terminal, entra en modo «Seleccionar» (QuickEdit)
    y el programa se CONGELA la próxima vez que escribe algo. Esto lo desactiva para la
    ventana del backend (puedes seguir copiando texto con clic derecho → Marcar).
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        entrada = kernel32.GetStdHandle(-10)               # STD_INPUT_HANDLE
        modo = ctypes.c_uint32()
        if kernel32.GetConsoleMode(entrada, ctypes.byref(modo)):
            ENABLE_QUICK_EDIT_MODE, ENABLE_EXTENDED_FLAGS = 0x0040, 0x0080
            kernel32.SetConsoleMode(entrada, (modo.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS)
    except Exception:
        pass


_desactivar_modo_seleccion()

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from .db.database import init_db
from .routers import (chat, tasks, calendar, notes, habits, reminders, music, modes, productividad, crecimiento,
                      metricas_router, voz, plan, reunion)
from .routers.websocket import router as ws_router, get_manager
from .services.scheduler import init_scheduler, stop_scheduler, set_notify_callback, notify_dict
from .services import (telegram_bot, modes_service, productividad_db, objetivos_service,
                       horario_service, bienestar_service, crecimiento_service, metricas)
from .services import seguridad, pc_puente
from .services.seguridad import ROL

app = FastAPI(title="Jarvis API", version="2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
# Login (en el servidor siempre; en el PC solo si hay JARVIS_CLAVE_HASH). Va por fuera de todo.
app.add_middleware(seguridad.Autenticacion)


@app.middleware("http")
async def medir_tiempo(request: Request, call_next):
    """Agrega X-Response-Time-ms a cada respuesta y avisa de lo que pase de 1,5 s."""
    t0 = time.perf_counter()
    respuesta = await call_next(request)
    ms = (time.perf_counter() - t0) * 1000
    respuesta.headers["X-Response-Time-ms"] = f"{ms:.0f}"
    if ms > 1500 and not request.url.path.startswith("/chat"):
        print(f"🐢 {request.method} {request.url.path} tardó {ms:.0f} ms")
    return respuesta


@app.on_event("startup")
async def startup():
    if ROL == "agente":
        return                       # el agente arranca con iniciar_agente() (backend/agente.py)
    print(f"🧭 Jarvis en modo «{ROL}»")
    from .services import errores
    errores.instalar_captura()           # «❌ …» y tracebacks → para el agente programador
    if ROL == "servidor":
        pc_puente.instalar_proxies()     # filtro, bloqueos y música se ejecutan en el PC
    init_db()

    manager = get_manager()

    # Base de datos de productividad + datos iniciales
    productividad_db.init()
    objetivos_service.sembrar()
    horario_service.sembrar()
    bienestar_service.iniciar_contador_si_falta()
    crecimiento_service.init()
    metricas.init()
    from .services import planificador
    planificador.init()
    from .services import personas_service
    personas_service.init()
    from .services import dichos
    dichos.init()
    from .services import cuentas_cobro
    cuentas_cobro.init()
    from .services import estudio_service          # Fase ESTUDIO: rutas desde CSV (la 1.ª vez carga las iniciales)
    try:
        estudio_service.cargar_iniciales()
        from .services import estudio_franjas      # Etapas 2 y 3: franjas, proyectos, recall y refuerzos
        estudio_franjas.init()
        from .services import estudio_guia         # Etapa 4: microbloques y nivel A/B/C
        estudio_guia.init()
        from .services import estudio_avance       # Etapa 5: avance confirmado, bitácora y conceptos
        estudio_avance.init()
        from .services import notas_voz            # Etapa 6: cola de notas de voz (se transcriben en el PC)
        notas_voz.init()
        from .services import agenda               # recordatorios, tareas, actividades y eventos
        agenda.init()
    except Exception as e:
        print(f"⚠️ Rutas de estudio: {e!r}")

    # Cada aviso llega a la app (WebSocket) y al celular (Telegram).
    # Los "privados" (contador, SOS) van SOLO a Telegram: nunca a la voz del PC.
    async def notify_all(data: dict):
        from .services import reunion_service
        # Grabando una reunión: nada por los parlantes (solo Telegram), para no quedar en el audio.
        # Con invitados presentes tampoco: los avisos son privados del señor Erick.
        if data.get("tipo") != "privado" and not reunion_service.grabando() and not personas_service.modo_invitado():
            await manager.broadcast(data)
        await telegram_bot.send_to_owner(data["mensaje"], data.get("botones"))

    set_notify_callback(notify_all)
    pc_puente.set_notify(notify_all)             # avisos que manda el agente del PC
    modes_service.set_notify(notify_all)
    bienestar_service.set_notify(notify_all)
    horario_service.set_notify(notify_dict)      # pasa por "no molestar"
    from .services import actas_service, proyectos
    proyectos.set_notify(notify_all)             # respuestas de Claude Code, avisos de git
    actas_service.set_notify(notify_all)         # pasos del agente de actas
    from .services import reunion_service
    reunion_service.set_notify(notify_all)       # grabación de reuniones
    # Celular: bloqueos con NextDNS (si está configurado en el .env)
    from .services import nextdns_service
    nextdns_service.set_notify(notify_all)
    asyncio.create_task(nextdns_service.vigilar())
    if ROL == "local":
        asyncio.create_task(proyectos.vigilar_tareas())   # en el servidor esto lo hace el agente
        from .services import agente_dev
        agente_dev.set_notify(notify_all)
        asyncio.create_task(agente_dev.vigilar())
    else:
        # Cada vez que el PC se conecta: reaplica el bloqueo nocturno y el modo activo
        pc_puente.al_conectar(bienestar_service.aplicar_noche)
        pc_puente.al_conectar(modes_service.restaurar_al_iniciar)
        from .services import notas_voz
        pc_puente.al_conectar(notas_voz.procesar_cola)        # notas de voz en cola → se transcriben ya
    init_scheduler()
    # Lo que toca la red o el archivo hosts corre en segundo plano: la API queda lista al instante
    asyncio.create_task(_arranque_en_segundo_plano())
    if ROL == "local":
        asyncio.create_task(_vigilar_filtro())   # en el servidor lo vigila el agente
    print("✅ Jarvis backend listo (Telegram y bloqueos se conectan en segundo plano)")


async def _vigilar_filtro():
    """Cada 30 min revisa que el DNS para familias siga puesto; si alguien lo cambió, lo restaura."""
    from .services import blocker
    while True:
        await asyncio.sleep(30 * 60)
        try:
            await blocker.aplicar_filtro_adulto()
        except Exception as e:
            print(f"⚠️ Vigilancia del filtro: {e!r}")


async def _preparar_extras():
    """Lectura del día y frases fijas de la voz, para que salgan al instante."""
    from .services import crecimiento_service, finanzas_service, planificador, voz_service
    for nombre, tarea, limite in [("lectura de hoy", crecimiento_service.precalentar, 60),
                                  ("voz de Jarvis", voz_service.precalentar, 240),
                                  ("horario de la semana", planificador.preparar_al_iniciar, 120),
                                  ("pagos al calendario", finanzas_service.sincronizar_calendario_pagos, 90)]:
        try:
            await asyncio.wait_for(tarea(), limite)
        except Exception as e:
            print(f"⚠️ Preparando {nombre}: {e!r}")


async def _arranque_en_segundo_plano():
    for nombre, tarea in [("bloqueo nocturno", bienestar_service.aplicar_noche),
                          ("modos y filtro", modes_service.restaurar_al_iniciar)]:
        try:
            await asyncio.wait_for(tarea(), 60)
        except Exception as e:
            print(f"⚠️ Arranque de {nombre}: {e!r}")
    asyncio.create_task(_preparar_extras())     # no retrasa a Telegram
    for intento in range(1, 6):
        try:
            await asyncio.wait_for(telegram_bot.start_bot(), 45)
            return
        except Exception as e:
            print(f"⚠️ Telegram no conectó (intento {intento}/5): {e!r}. Reintento en {30 * intento} s")
            try:
                await telegram_bot.stop_bot()
            except Exception:
                pass
            await asyncio.sleep(30 * intento)


async def iniciar_agente(notificar, enviar_texto, enviar_documento):
    """Arranque del agente del PC: solo lo del computador. Los avisos salen por el servidor."""
    from .services import (actas_service, cuentas_cobro, proyectos, reunion_service, scheduler,
                           blocker)
    init_db()
    productividad_db.init()
    cuentas_cobro.init()
    telegram_bot.send_to_owner = enviar_texto            # nunca habla directo con Telegram
    telegram_bot.send_document_to_owner = enviar_documento
    set_notify_callback(notificar)
    for servicio in (proyectos, actas_service, reunion_service):
        servicio.set_notify(notificar)
    asyncio.create_task(proyectos.vigilar_tareas())
    from .services import agente_dev
    agente_dev.set_notify(notificar)
    asyncio.create_task(agente_dev.vigilar())          # agente programador (Claude Code)
    scheduler.init_scheduler()                           # solo los trabajos del PC (GBA)
    try:
        await blocker.aplicar_filtro_adulto()           # el filtro protege aunque no haya servidor
    except Exception as e:
        print(f"⚠️ Filtro al iniciar: {e!r}")
    asyncio.create_task(_vigilar_filtro())
    asyncio.create_task(_ponerse_al_dia_gba())
    print("✅ Agente del PC listo")


async def _ponerse_al_dia_gba():
    """Si el PC estuvo apagado el día 25 (o el último día del contrato), genera lo pendiente."""
    await asyncio.sleep(60)
    try:
        from .services import cuentas_cobro
        await cuentas_cobro.tarea_diaria(solo_pendientes=True)
    except Exception as e:
        print(f"⚠️ GBA al iniciar: {e!r}")


@app.on_event("shutdown")
async def shutdown():
    if ROL == "agente":
        return
    stop_scheduler()
    await modes_service.detener_al_apagar()
    await bienestar_service.detener()
    await telegram_bot.stop_bot()


# Routers
app.include_router(ws_router)         # WebSocket en /ws
app.include_router(chat.router)
app.include_router(tasks.router)
app.include_router(calendar.router)
app.include_router(notes.router)
app.include_router(habits.router)
app.include_router(reminders.router)
app.include_router(music.router)
app.include_router(modes.router)
app.include_router(productividad.router)
app.include_router(crecimiento.router)
app.include_router(metricas_router.router)
app.include_router(voz.router)
app.include_router(plan.router)
from .routers import estudio as estudio_router
app.include_router(estudio_router.router)
app.include_router(seguridad.router)   # /auth/login
app.include_router(pc_puente.router)   # /agente (WebSocket del PC)
if ROL == "servidor":
    from fastapi import Response
    import json as _json

    @app.api_route("/reunion/{resto:path}", methods=["GET", "POST"])
    async def reunion_en_pc(resto: str, request: Request):
        """La grabación de reuniones vive en el PC: se reenvía al agente."""
        status, cuerpo = await pc_puente.http(request.method, f"/reunion/{resto}", request.url.query,
                                              await request.body(), request.headers.get("x-jarvis-prueba") == "1")
        return Response(_json.dumps(cuerpo, ensure_ascii=False), status_code=status, media_type="application/json")
else:
    app.include_router(reunion.router)


@app.get("/salud")
def salud():
    return {"ok": True, "rol": ROL, "pc": pc_puente.en_linea() if ROL == "servidor" else None,
            "pc_desde": pc_puente.estado.get("conectado_desde")}


@app.get("/")
def root():
    return {"status": "Jarvis online", "version": "2.0"}


# Prueba manual: http://localhost:8000/telegram/test
@app.get("/telegram/test")
async def telegram_test():
    if not telegram_bot.is_configured():
        return {"ok": False, "detalle": "Falta TELEGRAM_TOKEN en .env"}
    await telegram_bot.send_to_owner("👋 Hola Erick, la conexión con Telegram funciona.")
    return {"ok": True}
