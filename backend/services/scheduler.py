"""
backend/services/scheduler.py — Avisos programados de Jarvis (Fase 6.5)

  cada minuto  revisa el horario: aviso al inicio de cada bloque y plan B a los 10 min
  07:00        hitos del contador de días limpio (privado, solo Telegram)
  07:30        lectura bíblica del día + Evangelio del día
  08:00        buenos días: frase, agenda, tareas, objetivos, horario y noticias de tecnología
  14:00/19:30  check-ins proactivos (solo si hay algo pendiente y no estás en un modo)
  20:30        recordatorio de hábitos
  21:00        cierre del día: lo que lograste hoy
  22:00/05:00  inicia/termina las horas de riesgo (bloqueo nocturno)
  22:30        check-in para ir a dormir
  dom 19:00    revisión semanal con estrategias
"""
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

scheduler = AsyncIOScheduler(timezone="America/Bogota")

_notify_callback = None


def set_notify_callback(fn):
    global _notify_callback
    _notify_callback = fn


async def _notify(tipo: str, mensaje: str, botones: list | None = None):
    import re as _re
    mensaje = _re.sub(r"(\bm)\.\.", r"\1.", mensaje or "")
    # No molestar: durante un modo de enfoque los avisos no urgentes se guardan
    from . import modes_service
    if modes_service.silenciar(tipo, mensaje):
        return
    if _notify_callback:
        try:
            await _notify_callback({"tipo": tipo, "mensaje": mensaje, "botones": botones or []})
        except Exception as e:
            print(f"⚠️ Error enviando aviso: {e}")


async def notify_dict(data: dict):
    """Adaptador para los servicios que envían {"tipo", "mensaje", "botones"}."""
    await _notify(data.get("tipo", "notificacion"), data["mensaje"], data.get("botones"))


# ─── Jobs ────────────────────────────────────────────────────────────────────

async def _seguro(coro, nombre: str):
    try:
        await coro
    except Exception as e:
        print(f"❌ Tarea programada «{nombre}» falló: {e}")


async def buenos_dias():
    try:
        from .telegram_bot import resumen_del_dia
        mensaje = await resumen_del_dia()
    except Exception as e:
        print(f"⚠️ No pude armar el resumen del día: {e}")
        mensaje = "☀️ Buenos días, señor."
    try:
        from .crecimiento_service import bloque_buenos_dias
        extra = await bloque_buenos_dias()
        if extra:
            mensaje += "\n\n" + extra
    except Exception as e:
        print(f"⚠️ Frase/noticias: {e}")
    try:
        from .horario_service import plan_del_dia_texto
        plan = plan_del_dia_texto()
        if plan:
            mensaje += "\n\n" + plan
    except Exception as e:
        print(f"⚠️ Plan del día: {e}")
    try:
        from .planificador import estado_calendario
        from . import productividad_db as _pdb
        est = estado_calendario()
        if _pdb.ajuste("gcal_error") or " 0 de " in est.splitlines()[0]:
            mensaje += "\n\n" + est                # solo si algo no cuadra
    except Exception as e:
        print(f"⚠️ Estado del calendario: {e}")
    try:
        from .finanzas_service import linea_manana
        fin = await linea_manana()
        if fin:
            mensaje += "\n\n" + fin
    except Exception as e:
        print(f"⚠️ Finanzas en el plan del día: {e}")
    await _notify("notificacion", mensaje)


async def lectura_diaria():
    async def _hacer():
        from . import crecimiento_service as crec
        d = await crec.hoy()
        await _notify("lectura", crec.mensaje(d), crec.botones(d))
    await _seguro(_hacer(), "lectura del día")


async def revisar_horario():
    from .horario_service import revisar
    await _seguro(revisar(), "horario")


async def checkin():
    from .horario_service import checkin as hacer_checkin
    await _seguro(hacer_checkin(), "check-in")


async def checkin_reporte():
    from .horario_service import checkin_reporte as hacer
    await _seguro(hacer(), "check-in de reporte")


