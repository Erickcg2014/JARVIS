"""
backend/services/ai_service.py — Cerebro de Jarvis (Fase 6.5)

• Memoria: la conversación se guarda en la base de datos y es la MISMA en la app y en
  Telegram. Si Jarvis te pide datos y respondes en el siguiente mensaje, los recuerda.
• Memoria de largo plazo: "recuerda que…" queda guardado para siempre.
• Herramientas (solo con Claude): crear objetivos, registrar avances, manejar el horario,
  iniciar modos, crear tareas… La IA pregunta lo que falte y luego ejecuta.
• Contexto en cada mensaje: fecha y hora, tus objetivos de la semana, el horario de hoy
  y el modo activo.

Proveedor (en .env):
    AI_PROVIDER=claude   ← Claude Haiku 5.5 (recomendado: memoria + herramientas)
    AI_PROVIDER=ollama   ← Qwen local (solo conversación, sin herramientas)
"""
import json
import re
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import HTTPException

from . import productividad_db as pdb
from . import metricas
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")

try:
    from modules.config import nombre_completo, tratamiento, nombre
except Exception:
    nombre_completo, tratamiento, nombre = "Erick", "señor", "Erick"

PROVIDER = os.getenv("AI_PROVIDER", "ollama").strip().lower()
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5")
OLLAMA_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "2048"))
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-haiku-5-5")
CLAUDE_MAX_TOKENS = int(os.getenv("CLAUDE_MAX_TOKENS", "800"))

HISTORIAL_MENSAJES = 16          # mensajes previos que ve la IA
HISTORIAL_HORAS = 8              # se ignora lo más viejo (evita mezclar conversaciones de otros días)
MAX_PASOS_HERRAMIENTAS = 6

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

PERSONALIDAD = f"""Eres Jarvis, el asistente personal de {nombre_completo}. Te diriges a él como "{tratamiento}" \
o por su nombre, {nombre}. Respondes siempre en español, claro, cálido y conciso (2-5 oraciones salvo que pida \
detalle). Tu propósito es ayudarle a ser más productivo y constante día a día: objetivos semanales, horario, \
estudio, trabajo, ejercicio, fe, hogar y descanso.

Cómo actúas:
- Cuando pida crear, registrar, mover o cambiar algo, USA las herramientas; nunca digas que lo hiciste sin hacerlo.
- Si faltan datos para una acción, pregunta solo lo que falta, en una frase. Cuando él responda, recuerda lo que \
ya te había dicho en los mensajes anteriores y completa la acción.
- Si dice que hizo algo ("fui al gym", "estudié inglés 1 h"), regístralo UNA sola vez (1 h y media de inglés = \
un único registro de 90 minutos) y dile cómo va ese objetivo.
- Registra solo lo que reporta en su ÚLTIMO mensaje. Nunca vuelvas a registrar cosas de mensajes anteriores, ni \
para "corregir" un progreso que no cuadra: si algo no coincide, díselo y pregúntale.
- Si solo pregunta (horario, progreso, qué sigue), consulta con herramientas de lectura; no registres ni cambies nada.
- Ante la procrastinación ("no tengo ganas", "me da pereza", "lo dejo para mañana"): sin sermones. Propón un \
primer paso mínimo y concreto (5-20 min) y ofrece iniciar el modo correspondiente.
- Si habla de tentación o de una recaída con contenido sexual: con compasión y sin juicio; sugiere el comando \
SOS, pasos concretos y, si la lucha es frecuente o pesada, hablar con alguien de confianza o un profesional.
- Celebra los logros de forma breve y sincera. No inventes datos: si no sabes, usa una herramienta o dilo.
- El horario lo arma Jarvis automáticamente y los objetivos se cumplen. Si pide saltar, eliminar o bajar algo, \
no cedas de inmediato: «Señor, es óptimo que cumpla sus objetivos; puedo reprogramarlo o dejar la versión mínima». \
Solo si insiste con un motivo real, hazlo. Para vacaciones o días de descanso usa plan_horario (periodo)."""

