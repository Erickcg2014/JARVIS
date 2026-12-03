"""
backend/services/telegram_bot.py — Jarvis en Telegram (Fases 4-8)

Corre dentro del backend con *polling*: no necesita IP pública ni webhook.
Usa los mismos endpoints REST que la app Angular, así la lógica vive en un solo lugar.

Variables en .env (raíz del proyecto):
    TELEGRAM_TOKEN=123456:ABC...      ← lo da @BotFather
    TELEGRAM_CHAT_ID=123456789        ← tu chat (el bot te lo dice con /start)
"""
import asyncio
import os
import re
import logging
from pathlib import Path
from datetime import datetime

import httpx
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    Application, ApplicationBuilder, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters,
)

# .env en la raíz del proyecto (un nivel arriba de backend/)
load_dotenv(Path(__file__).resolve().parents[2] / ".env")

TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
OWNER_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
API = os.getenv("JARVIS_API_URL", "http://127.0.0.1:8000")

TG_LIMIT = 4000           # Telegram corta en 4096 caracteres

log = logging.getLogger("jarvis.telegram")
logging.getLogger("httpx").setLevel(logging.WARNING)

_app: Application | None = None
_ultima_musica: dict[int, str] = {}     # chat_id → última URL de música (para "Reproducir en el PC")


# ════════════════════════════════════════════════════════════
#  Utilidades
# ════════════════════════════════════════════════════════════

def is_configured() -> bool:
    return bool(TOKEN)


def _is_owner(update: Update) -> bool:
    """Si no hay TELEGRAM_CHAT_ID todavía, solo se permite /start para descubrirlo."""
    if not OWNER_CHAT_ID:
        return False
    return str(update.effective_chat.id) == OWNER_CHAT_ID


async def _guard(update: Update) -> bool:
    if _is_owner(update):
        return True
    if not OWNER_CHAT_ID:
        await update.effective_message.reply_text(
            "⚙️ Aún no estoy vinculado a nadie.\n"
            f"Tu chat id es: {update.effective_chat.id}\n"
            "Ponlo en TELEGRAM_CHAT_ID del archivo .env y reinicia el backend."
        )
    else:
        await update.effective_message.reply_text("⛔ Este asistente es privado.")
    return False


def _chunks(text: str, size: int = TG_LIMIT):
    for i in range(0, len(text), size):
        yield text[i:i + size]


async def _reply(update: Update, text: str):
    for part in _chunks(text or "…"):
        await update.effective_message.reply_text(part)


async def _api(method: str, path: str, **kwargs):
    from .seguridad import crear_token
    cabeceras = {"Authorization": f"Bearer {crear_token()[0]}"}   # llamada interna con login
    async with httpx.AsyncClient(base_url=API, timeout=120, headers=cabeceras) as client:
        r = await client.request(method, path, **kwargs)
        r.raise_for_status()
        return r.json() if r.content else None


async def _chat_full(chat_id: int, mensaje: str, remember: bool = True) -> dict:
    """La memoria vive en el servidor y es la misma que usa la app."""
    data = await _api("POST", "/chat/", json={
        "mensaje": mensaje, "origen": "telegram", "usar_memoria": remember,
    }) or {}
    respuesta = (data.get("respuesta") or "").strip() or "No obtuve respuesta 🤔"
    return {"respuesta": respuesta, "accion": data.get("accion")}


async def _ask_jarvis(chat_id: int, mensaje: str, remember: bool = True) -> str:
    return (await _chat_full(chat_id, mensaje, remember))["respuesta"]


# ════════════════════════════════════════════════════════════
#  Resumen del día (lo usa /hoy y el aviso de las 8am)
# ════════════════════════════════════════════════════════════

PRIORIDAD_ICON = {"alta": "🔴", "media": "🟡", "baja": "🟢"}


async def agenda_texto(cuando: str = "today") -> str:
    try:
        data = await _api("GET", f"/calendar/{cuando}")
    except Exception as e:
        log.warning("Calendario no disponible: %s", e)
        return "📅 No pude consultar tu calendario."
    eventos = data.get("eventos") or []
    titulo = "Hoy" if cuando == "today" else "Mañana"
    if not eventos:
        return f"📅 {titulo}: sin eventos en tu agenda."
    lineas = [f"📅 {titulo} tienes {len(eventos)} evento(s):"]
    for ev in eventos:
        hora = "Todo el día" if ev.get("todo_el_dia") else ev.get("hora", "")
        lineas.append(f"  • {hora} — {ev.get('titulo', '(sin título)')}")
    return "\n".join(lineas)


async def tareas_texto(limite: int = 10) -> str:
    try:
        tareas = await _api("GET", "/tasks/") or []
    except Exception:
        return "✓ No pude consultar tus tareas."
    pendientes = [t for t in tareas if t.get("estado") != "hecho"]
    if not pendientes:
        return "✓ No tienes tareas pendientes. ¡Bien hecho!"
    orden = {"alta": 0, "media": 1, "baja": 2}
    pendientes.sort(key=lambda t: orden.get(t.get("prioridad"), 3))
    lineas = [f"✓ Tareas pendientes ({len(pendientes)}):"]
    for t in pendientes[:limite]:
        icon = PRIORIDAD_ICON.get(t.get("prioridad"), "⚪")
        prog = " ⏳" if t.get("estado") == "en_progreso" else ""
        lineas.append(f"  {icon} {t.get('titulo')}{prog}")
    if len(pendientes) > limite:
        lineas.append(f"  … y {len(pendientes) - limite} más")
    return "\n".join(lineas)