async def recall_estudio():
    """7:45 a. m. (lun–vie): recall opcional de ayer + «Para hoy tiene…» (Fase ESTUDIO). Solo días laborales."""
    async def _hacer():
        from . import estudio_franjas
        m = estudio_franjas.mensaje_manana()
        if m:
            from .horario_service import _avisar
            await _avisar(m["texto"], m["botones"], tipo="notificacion")
    await _seguro(_hacer(), "recall de estudio")


async def cierre_estudio():
    """Viernes 1:50 p. m.: resumen de la semana de estudio antes del cierre de las 2:00 p. m."""
    from .estudio_cierre import enviar_cierre
    await _seguro(enviar_cierre(), "cierre de estudio")


async def notas_de_voz():
    """Cada 15 min: si el PC está en línea, transcribe las notas de voz que quedaron en cola."""
    from .notas_voz import procesar_cola, pendientes
    if pendientes():
        await _seguro(procesar_cola(), "notas de voz")


def _agenda(momento: str):
    """8:01 a. m. y 2:01 p. m.: recordatorios y tareas del día · 9:02 p. m.: ¿hizo las tareas y actividades?"""
    async def job():
        async def _hacer():
            from . import agenda
            from .horario_service import _avisar
            r = agenda.mensaje_noche() if momento == "noche" else agenda.lista_texto(momento)
            if r and r.get("texto"):
                await _avisar(r["texto"], r.get("botones") or [], tipo="recordatorio")
        await _seguro(_hacer(), f"agenda ({momento})")
    job.__name__ = f"agenda_{momento}"
    return job


async def recordatorio_habitos():
    await _notify("habito", "⚡ Recuerda registrar tus hábitos del día antes de que termine.")


async def cierre_del_dia():
    from . import productividad_db as pdb
    from . import objetivos_service as obj
    hoy = pdb.hoy().isoformat()
    regs = pdb.filas("SELECT o.nombre, o.tipo, SUM(r.cantidad) AS total FROM registros r "
                     "JOIN objetivos o ON o.id = r.objetivo_id WHERE r.fecha = ? GROUP BY o.id", (hoy,))
    if regs:
        def fmt(r):
            if r["tipo"] == "veces":
                return r["nombre"]
            if r["tipo"] == "horas":
                return f"{r['nombre']} ({obj._fmt_horas(r['total'])})"
            return f"{r['nombre']} ({int(r['total'])} min)"
        logros = "\n".join(f"  ✓ {fmt(r)}" for r in regs)
        mensaje = f"🌙 Cierre del día. Hoy avanzaste en:\n{logros}\n\nBien hecho. Mañana seguimos 💪"
    else:
        mensaje = ("🌙 Cierre del día. Hoy no registré avances en tus objetivos. Si hiciste algo, cuéntamelo "
                   "(«fui al gym», «estudié inglés 1 h»). Si no, no pasa nada: mañana es otra oportunidad.")
    await _notify("notificacion", mensaje)


async def horas_riesgo():
    from .bienestar_service import aplicar_noche
    await _seguro(aplicar_noche(), "horas de riesgo")


async def checkin_noche():
    from .bienestar_service import checkin_noche as chk
    await _seguro(chk(), "check-in noche")


async def hitos():
    from .bienestar_service import revisar_hitos
    await _seguro(revisar_hitos(), "hitos")


async def revision_semanal():
    from .horario_service import revision_semanal as rev
    await _seguro(rev(), "revisión semanal")


async def vigilar_calendario():
    from .planificador import vigilar_calendario as vig
    await _seguro(vig(lambda m, b=None: _notify("bloque", m, b)), "calendario")


async def horario_de_manana():
    """8 p. m.: horario de mañana para revisarlo (botones: está bien / cambiar / programar objetivos)."""
    from .planificador import revision_nocturna

    async def _hacer():
        r = await revision_nocturna()
        await _notify("notificacion", r["texto"], r["botones"])
    await _seguro(_hacer(), "horario de mañana")