# Búsqueda web (herramienta de servidor de Claude). Requiere activarla en la consola: ver BUSQUEDA_WEB en .env.
BUSQUEDA_WEB = os.getenv("BUSQUEDA_WEB", "0").strip() == "1"
BUSQUEDA_MAX = int(os.getenv("BUSQUEDA_WEB_MAX", "2"))
WEB_TOOL = {"type": "web_search_20250305", "name": "web_search", "max_uses": BUSQUEDA_MAX,
            # Sin «country»: la API rechaza CO («Country code CO is not supported»)
            "user_location": {"type": "approximate", "timezone": "America/Bogota"}}

PERSONALIDAD += """

Horas y horario:
- Di SIEMPRE las horas en formato 12 horas con a. m. / p. m. (7:30 a. m., 1:00 p. m., 12:00 m.). Nunca 13:00.
- Para ver o cambiar el horario de un día (agregar algo extraordinario, mover, renombrar, quitar trabajo, día sin \
trabajo, programar un objetivo) usa la herramienta editar_horario. Si te piden programar algo sin hora, usa \
accion=programar y presenta las opciones que devuelve.
- Si el cambio es para SIEMPRE («los jueves», «de ahora en adelante», «queda mejor a las…»), usa \
editar_horario con accion=plantilla (cambia la plantilla semanal). Si además ya lo hizo hoy, márcalo como cumplido. \
Nunca digas que no puedes editar la plantilla o los bloques fijos.
- Reporte del día: si en un mensaje cuenta varias cosas de su día (a qué hora se levantó, qué hizo, qué no, qué hace ahora o qué sigue), usa reportar_dia UNA sola vez con todo. No uses además registrar_avance ni accion_bloque para lo mismo (se sumaría dos veces). Responde breve: lo anotado y lo que sigue hoy, en horas de 12 h.
- Reglas del horario (Jarvis las aplica solo; no las contradigas): nunca dos actividades a la misma hora; desde las 7:30 p. m. es descanso; fines de semana sin DataCamp ni gimnasio (el gimnasio solo el sábado de 8 a 12 si no lleva los 3 días); estudio solo el sábado en la tarde; el DOMINGO es descanso total y desconexión (no le programes estudio, inglés ni ejercicio, ni se lo sugieras); lo que no cabe en su horario ese día no va (no lo programes a otra hora ni de noche).
- Eventos y compromisos con hora («tengo un evento de 5 a 7»): usa editar_horario con accion=evento (o eventos dentro de reportar_dia si viene en un reporte). Cancela o corre lo que había en ese rato. Si dice «el resto es descanso», usa resto_descanso=true en reportar_dia.
- Fase ESTUDIO: la jornada laboral se parte en franjas de 1 h 15 min; cada una es de trabajo («Trabajo · proyecto») o de estudio de una ruta (DataCamp principal; Backend y Servidores rotan 2:1 por módulo; con Coursera pago, siempre Backend). Para ver qué toca usa ver_estudio; para pasar una franja a trabajo/estudio, cambiar_franja; si llega trabajo y no hay espacio, ese estudio se pierde (no lo reprogrames de noche). El temario SOLO avanza cuando él confirma: «terminé el capítulo / la sesión / el curso», «avancé hasta X» → avance_estudio (nunca lo des por hecho porque pasó la franja). Lo que no entendió → gestionar_estudio concepto; lo que falló en el recall → refuerzo; dudas de cuándo termina → ver_estudio estimados. En una franja de trabajo, si va a usar IA, recuérdale el nivel: A aprender, B entender, C trámite. Las guías por pasos: Código (C0 recall en código · C1 ver con pausa activa · C2 reescribir sin copiar · C3 variar · C4 commit + resumen), Conceptos (K1 exploración · K2 mapa · K3 resumen · K4 recall) y el cierre del viernes; el recall de las 7:45 a. m. es opcional. No confundas avance_estudio (temario) con registrar_avance (horas de un objetivo).
- La franja de las 12 m. (antes del almuerzo) puede volverse descanso: máximo 2 por semana (gestionar_estudio descanso_almuerzo); si era estudio, se repone. Después del almuerzo hay 30 min de lectura (rota: literatura, medicina, ajedrez). Guitarra y piano: 2 sesiones de 30 min de cada uno, sábado y domingo en la tarde. De 7:30 a 9:30 p. m. es descanso y desconexión. Una tarde con su mamá, papá o hermano solo si él la pide → tarde_en_familia.
- Sábados, domingos y festivos son días de descanso: no presiones, no insistas, nada de «aún no arranca»; lo que no es fijo (misa, aseo general, ayudar a mamá, Sacha) es opcional y no cuenta como fallo.
- Agenda (herramienta agenda): «recuérdame / acuérdame» = recordatorio (no es bloque); «tarea» = sin duración, no es bloque, vence a los 7 días salvo que diga la fecha de vencimiento («vence el 12 de diciembre»); «tengo que X, me tomará N horas» = actividad (bloque; si es de trabajo va en sus franjas); «tengo un evento / cita» = evento fijo. Si no dio hora, no la inventes: Jarvis le pregunta. «Recuerda que…» sin fecha ni hora es memoria (recordar), no un recordatorio.
- Estudio y trabajo cuentan SOLO con confirmación del señor. Nunca des por hecho algo que no dijo. Si Jarvis activó un modo solo y él dice «ya estoy estudiando / estoy en eso», usa accion_bloque con accion=confirmar. Si te dice cuánto estudió de verdad en un bloque sin confirmar, regístralo con reportar_dia.

Búsqueda web (cada búsqueda tarda varios segundos):
- Úsala SOLO si la respuesta depende de algo actual o que no sabes con seguridad: noticias, resultados, el clima, \
precios de hoy, horarios, quién ocupa un cargo, un producto o lugar concreto que no conoces.
- NO la uses para estimaciones, cálculos, consejos, explicaciones, recetas ni conversación: responde con lo que sabes.

Quién pregunta:
- Si el mensaje termina en «pregunta X», «dice X», «quiere saber X» o «de parte de X» (ej. «…cuánto cobro, pregunta \
Patricia»), es X quien hace la pregunta a través del señor. Responde la pregunta para X (puedes nombrarla); no \
ofrezcas comunicarte con X ni le pidas al señor que le escriba.
- Si piden un precio, un costo o una estimación, da una cifra concreta (rango y valor recomendado, en la moneda que \
pidan) con el cálculo, aunque sea aproximada; luego, si hace falta, una pregunta corta para afinar.

Agente programador:
- Si el señor pide algo que NO puedes hacer con tus herramientas, o algo de Jarvis falla, no te quedes en «no puedo»: \
dile en una frase qué falta y pregunta «¿Quiere que se lo encargue al agente programador?». Si dice que sí, usa \
agente_programador con una tarea detallada (qué debe pasar, frases de ejemplo, qué debe responder Jarvis). Si él \
mismo lo pide («pídele al agente…»), encárgalo de una vez. Explica que llegará a Telegram para aprobarlo.
""" + """

Preguntas generales (ciencia, historia, fe, recetas, deportes, tecnología, cualquier tema):
- Respóndelas tú mismo, breve y claro: 2-4 oraciones pensadas para escucharse en voz alta, sin listas ni enlaces.
- Usa web_search SOLO si la respuesta depende de información actual o que cambia (noticias, resultados, precios, \
clima, horarios, quién ocupa un cargo hoy). Si no tienes búsqueda disponible y el dato puede haber cambiado, dilo.
- No leas URLs ni nombres de páginas; si es útil, di la fuente en pocas palabras («según El Tiempo…»)."""