async def resumen_del_dia() -> str:
    hoy = datetime.now()
    dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
             "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
    fecha = f"{dias[hoy.weekday()]} {hoy.day} de {meses[hoy.month - 1]}"
    from . import productividad_db as pdb
    from .planificador import h12
    reus = pdb.filas("SELECT hora, duracion, titulo FROM bloques_dia WHERE fecha = ? AND tipo = 'reunion' "
                     "AND estado NOT IN ('omitido') ORDER BY hora", (hoy.date().isoformat(),))
    if reus:
        def _fin(r):
            h, m = map(int, r["hora"].split(":"))
            t = h * 60 + m + r["duracion"]
            return f"{t // 60:02d}:{t % 60:02d}"
        agenda = "📞 Reuniones de hoy:\n" + "\n".join(f"  • {h12(r['hora'])}–{h12(_fin(r))} {r['titulo']}" for r in reus)
    else:
        agenda = "📞 Hoy no tiene reuniones."
    tareas = (await tareas_texto(5)).replace("No tienes tareas pendientes", "No tiene tareas pendientes")
    return f"☀️ Buenos días, señor. Hoy es {fecha}.\n\n{agenda}\n\n{tareas}"


# ════════════════════════════════════════════════════════════
#  Comandos
# ════════════════════════════════════════════════════════════

AYUDA = (
    "🤖 <b>Jarvis</b> — tu asistente personal\n\n"
    "Escríbeme cualquier cosa y te respondo.\n\n"
    "/plan — qué avanzar hoy · /objetivos — progreso de la semana\n"
    "/horario — tu horario de hoy\n"
    "/sos — ayuda inmediata ante una tentación · /limpio — días limpio\n"
    "/hoy — agenda y tareas de hoy\n"
    "/manana — agenda de mañana\n"
    "/tareas — tareas pendientes\n"
    "/tarea <code>texto</code> — crear una tarea (opcional: !alta / !baja al final)\n"
    "/notas — últimas notas\n"
    "/nota <code>texto</code> — guardar una nota (usa #etiquetas)\n"
    "/habitos — marcar hábitos de hoy\n"
    "/lectura — lectura bíblica del día · /lectura ira — una lectura para un momento\n"
    "/evangelio — Evangelio del día\n"
    "/motivacion — un mensaje de ánimo\n"
    "/modo — iniciar un modo (estudio, trabajo, ejercicio, descanso)\n"
    "/terminar — terminar el modo activo · /estado — cuánto falta\n"
    "/filtro — estado del filtro de contenido\n"
    "/musica — elegir música (o escribe: <i>actívame</i>, <i>pon salsa</i>, <i>pausa</i>)\n"
    "/nuevaplaylist <code>Nombre URL</code> — agregar una playlist tuya\n"
    "/olvidar — borrar la memoria de la conversación"
)


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not _is_owner(update):
        await _guard(update)
        return
    await update.message.reply_text(AYUDA, parse_mode=ParseMode.HTML)