async def guardar_calendario():
    """10 p. m.: guarda en Google Calendar el horario de mañana."""
    from .planificador import guardar_calendario_manana

    async def _hacer():
        aviso = await guardar_calendario_manana()
        if aviso:                                  # falló: el señor se entera (antes se perdía en el log)
            await _notify("notificacion", aviso)
    await _seguro(_hacer(), "guardar calendario")


async def cierre_semanal():
    from .planificador import cierre_semanal as cs
    await _seguro(cs(lambda m, b=None: _notify("notificacion", m, b)), "cierre semanal")


async def pendientes_de_ayer():
    """Si ayer quedó la verificación a medias, se pregunta en la mañana."""
    from datetime import timedelta
    from . import planificador as plan, productividad_db as pdb
    ayer = pdb.hoy() - timedelta(days=1)
    c = plan.checklist(ayer)
    pend = [i for i in c["items"] if not i["verificado"] and i["titulo"] != "Libro anoche"]
    if pend:
        await _notify("verificacion", f"☀️ Señor, de ayer quedaron {len(pend)} sin verificar. Un minuto y quedamos "
                                      "al día:\n" + c["texto"].split("\n", 1)[1], c["botones"])


async def pagos_al_calendario():
    from .finanzas_service import sincronizar_calendario_pagos
    await _seguro(sincronizar_calendario_pagos(), "pagos al calendario")


async def resumen_no_visto():
    from . import planificador as plan, productividad_db as pdb
    from datetime import timedelta
    lunes = plan.lunes_de(pdb.hoy()) - timedelta(days=7)
    if not pdb.ajuste(f"resumen_visto:{lunes.isoformat()}"):
        await _notify("notificacion", "📊 Señor, aún no ha revisado el resumen de la semana pasada. Son 2 minutos "
                                      "en Jarvis → Semana (o /semana en Telegram) y le ayudan a no repetir lo que falló.")


def _gba(modulo: str, funcion: str):
    """Envoltura con nombre propio para los trabajos de GBA (importa al ejecutarse)."""
    async def _job():
        import importlib
        try:
            await getattr(importlib.import_module(f".{modulo}", __package__), funcion)()
        except Exception as e:
            print(f"⚠️ GBA {funcion}: {e}")
    _job.__name__ = f"gba_{funcion}"
    return _job


async def revisar_errores(forzar: bool = False) -> str | None:
    """De noche: si hubo errores nuevos, se los entrega al agente programador (Claude Code en el PC)."""
    from . import errores, productividad_db as _pdb
    from .seguridad import ROL
    hoy = _pdb.hoy().isoformat()
    if not forzar and _pdb.ajuste("errores_revisados") == hoy:
        return None                                   # ya se entregaron hoy
    lista = errores.pendientes()
    if not lista:
        return None
    args = {"op": "errores", "errores": lista}
    try:
        if ROL == "servidor":
            from . import pc_puente
            r = await pc_puente.herramienta("agente_programador", args, {"origen": "telegram"}, False)
        else:
            from .herramientas import ejecutar
            r = await ejecutar("agente_programador", args, {"origen": "telegram"})
    except Exception as e:
        print(f"⚠️ Revisión de errores: {e!r}")
        return None
    if r.get("error"):
        return "🖥️ Su PC está apagado: el agente programador revisará los errores cuando lo encienda." if forzar else None
    errores.marcar_enviados([e["firma"] for e in lista])
    _pdb.guardar_ajuste("errores_revisados", hoy)
    texto = r.get("resultado") if isinstance(r.get("resultado"), str) else str(r.get("resultado") or "")
    if not forzar and texto:
        await _notify("agente", texto)
    return texto


# ─── API pública ──────────────────────────────────────────────────────────────