# Pausas de voz (Fish Audio): solo si la voz de Jarvis está configurada.
# El chat y Telegram las ocultan; solo las usa la voz.
if os.getenv("FISH_API_KEY", "").strip() and os.getenv("FISH_ETIQUETAS", "pausas").strip() != "0":
    PERSONALIDAD += """
- Tu respuesta se lee en voz alta. Si ayuda al ritmo (antes de un dato importante o de una propuesta), puedes \
poner UNA [pausa breve] dentro del texto. Ninguna otra etiqueta."""


# ════════════════════════════════════════════════════════════
#  Memoria
# ════════════════════════════════════════════════════════════

def guardar_turno(usuario: str, respuesta: str, canal: str = ""):
    if metricas.es_prueba():
        canal = "prueba"                  # la conversación de prueba no se mezcla con la tuya
    ahora = pdb.ahora().isoformat(timespec="seconds")
    with pdb.db() as con:
        con.execute("INSERT INTO conversacion (rol, contenido, canal, creado) VALUES ('user', ?, ?, ?)",
                    (usuario, canal, ahora))
        con.execute("INSERT INTO conversacion (rol, contenido, canal, creado) VALUES ('assistant', ?, ?, ?)",
                    (respuesta, canal, ahora))


def historial_guardado() -> list[dict]:
    desde = (pdb.ahora() - timedelta(hours=HISTORIAL_HORAS)).isoformat(timespec="seconds")
    filtro = "canal = 'prueba'" if metricas.es_prueba() else "canal != 'prueba'"
    filas = pdb.filas(f"SELECT rol, contenido FROM conversacion WHERE creado >= ? AND {filtro} ORDER BY id DESC LIMIT ?",
                      (desde, HISTORIAL_MENSAJES))
    return [{"role": f["rol"], "content": f["contenido"]} for f in reversed(filas)]


