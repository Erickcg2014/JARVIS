"""
backend/services/scheduler.py — versión con WebSocket broadcast
"""
import asyncio
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

scheduler = AsyncIOScheduler(timezone="America/Bogota")

# Callback para enviar al WebSocket (se inyecta desde main.py)
_notify_callback = None


def set_notify_callback(fn):
    global _notify_callback
    _notify_callback = fn


async def _notify(tipo: str, mensaje: str):
    if _notify_callback:
        await _notify_callback({"tipo": tipo, "mensaje": mensaje})


# ─── Jobs ────────────────────────────────────────────────────────────────────

async def buenos_dias():
    await _notify("notificacion", "☀️ Buenos días. Tu día comienza ahora — ¿cómo estás hoy?")


async def recordatorio_tarde():
    await _notify("notificacion", "🌤 Buenas tardes. ¿Cómo va tu día? Recuerda revisar tus tareas pendientes.")


async def recordatorio_noche():
    await _notify("notificacion", "🌙 Buenas noches. Es hora de revisar lo que lograste hoy y prepararte para mañana.")


async def recordatorio_habitos():
    await _notify("habito", "⚡ Recuerda registrar tus hábitos del día antes de que termine.")


# ─── API pública ──────────────────────────────────────────────────────────────

def init_scheduler():
    scheduler.add_job(buenos_dias, CronTrigger(hour=8, minute=0), id="buenos_dias", replace_existing=True)
    scheduler.add_job(recordatorio_tarde, CronTrigger(hour=14, minute=0), id="recordatorio_tarde", replace_existing=True)
    scheduler.add_job(recordatorio_noche, CronTrigger(hour=21, minute=0), id="recordatorio_noche", replace_existing=True)
    scheduler.add_job(recordatorio_habitos, CronTrigger(hour=20, minute=30), id="recordatorio_habitos", replace_existing=True)
    scheduler.start()
    print("⏰ Scheduler iniciado (8:00 / 14:00 / 20:30 / 21:00 COT)")


def stop_scheduler():
    if scheduler.running:
        scheduler.shutdown()


def add_custom_reminder(hora: str, mensaje: str, dias: list[str] | None = None):
    """
    Agrega un recordatorio personalizado.
    hora: "HH:MM"
    dias: ["mon","tue","wed","thu","fri","sat","sun"] o None (todos)
    """
    h, m = hora.split(":")
    day_of_week = ",".join(dias) if dias else "*"
    job_id = f"custom_{hora.replace(':','')}"

    async def _job():
        await _notify("recordatorio", f"⏰ {mensaje}")

    scheduler.add_job(
        _job,
        CronTrigger(hour=int(h), minute=int(m), day_of_week=day_of_week),
        id=job_id,
        replace_existing=True,
    )