def init_scheduler():
    jobs = [
        (revisar_horario,      IntervalTrigger(minutes=1)),
        (vigilar_calendario,   IntervalTrigger(minutes=5)),
        (hitos,                CronTrigger(hour=7, minute=0)),
        (lectura_diaria,       CronTrigger(hour=7, minute=30)),
        (buenos_dias,          CronTrigger(hour=8, minute=0)),
        (pendientes_de_ayer,   CronTrigger(hour=9, minute=0)),
        (pagos_al_calendario,  CronTrigger(hour=7, minute=5)),
        (checkin,              CronTrigger(hour=14, minute=0)),
        (recall_estudio,       CronTrigger(day_of_week="mon-fri", hour=7, minute=45)),
        (cierre_estudio,       CronTrigger(day_of_week="fri", hour=13, minute=50)),
        (notas_de_voz,         CronTrigger(minute="*/15")),
        (_agenda("manana"),    CronTrigger(hour=8, minute=1)),
        (_agenda("tarde"),     CronTrigger(hour=14, minute=1)),
        (_agenda("noche"),     CronTrigger(hour=21, minute=2)),
        (checkin_reporte,      CronTrigger(hour=12, minute=30)),     # «¿cómo va el día?» si no ha escrito en ~3 h
        (checkin_reporte,      CronTrigger(hour=17, minute=30)),
        (resumen_no_visto,     CronTrigger(day_of_week="mon", hour=12, minute=0)),
        (horas_riesgo,         CronTrigger(hour=22, minute=0)),
        (horas_riesgo,         CronTrigger(hour=5, minute=0)),
        (cierre_semanal,       CronTrigger(day_of_week="sun", hour=20, minute=30)),
        (horario_de_manana,    CronTrigger(hour=20, minute=0)),
        (guardar_calendario,   CronTrigger(hour=22, minute=0)),
        # Agente programador: solo si hubo errores nuevos (si el PC está apagado, reintenta 1 h después)
        (revisar_errores,      CronTrigger(hour="20-22", minute=40)),
        # GBA: cuentas de cobro, registro de actividades y correo de los miércoles
        (_gba("cuentas_cobro", "preguntar_novedades"), CronTrigger(day=24, hour=10, minute=0)),
        (_gba("cuentas_cobro", "tarea_diaria"),        CronTrigger(hour=8, minute=10)),
        (_gba("actividades_gba", "preguntar_jornada"), CronTrigger(day_of_week="mon-thu", hour=16, minute=0)),
        (_gba("actividades_gba", "preguntar_jornada"), CronTrigger(day_of_week="fri", hour=14, minute=0)),
        (_gba("actividades_gba", "resumen_viernes"),   CronTrigger(day_of_week="fri", hour=14, minute=5)),
        (_gba("actividades_gba", "correo_miercoles"),  CronTrigger(day_of_week="wed", hour=7, minute=30)),
        # La verificación (21:00), la cama (21:30) y el despertar los avisa el horario (revisar_horario)
    ]
    # Servidor: todo menos GBA (los documentos viven en el PC). Agente del PC: solo GBA.
    from .seguridad import ROL
    if ROL == "servidor":
        jobs = [j for j in jobs if not j[0].__name__.startswith("gba_")]
    elif ROL == "agente":
        jobs = [j for j in jobs if j[0].__name__.startswith("gba_")]
    for i, (fn, trigger) in enumerate(jobs):
        scheduler.add_job(fn, trigger, id=f"{fn.__name__}_{i}", replace_existing=True,
                          misfire_grace_time=120, coalesce=True)
    scheduler.start()
    print("⏰ Scheduler iniciado: horario cada minuto · calendario cada 5 min · 7:30 a. m. lectura · "
          "8:00 p. m. horario de mañana · 9:00 p. m. cumplimiento · 9:30 p. m. cama · 10:00 p. m. calendario")


def stop_scheduler():
    if scheduler.running:
        scheduler.shutdown()


def add_custom_reminder(hora: str, mensaje: str, dias: list[str] | None = None):
    """Recordatorio personalizado. hora "HH:MM"; dias ["mon",…] o None (todos)."""
    h, m = hora.split(":")
    day_of_week = ",".join(dias) if dias else "*"

    async def _job():
        await _notify("recordatorio", f"⏰ {mensaje}")

    scheduler.add_job(_job, CronTrigger(hour=int(h), minute=int(m), day_of_week=day_of_week),
                      id=f"custom_{hora.replace(':', '')}", replace_existing=True)