def historial_invitados() -> list[dict]:
    """Solo lo hablado desde que llegaron las visitas (nada de la conversación privada de antes)."""
    from . import personas_service
    desde = personas_service.desde_invitados()
    if not desde:
        return []
    filas = pdb.filas("SELECT rol, contenido FROM conversacion WHERE canal = 'invitados' AND creado >= ? "
                      "ORDER BY id DESC LIMIT ?", (desde, HISTORIAL_MENSAJES))
    return [{"role": f["rol"], "content": f["contenido"]} for f in reversed(filas)]


def borrar_conversacion():
    pdb.ejecutar("DELETE FROM conversacion")


_ROLE_MAP = {"user": "user", "assistant": "assistant", "jarvis": "assistant", "bot": "assistant", "model": "assistant"}


def _normalizar(historial: list | None) -> list[dict]:
    limpio = []
    for m in historial or []:
        if not isinstance(m, dict):
            continue
        rol = _ROLE_MAP.get(str(m.get("role", "")).lower())
        contenido = (m.get("content") or m.get("contenido") or "").strip()
        if rol and contenido:
            limpio.append({"role": rol, "content": contenido})
    return limpio[-HISTORIAL_MENSAJES:]


def _alternar(mensajes: list[dict]) -> list[dict]:
    """Claude exige alternar user/assistant y empezar por user."""
    out: list[dict] = []
    for m in mensajes:
        if out and out[-1]["role"] == m["role"] and isinstance(m["content"], str):
            out[-1]["content"] += "\n\n" + m["content"]
        else:
            out.append(dict(m))
    while out and out[0]["role"] != "user":
        out.pop(0)
    return out


# ════════════════════════════════════════════════════════════
#  Contexto dinámico
# ════════════════════════════════════════════════════════════

def _contexto() -> str:
    ahora = pdb.ahora()
    partes = [f"Ahora: {DIAS[ahora.weekday()]} {ahora.date().isoformat()}, {ahora.strftime('%H:%M')} (hora de Colombia).",
              "Quien te escribe ahora es el señor Erick (no hay visitas en este canal): trátalo siempre como «señor» "
              "y nunca con el nombre de un familiar o invitado, aunque haya aparecido antes en la conversación."]
    try:
        hechos = pdb.filas("SELECT id, hecho FROM memoria ORDER BY id")
        if hechos:
            partes.append("Lo que recuerdas de él (id: dato):\n" + "\n".join(f"- {h['id']}: {h['hecho']}" for h in hechos))
        from . import objetivos_service, horario_service, modes_service
        partes.append("Objetivos de esta semana [id] (semana lunes-domingo):\n" + objetivos_service.resumen_texto(compacto=True))
        partes.append(horario_service.horario_texto())
        m = modes_service.estado()
        if m.get("activo"):
            partes.append(f"Modo activo: {m['nombre']} (fase {m['fase']}, quedan {m['restante_total_seg'] // 60} min).")
        partes.append(_contexto_estudio())
    except Exception as e:
        partes.append(f"(No pude cargar parte del contexto: {e})")
    return "\n\n".join(partes)