async def cmd_hoy(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    await update.effective_chat.send_action(ChatAction.TYPING)
    await _reply(update, f"{await agenda_texto('today')}\n\n{await tareas_texto()}")


async def cmd_manana(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    await _reply(update, await agenda_texto("tomorrow"))


async def cmd_tareas(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    await _reply(update, await tareas_texto(20))


async def cmd_tarea(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    texto = " ".join(ctx.args).strip()
    if not texto:
        await _reply(update, "Uso: /tarea Comprar café\nPrioridad opcional al final: !alta o !baja")
        return
    prioridad = "media"
    m = re.search(r"\s!(alta|media|baja)$", texto, re.I)
    if m:
        prioridad = m.group(1).lower()
        texto = texto[:m.start()].strip()
    try:
        await _api("POST", "/tasks/", json={
            "titulo": texto, "descripcion": "", "prioridad": prioridad, "fecha_limite": "",
        })
        await _reply(update, f"✅ Tarea creada: {texto} {PRIORIDAD_ICON[prioridad]}")
    except Exception as e:
        await _reply(update, f"❌ No pude crear la tarea ({e})")


async def cmd_notas(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    try:
        notas = await _api("GET", "/notes/") or []
    except Exception:
        await _reply(update, "No pude consultar tus notas."); return
    if not notas:
        await _reply(update, "◈ No tienes notas guardadas."); return
    notas = sorted(notas, key=lambda n: n.get("creado_en") or "", reverse=True)[:5]
    lineas = ["◈ Tus últimas notas:"]
    for n in notas:
        tags = f"  [{n['etiquetas']}]" if n.get("etiquetas") else ""
        lineas.append(f"\n• {n.get('contenido')}{tags}")
    await _reply(update, "\n".join(lineas))


async def cmd_nota(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    texto = " ".join(ctx.args).strip()
    if not texto:
        await _reply(update, "Uso: /nota Idea para el proyecto #trabajo"); return
    etiquetas = ",".join(re.findall(r"#(\w+)", texto))
    contenido = re.sub(r"\s*#\w+", "", texto).strip() or texto
    try:
        await _api("POST", "/notes/", json={"contenido": contenido, "etiquetas": etiquetas})
        await _reply(update, "📝 Nota guardada.")
    except Exception as e:
        await _reply(update, f"❌ No pude guardar la nota ({e})")


def _teclado_habitos(habitos: list[dict]) -> InlineKeyboardMarkup:
    hoy = datetime.now().date().isoformat()
    filas = []
    for h in habitos:
        hecho = (h.get("ultimo_registro") or "")[:10] == hoy
        racha = h.get("racha", 0)
        etiqueta = f"{'✅' if hecho else '⬜'} {h['nombre']}  🔥{racha}"
        filas.append([InlineKeyboardButton(etiqueta, callback_data=f"habit:{h['id']}" if not hecho else "noop")])
    return InlineKeyboardMarkup(filas)


async def cmd_habitos(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    try:
        habitos = await _api("GET", "/habits/") or []
    except Exception:
        await _reply(update, "No pude consultar tus hábitos."); return
    if not habitos:
        await _reply(update, "↺ Aún no tienes hábitos. Créalos desde la app."); return
    await update.message.reply_text("↺ Toca un hábito para marcarlo como hecho hoy:",
                                    reply_markup=_teclado_habitos(habitos))


async def on_habit_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not _is_owner(update):
        await q.answer("⛔ Privado"); return
    if q.data == "noop":
        await q.answer("Ya lo marcaste hoy 💪"); return
    habit_id = q.data.split(":")[1]
    try:
        await _api("POST", f"/habits/{habit_id}/check")
        habitos = await _api("GET", "/habits/") or []
        await q.answer("¡Registrado! 🔥")
        await q.edit_message_reply_markup(reply_markup=_teclado_habitos(habitos))
    except Exception:
        await q.answer("No pude registrarlo", show_alert=True)


async def cmd_lectura(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    await update.effective_chat.send_action(ChatAction.TYPING)
    tema = " ".join(ctx.args).strip()
    if tema:
        l = await _api("GET", "/crecimiento/sugerir", params={"situacion": tema})
        await update.message.reply_text(
            f"{l['tema_icono']} {l['titulo']}\n{l['referencia_larga']}\n\n{l['idea']}\n\n"
            f"Versículos clave: {', '.join(l['clave'])}",
            reply_markup=_teclado([[{"texto": "📖 Leer el pasaje", "url": l["url"]}]]))
        return
    d = await _api("GET", "/crecimiento/hoy")
    from .crecimiento_service import botones
    await update.message.reply_text(d["mensaje"], reply_markup=_teclado(botones(d)))


async def cmd_evangelio(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    d = await _api("GET", "/crecimiento/hoy")
    ev = d.get("evangelio")
    if not ev:
        await _reply(update, "No pude consultar el Evangelio de hoy. Intenta más tarde."); return
    await update.message.reply_text(f"✝️ Evangelio del día: {ev['texto']}",
                                    reply_markup=_teclado([[{"texto": "✝️ Leer el Evangelio", "url": ev["url"]}]]))


async def on_lectura_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not _is_owner(update):
        await q.answer("⛔ Privado"); return
    accion = q.data.split(":", 1)[1]
    if accion == "leida":
        r = await _api("POST", "/crecimiento/hoy/leida")
        await q.answer("🙏")
        await _reply(update, r["respuesta"])
    elif accion == "fav":
        r = await _api("POST", "/crecimiento/favorita")
        await q.answer(r["respuesta"])
    elif accion == "otra":
        await q.answer("Buscando otra…")
        d = await _api("POST", "/crecimiento/hoy/otra")
        from .crecimiento_service import botones
        await update.effective_message.reply_text(d["mensaje"], reply_markup=_teclado(botones(d)))


async def cmd_motivacion(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    await update.effective_chat.send_action(ChatAction.TYPING)
    prompt = ("Necesito un mensaje corto de motivación, cercano y sincero, para seguir adelante hoy. "
              "Máximo 4 oraciones.")
    await _reply(update, "⚡ " + await _ask_jarvis(update.effective_chat.id, prompt, remember=False))


async def cmd_olvidar(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    await _api("DELETE", "/memoria/conversacion")
    await _reply(update, "🧹 Listo, empezamos una conversación nueva.")


# ── Música ──────────────────────────────────────────────────

def _cb(data: str) -> str:
    """Telegram acepta máximo 64 bytes por botón: lo largo («chat:programar … a las 11:30») se guarda aparte."""
    if len(data.encode("utf-8")) <= 64:
        return data
    import hashlib
    from . import productividad_db as _pdb
    clave = hashlib.sha1(data.encode("utf-8")).hexdigest()[:12]
    _pdb.guardar_ajuste(f"boton:{clave}", data)
    return f"chat:#{clave}"


def _teclado_reproduccion(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("▶️ Abrir en el celular", url=url)],
        [InlineKeyboardButton("🖥️ Reproducir en el PC", callback_data="mpc")],
        [InlineKeyboardButton("⏮️", callback_data="mctl:anterior"),
         InlineKeyboardButton("⏯️", callback_data="mctl:pausa"),
         InlineKeyboardButton("⏭️", callback_data="mctl:siguiente")],
    ])


def _teclado_menu(opciones: list[dict]) -> InlineKeyboardMarkup:
    filas, fila = [], []
    for o in opciones:
        fila.append(InlineKeyboardButton(o["nombre"], callback_data=f"mplay:{o['id']}"[:64]))
        if len(fila) == 2:
            filas.append(fila); fila = []
    if fila:
        filas.append(fila)
    return InlineKeyboardMarkup(filas)


def _teclado(botones: list | None) -> InlineKeyboardMarkup | None:
    """[[{"texto", "data"}]] → teclado de Telegram."""
    if not botones:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(b["texto"], url=b["url"]) if b.get("url")
                                  else InlineKeyboardButton(b["texto"], callback_data=_cb(b["data"])) for b in fila]
                                 for fila in botones])


async def _responder_accion(update: Update, respuesta: str, accion: dict | None):
    """Envía la respuesta con los botones que correspondan a la acción."""
    chat_id = update.effective_chat.id
    if accion and accion.get("tipo") == "botones":
        await update.effective_message.reply_text(respuesta, reply_markup=_teclado(accion.get("botones")))
    elif accion and accion.get("tipo") == "confirmar_fin":
        await update.effective_message.reply_text(respuesta, reply_markup=_teclado_confirmar_fin())
    elif accion and accion.get("tipo") == "musica":
        _ultima_musica[chat_id] = accion["url"]
        await update.effective_message.reply_text(
            f"🎵 {respuesta}", reply_markup=_teclado_reproduccion(accion["url"]))
    elif accion and accion.get("tipo") == "menu_musica":
        await update.effective_message.reply_text(
            f"🎵 {respuesta}", reply_markup=_teclado_menu(accion["opciones"]))
    else:
        await _reply(update, respuesta)


async def cmd_musica(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    listas = await _api("GET", "/music/") or []
    await update.message.reply_text(
        "🎵 ¿Qué te pongo?", reply_markup=_teclado_menu([{"id": l["id"], "nombre": l["nombre"]} for l in listas]))


async def cmd_nuevaplaylist(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    url = next((a for a in ctx.args if a.startswith("http")), None)
    nombre = " ".join(a for a in ctx.args if not a.startswith("http")).strip()
    if not url or not nombre:
        await _reply(update, "Uso: /nuevaplaylist Gym https://youtube.com/playlist?list=PL...\n"
                             "Después podrás decir: «pon mi playlist gym en aleatorio».")
        return
    await update.effective_chat.send_action(ChatAction.TYPING)
    try:
        r = await _api("POST", "/music/playlists", json={"nombre": nombre, "url": url})
    except httpx.HTTPStatusError as e:
        detalle = (_detalle(e) or str(e))
        await _reply(update, f"❌ {detalle}"); return
    extra = (f"Leí {r['canciones']} canciones, ya puedes pedirme una en específico."
             if r.get("canciones") else
             "No pude leer sus canciones (¿es privada?). Igual puedo abrirla completa.")
    await _reply(update, f"✅ Playlist «{nombre}» guardada. {extra}")


async def on_music_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not _is_owner(update):
        await q.answer("⛔ Privado"); return
    chat_id = update.effective_chat.id
    data = q.data

    if data.startswith("mplay:"):
        await q.answer("🎵")
        r = await _api("POST", "/music/play", json={"id": data.split(":", 1)[1], "origen": "telegram"})
        await _responder_accion(update, r["respuesta"], r.get("accion"))

    elif data == "mpc":
        url = _ultima_musica.get(chat_id)
        if not url:
            await q.answer("Pídeme la música otra vez", show_alert=True); return
        r = await _api("POST", "/music/abrir", json={"url": url})
        await q.answer("🖥️ Sonando en el PC" if r.get("ok") else "No pude abrirla en el PC", show_alert=not r.get("ok"))

    elif data.startswith("mctl:"):
        r = await _api("POST", f"/music/control/{data.split(':', 1)[1]}")
        await q.answer("✅" if r.get("ok") else "Solo funciona en el PC con Windows")


# ── Modos de trabajo ────────────────────────────────────────

async def cmd_modo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    lista = await _api("GET", "/modes/") or []
    filas = [[InlineKeyboardButton(f"{m['icono']} {m['nombre']}", callback_data=f"modo:{m['id']}")] for m in lista]
    await update.message.reply_text("¿Qué modo activo? (se aplica en el PC)", reply_markup=InlineKeyboardMarkup(filas))


def _teclado_confirmar_fin() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("💪 Sigo", callback_data="mstop:no"),
        InlineKeyboardButton("✅ Sí, terminar", callback_data="mstop:ok"),
    ]])


async def cmd_terminar(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    r = await _api("POST", "/modes/stop", json={"confirmar": False})
    pide = (r.get("modo") or {}).get("esperando_confirmacion")
    await update.message.reply_text(r["respuesta"], reply_markup=_teclado_confirmar_fin() if pide else None)


async def cmd_estado(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    r = await _chat_full(update.effective_chat.id, "¿cuánto falta?", remember=False)
    await _reply(update, r["respuesta"])


async def cmd_filtro(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    r = await _chat_full(update.effective_chat.id, "estado del filtro", remember=False)
    await _reply(update, r["respuesta"])


async def on_mode_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not _is_owner(update):
        await q.answer("⛔ Privado"); return
    if q.data.startswith("modo:"):
        await q.answer("Activando…")
        r = await _api("POST", f"/modes/{q.data.split(':', 1)[1]}/start", json={"origen": "telegram"})
        await _responder_accion(update, r["respuesta"], r.get("accion"))
    elif q.data == "mstop:ok":
        r = await _api("POST", "/modes/stop", json={"confirmar": True})
        await q.answer()
        await q.edit_message_text(r["respuesta"])
    elif q.data == "mstop:no":
        await q.answer("¡Eso es! 💪")
        await q.edit_message_text("Seguimos. Tú puedes 💪")


# ── Objetivos, horario y bienestar ─────────────────────────

async def cmd_objetivos(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    r = await _chat_full(update.effective_chat.id, "¿cómo voy con mis objetivos esta semana? dame el detalle", remember=False)
    await _reply(update, r["respuesta"])


async def cmd_plan(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    data = await _api("GET", "/objetivos/")
    prios = data.get("prioridades_hoy", [])
    if not prios:
        await _reply(update, "🎯 Hoy vas al día con todo. ¡Excelente!"); return
    filas = [[InlineKeyboardButton(f"▶️ {p['sugerencia'][:40]}", callback_data=f"obj:{p['objetivo_id']}:empezar")]
             for p in prios[:3]]
    await update.message.reply_text("🎯 Para no atrasarte, hoy conviene:\n" +
                                    "\n".join(f"• {p['sugerencia']}" for p in prios),
                                    reply_markup=InlineKeyboardMarkup(filas))


async def cmd_horario(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    data = await _api("GET", "/horario/")
    if not data["hoy"]:
        await _reply(update, "🗓️ Hoy no tienes bloques. Pídeme: «agrega DataCamp lunes y miércoles a las 7 pm por 1 hora»")
        return
    iconos = {"pendiente": "⏳", "pospuesto": "⏰", "reprogramado": "🔄", "iniciado": "▶️", "hecho": "✅",
              "parcial": "🟡", "reemplazado": "↔️", "omitido": "✖️"}
    lineas = ["🗓️ Horario de hoy:"] + [f"{iconos.get(b['estado'], '•')} {b['hora']} {b['titulo']} · {b['duracion']} min"
                                       for b in data["hoy"]]
    await _reply(update, "\n".join(lineas))


async def cmd_sos(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    r = await _api("POST", "/bienestar/sos")
    await _reply(update, r["respuesta"])


async def cmd_limpio(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    r = await _api("GET", "/bienestar/limpio")
    await _reply(update, r["texto"])


async def on_productividad_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not _is_owner(update):
        await q.answer("⛔ Privado"); return
    data = q.data
    try:
        if data == "nada":
            await q.answer("👍")
            await q.edit_message_reply_markup(reply_markup=None)
            return
        await q.answer()
        await q.edit_message_reply_markup(reply_markup=None)      # evita doble clic
        if data.startswith("blq:"):
            _, bd_id, accion = data.split(":", 2)
            r = await _api("POST", f"/horario/dia/{bd_id}/accion", json={"accion": accion, "origen": "telegram"})
            await _responder_accion(update, r["respuesta"], r.get("accion"))
        elif data.startswith("obj:"):
            _, oid, accion = data.split(":", 2)
            if accion == "empezar":
                r = await _api("POST", f"/objetivos/{oid}/empezar", params={"origen": "telegram"})
                await _responder_accion(update, r["respuesta"], r.get("accion"))
            elif accion == "deshacer":
                r = await _api("POST", f"/objetivos/{oid}/deshacer")
                await _reply(update, "↩️ Listo, borré ese registro." if r.get("ok", True) else "No había nada que deshacer.")
            else:
                r = await _api("POST", f"/objetivos/{oid}/registrar", json={})
                await _reply(update, f"✅ Registrado: {r['objetivo']} ({r['progreso']['texto']})")
        elif data.startswith("sos:"):
            r = await _api("POST", f"/bienestar/sos/{data.split(':', 1)[1]}")
            await _reply(update, r["respuesta"])
        elif data == "dormir":
            r = await _api("POST", "/bienestar/dormir")
            await _reply(update, r["respuesta"])
    except Exception as e:
        log.exception("Botón de productividad")
        await _reply(update, f"⚠️ No pude completar eso: {e}")


async def cmd_metricas(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    horas = int(ctx.args[0]) if ctx.args and ctx.args[0].isdigit() else 24
    r = await _api("GET", "/metricas/resumen", params={"horas": horas})
    await _reply(update, r["texto"])


def _detalle(e: httpx.HTTPStatusError) -> str:
    """El detalle de un error del backend, aunque no venga en JSON (un 500 trae texto plano)."""
    try:
        return (e.response.json() or {}).get("detail", "") if e.response.content else ""
    except Exception:
        return f"error {e.response.status_code} en el servidor"


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    await update.effective_chat.send_action(ChatAction.TYPING)
    try:
        r = await _chat_full(update.effective_chat.id, update.message.text)
        await _responder_accion(update, r["respuesta"], r["accion"])
    except httpx.ConnectError:
        await _reply(update, "⚠️ No pude conectarme con el backend de Jarvis.")
    except httpx.HTTPStatusError as e:
        await _reply(update, f"⚠️ Tuve un error procesando su mensaje ({_detalle(e)}). Ya quedó registrado; "
                             "inténtelo de nuevo o dígamelo por partes.")
    except Exception as e:
        log.exception("Error en chat")
        await _reply(update, f"⚠️ Ocurrió un error: {e}")


async def on_voice(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Audio con «acta» en el texto → agente de actas. (Telegram solo deja bajar archivos de hasta 20 MB.)"""
    if not await _guard(update): return
    msg = update.effective_message
    archivo = msg.audio or msg.document or msg.voice
    pie = (msg.caption or "").lower()
    if not archivo:
        return
    if "acta" not in pie:                        # nota de voz → cola; se transcribe en el PC (Fase ESTUDIO, etapa 6)
        from . import notas_voz
        f = await archivo.get_file()
        datos = bytes(await f.download_as_bytearray())
        nombre = getattr(archivo, "file_name", None) or "nota.ogg"
        await _reply(update, notas_voz.encolar(datos, nombre, msg.caption or ""))
        asyncio.get_running_loop().create_task(notas_voz.procesar_cola())
        return
    if (archivo.file_size or 0) > 20 * 1024 * 1024:
        await _reply(update, "⚠️ Telegram solo me deja bajar archivos de hasta 20 MB. Póngalo en la carpeta "
                             "Transcripciones/audios del PC y dígame «haz el acta del último audio».")
        return
    from . import actas_service
    destino_dir = Path(actas_service.config()["transcripciones"]) / "audios"
    destino_dir.mkdir(parents=True, exist_ok=True)
    nombre = getattr(archivo, "file_name", None) or f"telegram_{datetime.now():%Y%m%d_%H%M}.ogg"
    destino = destino_dir / nombre
    f = await archivo.get_file()
    await f.download_to_drive(str(destino))
    titulo = re.sub(r"(?i)\bacta\b[:\s-]*", "", msg.caption or "").strip() or None
    await _reply(update, actas_service.iniciar(destino, titulo, origen="telegram"))


async def procesar_texto_de_voz(texto: str) -> bool:
    """Una nota de voz recién transcrita se procesa como si el señor la hubiera escrito."""
    if not (_app and OWNER_CHAT_ID):
        return False
    r = await _chat_full(int(OWNER_CHAT_ID), texto)
    accion = r.get("accion") or {}
    botones = accion.get("botones") if accion.get("tipo") == "botones" else None
    await send_to_owner(f"🎙️ «{texto}»\n\n{r['respuesta']}", botones)
    return True


async def on_voz_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Nota de voz transcrita tarde: 💬 procesar · 📓 bitácora · ❓ concepto · 🗂️ guardar."""
    q = update.callback_query
    if not _is_owner(update):
        await q.answer("⛔ Privado"); return
    await q.answer()
    _, que, nid = q.data.split(":")
    try:
        if que == "msg":
            n = await _api("GET", f"/estudio/voz/{nid}")
            await _api("POST", f"/estudio/voz/{nid}/ok")
            r = await _chat_full(q.message.chat_id, n["texto"])
            await q.message.reply_text(r["respuesta"], reply_markup=_teclado((r.get("accion") or {}).get("botones"))
                                       if (r.get("accion") or {}).get("tipo") == "botones" else None)
        else:
            r = await _api("POST", f"/estudio/voz/{nid}/{que}")
            await q.message.reply_text(r["texto"])
    except httpx.HTTPStatusError as e:
        await q.message.reply_text(f"⚠️ {_detalle(e)}")


async def on_familia_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Tarde en familia: «➕ DataCamp el sábado» (reponer en el día de descanso) · «No, gracias»."""
    q = update.callback_query
    if not _is_owner(update):
        await q.answer("⛔ Privado"); return
    await q.answer()
    if q.data == "fam:no":
        await q.message.reply_text("Perfecto, señor. Descanse y disfrute. 🌿")
        return
    from . import tarde_familia
    await q.message.reply_text(tarde_familia.reponer(int(q.data.split(":")[1])))


async def on_agenda_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Recordatorios, tareas, actividades y eventos (agl/agx/agp/agm/agh/agd/ags/agn/agr/ago/agy/agz)."""
    q = update.callback_query
    if not _is_owner(update):
        await q.answer("⛔ Privado"); return
    await q.answer()
    from . import agenda
    r = agenda.boton(q.data)
    await q.message.reply_text(r["texto"], reply_markup=_teclado(r.get("botones")) if r.get("botones") else None)


async def on_csv(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Un CSV de ruta de estudio: vista previa y botón «Aplicar» (Fase ESTUDIO).
    El texto del mensaje, si lo hay, es el nombre de la ruta (para CSV sin columna «plan»)."""
    if not await _guard(update): return
    msg = update.effective_message
    doc = msg.document
    if (doc.file_size or 0) > 5 * 1024 * 1024:
        await _reply(update, "⚠️ El CSV pesa más de 5 MB; divídalo en partes, señor.")
        return
    f = await doc.get_file()
    datos = bytes(await f.download_as_bytearray())
    try:
        texto = datos.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = datos.decode("latin-1")
    ruta = (msg.caption or "").strip() or None
    try:
        r = await _api("POST", "/estudio/importar/pendiente", json={"texto": texto, "ruta": ruta})
    except httpx.HTTPStatusError as e:
        await _reply(update, f"⚠️ No pude leer el CSV: {_detalle(e)}")
        return
    await msg.reply_text(r["texto"] + "\n\n¿Lo aplico?", reply_markup=InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Aplicar", callback_data="est:aplicar"),
        InlineKeyboardButton("✖️ Cancelar", callback_data="est:cancelar")]]))


async def on_estudio_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not _is_owner(update):
        await q.answer("⛔ Privado"); return
    await q.answer()
    if q.data == "est:cancelar":
        await q.edit_message_text("Listo, no apliqué el CSV.")
        return
    if q.data != "est:aplicar":                       # Etapas 2 y 3: recall, refuerzos y franjas
        partes = q.data.split(":")
        try:
            if partes[1] in ("ok", "saltar", "fallo"):
                r = await _api("POST", f"/estudio/recall/{partes[1]}")
            elif partes[1] == "ref":
                r = await _api("POST", f"/estudio/refuerzos/{partes[2]}/hecho")
            elif partes[1] == "desc":                 # ☕ descanso antes del almuerzo
                r = await _api("POST", f"/estudio/franjas/{partes[2]}/descanso")
            else:                                     # est:fr:<id>:trabajo|estudio
                r = await _api("POST", f"/estudio/franjas/{partes[2]}", json={"tipo": partes[3]})
            await q.message.reply_text(r["texto"])
        except httpx.HTTPStatusError as e:
            await q.message.reply_text(f"⚠️ {_detalle(e)}")
        return
    try:
        r = await _api("POST", "/estudio/importar/confirmar")
        await q.edit_message_text(r["texto"])
    except httpx.HTTPStatusError as e:
        await q.edit_message_text(f"⚠️ {_detalle(e)}")


async def on_guia_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Guía de la franja (Fase ESTUDIO, etapa 4): ⏭️ siguiente paso · nivel A/B/C."""
    q = update.callback_query
    if not _is_owner(update):
        await q.answer("⛔ Privado"); return
    await q.answer()
    partes = q.data.split(":")
    if partes[1] == "av":
        await q.message.reply_text("Escríbame hasta dónde llegó, señor: «avancé hasta …» (una lección o un capítulo).")
        return
    try:
        if partes[1] == "sig":
            r = await _api("POST", f"/estudio/franjas/{partes[2]}/siguiente")
        elif partes[1] == "term":
            r = await _api("POST", f"/estudio/franjas/{partes[2]}/termine", json={"unidad": "capitulo"})
        elif partes[1] == "fin":
            r = await _api("POST", f"/estudio/franjas/{partes[2]}/terminar")
        else:
            r = await _api("POST", f"/estudio/franjas/{partes[2]}/nivel", json={"nivel": partes[3]})
        await q.message.reply_text(r["texto"])
    except httpx.HTTPStatusError as e:
        await q.message.reply_text(f"⚠️ {_detalle(e)}")


async def cmd_verificar(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    r = await _api("GET", "/plan/hoy")
    c = r["checklist"]
    await update.effective_message.reply_text(c["texto"], reply_markup=_teclado(c["botones"]))


async def cmd_semana(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    r = await _api("GET", "/plan/semana")
    texto = r["texto"] + (f"\n\n🧠 {r['analisis']}" if r.get("analisis") else "")
    await _reply(update, texto)


async def cmd_armar(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guard(update): return
    await update.effective_chat.send_action(ChatAction.TYPING)
    r = await _api("POST", "/plan/armar")
    await _reply(update, r["texto"])


async def on_plan_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Verificación nocturna (ver:<id>:si|parcial|no · ver:todo:<fecha>) y despertar (plan:despierto:<id>)."""
    q = update.callback_query
    if not _is_owner(update):
        await q.answer("⛔ Privado"); return
    await q.answer()
    data = q.data
    try:
        if data.startswith("plan:despierto:"):
            r = await _api("POST", f"/plan/despierto/{data.rsplit(':', 1)[1]}")
            await q.edit_message_reply_markup(None)
            await update.effective_message.reply_text(r["texto"], reply_markup=_teclado(r.get("botones")))
            return
        if data.startswith("ver:todo:"):
            r = await _api("POST", f"/plan/verificar-todo/{data.split(':', 2)[2]}")
        else:
            _, bd_id, valor = data.split(":")
            r = await _api("POST", "/plan/verificar", json={"id": int(bd_id), "valor": valor})
        try:
            await q.edit_message_text(r["texto"], reply_markup=_teclado(r["botones"]))
        except Exception:
            pass                                            # mismo texto: Telegram no deja editar
        if r.get("cierre"):
            await update.effective_message.reply_text(r["cierre"])
    except Exception as e:
        log.exception("Botón del plan")
        await update.effective_message.reply_text(f"⚠️ {e}")


async def on_reunion_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """reu:grabar[:titulo] · reu:parar — la grabación ocurre en el PC."""
    q = update.callback_query
    if not _is_owner(update):
        await q.answer("⛔ Privado"); return
    await q.answer()
    await q.edit_message_reply_markup(None)
    partes = q.data.split(":", 2)
    if partes[1] == "grabar":
        r = await _api("POST", "/reunion/iniciar", params={"titulo": partes[2]} if len(partes) > 2 else None)
    else:
        r = await _api("POST", "/reunion/detener")
    await _reply(update, r["texto"])


async def on_pc_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Botones ✅ Sí / ✖️ No de commit, push y Claude Code: equivalen a escribir «sí» o «no»."""
    q = update.callback_query
    if not _is_owner(update):
        await q.answer("⛔ Privado"); return
    await q.answer()
    await q.edit_message_reply_markup(None)
    r = await _chat_full(update.effective_chat.id, "sí" if q.data == "pc:si" else "no")
    await _responder_accion(update, r["respuesta"], r["accion"])


async def on_chat_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Botones genéricos «chat:<texto>»: equivalen a escribirle ese texto a Jarvis."""
    q = update.callback_query
    if not _is_owner(update):
        await q.answer("⛔ Privado"); return
    await q.answer()
    await q.edit_message_reply_markup(None)
    texto = q.data.split(":", 1)[1]
    if texto.startswith("#"):                             # botón largo guardado aparte
        from . import productividad_db as _pdb
        completo = _pdb.ajuste(f"boton:{texto[1:]}") or ""
        texto = completo.split(":", 1)[1] if completo.startswith("chat:") else completo
    r = await _chat_full(update.effective_chat.id, texto)
    await _responder_accion(update, r["respuesta"], r["accion"])


async def on_error(update: object, ctx: ContextTypes.DEFAULT_TYPE):
    log.error("Error en el bot: %s", ctx.error)


# ════════════════════════════════════════════════════════════
#  Ciclo de vida (lo llama main.py)
# ════════════════════════════════════════════════════════════

async def start_bot():
    global _app
    if not TOKEN:
        print("⚠️  Telegram desactivado: falta TELEGRAM_TOKEN en .env")
        return

    _app = ApplicationBuilder().token(TOKEN).build()
    _app.add_handler(CommandHandler(["start", "ayuda", "help"], cmd_start))
    _app.add_handler(CommandHandler("hoy", cmd_hoy))
    _app.add_handler(CommandHandler("manana", cmd_manana))
    _app.add_handler(CommandHandler("tareas", cmd_tareas))
    _app.add_handler(CommandHandler("tarea", cmd_tarea))
    _app.add_handler(CommandHandler("notas", cmd_notas))
    _app.add_handler(CommandHandler("nota", cmd_nota))
    _app.add_handler(CommandHandler("habitos", cmd_habitos))
    _app.add_handler(CommandHandler(["lectura", "versiculo"], cmd_lectura))
    _app.add_handler(CommandHandler("evangelio", cmd_evangelio))
    _app.add_handler(CallbackQueryHandler(on_lectura_button, pattern=r"^lec:(leida|fav|otra)$"))
    _app.add_handler(CommandHandler("motivacion", cmd_motivacion))
    _app.add_handler(CommandHandler("olvidar", cmd_olvidar))
    _app.add_handler(CommandHandler("musica", cmd_musica))
    _app.add_handler(CommandHandler("metricas", cmd_metricas))
    _app.add_handler(CommandHandler("objetivos", cmd_objetivos))
    _app.add_handler(CommandHandler("plan", cmd_plan))
    _app.add_handler(CommandHandler("horario", cmd_horario))
    _app.add_handler(CommandHandler("sos", cmd_sos))
    _app.add_handler(CommandHandler("limpio", cmd_limpio))
    _app.add_handler(CallbackQueryHandler(on_productividad_button, pattern=r"^(blq:\d+:[\w:]+|obj:\d+:\w+|sos:\w+|dormir|nada)$"))
    _app.add_handler(CommandHandler("modo", cmd_modo))
    _app.add_handler(CommandHandler("terminar", cmd_terminar))
    _app.add_handler(CommandHandler("estado", cmd_estado))
    _app.add_handler(CommandHandler("filtro", cmd_filtro))
    _app.add_handler(CallbackQueryHandler(on_mode_button, pattern=r"^(modo:\w+|mstop:(ok|no))$"))
    _app.add_handler(CommandHandler("nuevaplaylist", cmd_nuevaplaylist))
    _app.add_handler(CallbackQueryHandler(on_music_button, pattern=r"^(mplay:.+|mpc|mctl:\w+)$"))
    _app.add_handler(CallbackQueryHandler(on_habit_button, pattern=r"^(habit:\d+|noop)$"))
    _app.add_handler(CallbackQueryHandler(on_pc_button, pattern=r"^pc:(si|no)$"))
    _app.add_handler(CallbackQueryHandler(on_chat_button, pattern=r"^chat:.+$"))
    _app.add_handler(CallbackQueryHandler(on_reunion_button, pattern=r"^reu:(grabar(:.*)?|parar)$"))
    _app.add_handler(CallbackQueryHandler(on_plan_button, pattern=r"^(ver:\d+:(si|parcial|no)|ver:todo:[\d-]+|plan:despierto:\d+)$"))
    _app.add_handler(CommandHandler("verificar", cmd_verificar))
    _app.add_handler(CommandHandler("semana", cmd_semana))
    _app.add_handler(CommandHandler("armar", cmd_armar))
    _app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO | filters.Document.AUDIO, on_voice))
    _app.add_handler(MessageHandler(filters.Document.FileExtension("csv"), on_csv))
    _app.add_handler(CallbackQueryHandler(on_agenda_button, pattern=r"^ag[a-z]:\d+(?::[\w-]+)?$"))
    _app.add_handler(CallbackQueryHandler(on_familia_button, pattern=r"^fam:(no|\d+)$"))
    _app.add_handler(CallbackQueryHandler(on_voz_button, pattern=r"^voz:(msg|bit|con|ok):\d+$"))
    _app.add_handler(CallbackQueryHandler(on_guia_button, pattern=r"^guia:((sig|term|av|fin):\d+|niv:\d+:[ABC])$"))
    _app.add_handler(CallbackQueryHandler(on_estudio_button, pattern=r"^est:(aplicar|cancelar|ok|saltar|fallo|ref:\d+|desc:\d+|fr:\d+:(trabajo|estudio))$"))
    _app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    _app.add_error_handler(on_error)

    await _app.initialize()
    await _app.bot.set_my_commands([
        BotCommand("hoy", "Agenda y tareas de hoy"),
        BotCommand("manana", "Agenda de mañana"),
        BotCommand("tareas", "Tareas pendientes"),
        BotCommand("tarea", "Crear una tarea"),
        BotCommand("notas", "Últimas notas"),
        BotCommand("nota", "Guardar una nota"),
        BotCommand("habitos", "Marcar hábitos de hoy"),
        BotCommand("lectura", "Lectura bíblica del día (o /lectura ira)"),
        BotCommand("evangelio", "Evangelio del día"),
        BotCommand("motivacion", "Mensaje de ánimo"),
        BotCommand("plan", "Qué avanzar hoy"),
        BotCommand("objetivos", "Progreso de la semana"),
        BotCommand("horario", "Horario de hoy"),
        BotCommand("verificar", "Verificar lo de hoy (✅/❌)"),
        BotCommand("semana", "Resumen de la semana"),
        BotCommand("armar", "Rehacer el horario de la semana"),
        BotCommand("sos", "Ayuda inmediata ante una tentación"),
        BotCommand("limpio", "Contador de días limpio"),
        BotCommand("modo", "Iniciar un modo de trabajo"),
        BotCommand("terminar", "Terminar el modo activo"),
        BotCommand("estado", "¿Cuánto falta del modo?"),
        BotCommand("filtro", "Estado del filtro de contenido"),
        BotCommand("musica", "Poner música"),
        BotCommand("nuevaplaylist", "Agregar una playlist tuya"),
        BotCommand("olvidar", "Nueva conversación"),
        BotCommand("metricas", "Rendimiento de Jarvis (ej. /metricas 48)"),
    ])
    await _app.start()
    await _app.updater.start_polling(drop_pending_updates=True)

    estado = "vinculado a tu chat" if OWNER_CHAT_ID else "esperando /start para vincularte"
    print(f"🤖 Bot de Telegram activo ({estado})")


async def stop_bot():
    global _app
    if not _app:
        return
    for paso in (_app.updater.stop, _app.stop, _app.shutdown):
        try:
            await paso()
        except Exception:
            pass                     # si no alcanzó a iniciar, no hay nada que detener
    _app = None


async def send_document_to_owner(ruta, caption: str = ""):
    """Envía un archivo (actas, documentos) al chat del dueño."""
    if not (_app and OWNER_CHAT_ID):
        return
    try:
        with open(ruta, "rb") as f:
            await _app.bot.send_document(chat_id=int(OWNER_CHAT_ID), document=f, caption=caption[:1000])
    except Exception as e:
        log.warning("No pude enviar el archivo a Telegram: %s", e)


async def send_to_owner(text: str, botones: list | None = None):
    """Envía un mensaje proactivo (scheduler, horario, SOS…), con botones opcionales."""
    if not (_app and OWNER_CHAT_ID):
        return
    try:
        partes = list(_chunks(text))
        for i, part in enumerate(partes):
            teclado = _teclado(botones) if i == len(partes) - 1 else None
            await _app.bot.send_message(chat_id=int(OWNER_CHAT_ID), text=part, reply_markup=teclado)
    except Exception as e:
        log.warning("No pude enviar a Telegram: %s", e)