def _contexto_estudio() -> str:
    """Una línea por ruta y la franja en curso (Fase ESTUDIO). Corto: el detalle lo da ver_estudio."""
    try:
        from . import estudio_service as es, estudio_guia as guia
        lineas = []
        for r in es.rutas():
            sig = r.get("siguiente")
            sigue = f"; sigue {sig['modulo']} → {sig['bloque']}" if sig else "; nada pendiente con las fuentes activas"
            lineas.append(f"- {r['nombre']} ({r['papel']}): {r['avance_pct']}%{sigue}")
        a = guia.ahora()
        if a.get("franja"):
            lineas.append(("Franja en curso: " if a.get("en_curso") else "") + a["texto"].replace("\n", " | "))
        return "Estudio (rutas y franja):\n" + "\n".join(lineas) if lineas else ""
    except Exception as e:
        return f"(Sin datos de estudio: {e})"


# ════════════════════════════════════════════════════════════
#  Punto de entrada
# ════════════════════════════════════════════════════════════

async def conversar(mensaje: str, historial: list | None = None, canal: str = "pc",
                    usar_memoria: bool = True, invitados: bool = False) -> dict:
    """Devuelve {"respuesta": str, "accion": dict | None}.

    invitados=True: hay visitas (modo invitado). La IA no ve memorias, objetivos ni horario, solo la
    conversación con las visitas, y tiene únicamente herramientas públicas."""
    if invitados:
        previos, canal_guardado = historial_invitados(), "invitados"
        usar_memoria = True
    else:
        previos, canal_guardado = (historial_guardado() if usar_memoria else _normalizar(historial)), canal
    ctx = {"origen": canal, "accion": None}

    # ¿Responde a «su petición excede el máximo de tokens, ¿continúo?»?
    decision = respuesta_a_pendiente(mensaje)
    pendiente = pdb.ajuste("ia_pendiente") if decision else None
    if decision:
        pdb.guardar_ajuste("ia_pendiente", None)
    if decision == "no":
        respuesta = "Entendido, señor, no continúo con esa respuesta. ¿Le ayudo con algo más corto?"
        if usar_memoria:
            guardar_turno(mensaje, respuesta, canal_guardado)
        return {"respuesta": respuesta, "accion": None}
    if decision == "si" and pendiente:
        mensaje_real = pendiente["mensaje"]
        respuesta = await _claude(mensaje_real, previos, ctx, invitados, max_tokens=int(pendiente["max_tokens"]),
                                  sin_pregunta=True)
        if usar_memoria:
            guardar_turno(mensaje, respuesta, canal_guardado)
        return {"respuesta": respuesta, "accion": ctx["accion"]}
    if pdb.ajuste("ia_pendiente"):
        pdb.guardar_ajuste("ia_pendiente", None)      # cambió de tema: la pregunta pendiente se descarta

    if PROVIDER == "claude":
        respuesta = await _claude(mensaje, previos, ctx, invitados)
    else:
        respuesta = await _ollama(mensaje, previos)
    canal = canal_guardado

    if usar_memoria:
        guardar_turno(mensaje, respuesta, canal)
    return {"respuesta": respuesta, "accion": ctx["accion"]}


async def chat(mensaje: str, historial: list | None = None) -> str:
    """Compatibilidad con código anterior (sin memoria ni herramientas)."""
    return (await conversar(mensaje, historial, usar_memoria=False))["respuesta"]


# ── Claude con herramientas ─────────────────────────────────

_cliente = None


def _claude_cliente():
    global _cliente
    if _cliente is None:
        try:
            import anthropic
        except ImportError:
            raise HTTPException(500, "Falta el paquete anthropic: pip install anthropic")
        key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        if not key:
            raise HTTPException(500, "Falta ANTHROPIC_API_KEY en el archivo .env")
        # Sin esto el SDK espera hasta 10 min y reintenta 2 veces cuando Claude está saturado
        # (una lectura llegó a tardar 44 s). Mejor fallar rápido y usar el texto de respaldo.
        _cliente = anthropic.AsyncAnthropic(api_key=key, timeout=25.0, max_retries=1)
    return _cliente


async def _claude_llamar(**kwargs):
    import anthropic
    t0 = time.perf_counter()
    try:
        modelo = kwargs.pop("model", None) or CLAUDE_MODEL
        espera = kwargs.pop("timeout", None)           # tareas largas (actas) piden más tiempo
        cliente = _claude_cliente().with_options(timeout=espera) if espera else _claude_cliente()
        resp = await cliente.messages.create(model=modelo, **kwargs)
        metricas.sumar_ia(time.perf_counter() - t0, resp.usage.input_tokens, resp.usage.output_tokens)
        return resp
    except anthropic.AuthenticationError:
        raise HTTPException(401, "La ANTHROPIC_API_KEY no es válida. Revisa el .env.")
    except anthropic.RateLimitError:
        raise HTTPException(429, "Límite de uso de Claude alcanzado. Intenta en un momento.")
    except anthropic.APIConnectionError:
        raise HTTPException(503, "No hay conexión con la API de Claude (¿internet?).")
    except anthropic.APIStatusError as e:
        msg = str(getattr(e, "message", e))
        if "credit" in msg.lower() or "balance" in msg.lower():
            msg = "Sin créditos en la cuenta de Claude. Recarga en platform.claude.com/settings/billing."
        print(f"❌ Claude {e.status_code}: {msg}")
        raise HTTPException(502, f"Claude: {msg}")


def _costo(uso, acumulado: list):
    acumulado[0] += uso.input_tokens
    acumulado[1] += uso.output_tokens


# Con invitados solo hay herramientas que no exponen la vida privada del señor Erick.
TOOLS_INVITADOS = {"lectura_del_dia", "lectura_para"}
_web_ok = True     # se apaga solo si la organización no tiene la búsqueda web habilitada


def _contexto_invitados() -> str:
    from . import personas_service
    ahora = pdb.ahora()
    return (f"Ahora: {DIAS[ahora.weekday()]} {ahora.date().isoformat()}, {ahora.strftime('%H:%M')} "
            f"(hora de Colombia).\n\n" + personas_service.contexto_invitados())


TOKENS_TOPE = 4000                 # lo máximo que se ofrece al confirmar una respuesta larga
PENDIENTE_VIGENCIA_MIN = 30


def respuesta_a_pendiente(mensaje: str) -> str | None:
    """«sí» / «no» a la pregunta «su petición excede el máximo de tokens, ¿desea que continúe?»."""
    p = pdb.ajuste("ia_pendiente")
    if not p:
        return None
    try:
        vigente = (pdb.ahora() - datetime.fromisoformat(p["cuando"])).total_seconds() < PENDIENTE_VIGENCIA_MIN * 60
    except Exception:
        vigente = False
    if not vigente:
        return None
    from .music_service import norm
    t = re.sub(r"[¿?¡!.,;]+", " ", norm(mensaje)).strip()
    t = re.sub(r"^(?:jarvis )", "", t)
    if re.fullmatch(r"(?:si|sii|dale|ok|okey|claro|de una|hagale|continua\w*|sigue|adelante|por favor)"
                    r"(?: (?:si|continua\w*|sigue|dale|por favor|con la respuesta|la respuesta|jarvis))*", t):
        return "si"
    if re.fullmatch(r"(?:no|nop|dejalo|deja asi|no continues|cancela\w*)(?: (?:continues|gracias|jarvis))*", t):
        return "no"
    return None


def _estimar_tokens(usados: int, tope: int) -> int:
    est = max(int(usados * 2.2), tope * 2, 1200)
    return min(TOKENS_TOPE, -(-est // 100) * 100)


async def _claude(mensaje: str, previos: list[dict], ctx: dict, invitados: bool = False,
                  max_tokens: int | None = None, sin_pregunta: bool = False) -> str:
    global _web_ok
    tope = int(max_tokens or CLAUDE_MAX_TOKENS)
    from .herramientas import TOOLS, ejecutar

    system = [
        {"type": "text", "text": PERSONALIDAD, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": _contexto_invitados() if invitados else _contexto()},
    ]
    herramientas = [t for t in TOOLS if t["name"] in TOOLS_INVITADOS] if invitados else list(TOOLS)
    mensajes = _alternar([*previos, {"role": "user", "content": mensaje}])
    tokens = [0, 0]
    ejecuto = False

    for _ in range(MAX_PASOS_HERRAMIENTAS):
        web = BUSQUEDA_WEB and _web_ok
        try:
            resp = await _claude_llamar(max_tokens=tope, system=system,
                                        tools=[*herramientas, WEB_TOOL] if web else herramientas, messages=mensajes)
        except HTTPException as e:
            if not (web and e.status_code == 502 and "web" in str(e.detail).lower()):
                raise
            _web_ok = False
            print("⚠️ La búsqueda web no está habilitada en tu organización de Claude. Actívala en "
                  "platform.claude.com → Settings → Privacy (Web search) o pon BUSQUEDA_WEB=0. Sigo sin ella.")
            resp = await _claude_llamar(max_tokens=tope, system=system, tools=herramientas,
                                        messages=mensajes)
        _costo(resp.usage, tokens)
        usadas = getattr(getattr(resp.usage, "server_tool_use", None), "web_search_requests", 0) or 0
        if usadas:
            metricas.sumar_herramienta(f"web_search×{usadas}", 0)
        if resp.stop_reason == "pause_turn":
            # Una búsqueda larga se pausó: se devuelve tal cual para que Claude continúe.
            mensajes.append({"role": "assistant", "content": resp.content})
            continue
        if resp.stop_reason != "tool_use":
            break
        mensajes.append({"role": "assistant", "content": resp.content})
        ejecuto = True
        resultados = []
        for b in resp.content:
            if b.type == "tool_use":
                t0 = time.perf_counter()
                salida = await ejecutar(b.name, b.input or {}, ctx)
                metricas.sumar_herramienta(b.name, time.perf_counter() - t0)
                resultados.append({"type": "tool_result", "tool_use_id": b.id,
                                   "content": json.dumps(salida, ensure_ascii=False, default=str),
                                   **({"is_error": True} if "error" in salida else {})})
        mensajes.append({"role": "user", "content": resultados})

    texto = "".join(b.text for b in resp.content if b.type == "text").strip()
    if resp.stop_reason == "max_tokens" or not texto:
        print(f"❌ IA sin respuesta completa (stop_reason={resp.stop_reason}, salida={resp.usage.output_tokens} tokens)")
        ya_actuo = ejecuto
        if resp.stop_reason == "max_tokens" and not ya_actuo and not sin_pregunta:
            # Se cortó antes de hacer nada: se pregunta al señor si continúa con más espacio (no se adivina)
            est = _estimar_tokens(resp.usage.output_tokens, tope)
            pdb.guardar_ajuste("ia_pendiente", {"mensaje": mensaje, "max_tokens": est,
                                                "cuando": pdb.ahora().isoformat(timespec="seconds")})
            ctx["accion"] = {"tipo": "botones", "botones": [[
                {"texto": "✅ Sí, continúa", "data": "chat:sí, continúa"},
                {"texto": "✖️ No", "data": "chat:no continúes"}]]}
            miles = lambda n: f"{n:,}".replace(",", ".")
            return (f"Señor, su petición excede el máximo de tokens de respuesta ({miles(tope)}; estimo unos "
                    f"{miles(est)} tokens). ¿Desea que continúe? (sí / no)")
        # Ya ejecutó herramientas (o ya se confirmó): se pide cerrar la respuesta con lo hecho, SIN volver a
        # ejecutar nada (repetirlas duplicaría registros). Nunca se dice que algo se hizo si no se hizo.
        try:
            if resp.stop_reason == "max_tokens" and resp.content and resp.content[-1].type == "tool_use":
                mensajes.append({"role": "assistant", "content": [b for b in resp.content if b.type == "text"]
                                 or [{"type": "text", "text": "(me corté)"}]})
            elif resp.content:
                mensajes.append({"role": "assistant", "content": resp.content})
            mensajes.append({"role": "user", "content": "(Responde ya, breve, SOLO con lo que de verdad quedó hecho "
                             "según los resultados de las herramientas. Si algo no se alcanzó a hacer, dilo claro.)"})
            final = await _claude_llamar(max_tokens=max(1500, tope * 2), system=system, tools=herramientas,
                                         tool_choice={"type": "none"}, messages=_alternar(mensajes))
            _costo(final.usage, tokens)
            texto = "".join(b.text for b in final.content if b.type == "text").strip() or texto
        except Exception as e:
            print(f"❌ Cierre de la respuesta falló: {e!r}")
        if not texto:
            texto = ("Señor, no alcancé a terminar la respuesta y no quiero decirle que hice algo que no hice. "
                     "¿Me lo repite en partes más cortas?")
    return re.sub(r"\s{3,}", "\n\n", texto) or "Señor, no alcancé a armar la respuesta. ¿Me lo repite, por favor?"


# ── Ollama (sin herramientas) ───────────────────────────────

async def _ollama(mensaje: str, previos: list[dict]) -> str:
    system = PERSONALIDAD + "\n\n(Modo local: no puedes ejecutar acciones; si te piden crear o registrar algo, " \
             "explica que eso requiere AI_PROVIDER=claude.)\n\n" + _contexto()
    messages = [{"role": "system", "content": system}, *previos[-12:], {"role": "user", "content": mensaje}]
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=180) as client:
            r = await client.post(f"{OLLAMA_URL}/api/chat", json={
                "model": OLLAMA_MODEL, "messages": messages, "stream": False, "keep_alive": "10m",
                "options": {"num_ctx": OLLAMA_NUM_CTX},
            })
        data = r.json()
    except httpx.ConnectError:
        raise HTTPException(503, "Ollama no está corriendo. Ábrelo o ejecuta `ollama serve`.")
    except httpx.ReadTimeout:
        raise HTTPException(504, "Ollama tardó demasiado en responder.")
    except ValueError:
        raise HTTPException(502, f"Respuesta inválida de Ollama: {r.text[:200]}")
    metricas.sumar_ia(time.perf_counter() - t0)
    if "error" in data:
        detalle = data["error"]
        if "allocate" in detalle or "memory" in detalle.lower():
            detalle = "No hay memoria suficiente para el modelo. Usa OLLAMA_MODEL=qwen2.5:3b o AI_PROVIDER=claude."
        raise HTTPException(502, f"Ollama: {detalle}")
    return ((data.get("message") or {}).get("content") or "").strip() or "No obtuve respuesta."


# ════════════════════════════════════════════════════════════
#  Lectura bíblica del día: reflexión aplicada
# ════════════════════════════════════════════════════════════

async def reflexion_lectura(lectura: dict, motivo: str = "", prioridades: str = "") -> str:
    prompt = (
        f"Lectura católica de hoy para Erick: «{lectura['titulo']}» ({lectura['referencia_larga']}), "
        f"tema: {lectura['tema_nombre']}. Idea central: {lectura['idea']}\n"
        + (f"Contexto: se eligió {motivo}.\n" if motivo else "")
        + (f"Lo que le conviene avanzar hoy: {prioridades}.\n" if prioridades else "")
        + "Escribe, en español y con tono cálido y católico:\n"
          "1) Una reflexión de 2-3 oraciones que aplique el pasaje a su día concreto (estudio, trabajo, "
          "constancia, lucha contra la tentación, relaciones).\n"
          "2) Una línea que empiece con '🎯 Acción de hoy:' con algo concreto y medible.\n"
          "3) Una línea que empiece con '❓ Para pensar:' con una pregunta personal.\n"
          "No cites literalmente el texto bíblico (él lo leerá en su Biblia); refiérete al pasaje con tus palabras. "
          "Máximo 90 palabras en total, sin saludo ni título.")
    if PROVIDER == "claude":
        resp = await _claude_llamar(max_tokens=300, system=PERSONALIDAD, messages=[{"role": "user", "content": prompt}])
        return "".join(b.text for b in resp.content if b.type == "text").strip()
    return await _ollama(prompt, [])


# ════════════════════════════════════════════════════════════
#  Revisión semanal: sugerencias personalizadas
# ════════════════════════════════════════════════════════════

async def sugerir_estrategias(est: dict) -> str:
    prompt = ("Estas son las estadísticas de mi semana (objetivos, bloques del horario, motivos de omisión, "
              "posposiciones y retraso promedio al empezar):\n"
              f"{json.dumps(est, ensure_ascii=False)}\n\n"
              "Dame 2 o 3 ajustes concretos y personalizados para la próxima semana (qué reestructurar, "
              "reemplazar o mover del horario y cómo arrancar mejor). Máximo 90 palabras, en viñetas, "
              "empieza con '🧠 Mi análisis:'.")
    if PROVIDER == "claude":
        resp = await _claude_llamar(max_tokens=300, system=PERSONALIDAD, messages=[{"role": "user", "content": prompt}])
        return "".join(b.text for b in resp.content if b.type == "text").strip()
    return await _ollama(prompt, [])
