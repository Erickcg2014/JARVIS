"""
backend/services/bienestar_service.py — Apoyo contra la tentación (Fase 6.5)

• SOS ("Jarvis, SOS", "estoy tentado", /sos): pasos inmediatos, bloqueo extra de 30 min,
  versículo y seguimiento a los 10 minutos con botones (lo superé / recaí / sigo mal).
• Contador privado de días limpio con hitos. Una caída no borra lo aprendido:
  se registra sin juicio y se vuelve a empezar.
• Horas de riesgo (22:00–05:00): bloquea también redes y YouTube y hace un check-in
  para ir a dormir (registra el objetivo "Dormir antes de las 11 pm").
Los mensajes privados (contador, hitos, seguimiento SOS) van SOLO a Telegram,
nunca a la voz del PC.
"""
import asyncio
import json
import random
import re
from datetime import datetime, timedelta, time as dtime
from pathlib import Path

from . import blocker
from . import productividad_db as pdb
from .music_service import norm, _contiene
from .metricas import es_prueba

CONFIG = Path(__file__).resolve().parents[1] / "data" / "bloqueos.json"
SECCION_NOCHE = "JARVIS NOCHE"
SECCION_SOS = "JARVIS SOS"
HITOS = [1, 3, 7, 14, 21, 30, 45, 60, 90, 120, 180, 270, 365, 500, 730, 1000]

# Pasajes católicos para el momento de la tentación (idea en palabras propias + referencia;
# el texto se lee en tu Biblia o con el enlace a la Biblia oficial de la CEE)
VERSICULOS = [
    ("1 Corintios 10,13", "Dios es fiel: no permitirá una prueba mayor que tus fuerzas y con ella te dará la salida.",
     "nuovo-testamento/lettere-paoline/corinzi-1", 10),
    ("Mateo 26,41", "Velad y orad para no caer en la tentación; el espíritu está pronto, pero la carne es débil.",
     "nuovo-testamento/vangeli/matteo", 26),
    ("Génesis 39,12", "José no se quedó a discutir con la tentación: dejó el manto y salió corriendo.",
     "antico-testamento/pentateuco/genesi", 39),
    ("Eclesiástico 2,1", "Si te acercas a servir al Señor, prepárate para la prueba; mantente firme y constante.",
     "antico-testamento/libri-sapienziali/siracide", 2),
    ("Filipenses 4,13", "Todo lo puedes en Aquel que te fortalece.",
     "nuovo-testamento/lettere-paoline/filippesi", 4),
]


# Mensajes de fortaleza (se pueden cambiar en bloqueos.json → sos → mensajes_fortaleza)
FORTALEZA = [
    "No seas débil, Erick. Sé fuerte por tu familia: por tu papá, tu mamá y tu hermano. Ellos merecen la mejor versión de ti.",
    "Erick, piensa en tu mamá. Hoy le das un motivo más para estar orgullosa de ti. Esta batalla la ganas tú.",
    "Tu papá te enseñó a ser un hombre de palabra. Cumple la que te diste a ti mismo.",
    "Tu hermano te mira como ejemplo. Dale uno del que te sientas orgulloso.",
    "Eres más fuerte que este impulso, Erick. Ya lo venciste antes y lo vas a vencer ahora.",
    "Diez minutos de impulso no valen días de culpa. Levántate, Erick: tu familia cuenta contigo.",
    "Dios no te hizo para ser esclavo de nada. Aquí mandas tú, no el impulso.",
    "Piensa en el Erick de mañana por la mañana: te va a agradecer esta decisión. Hazlo por él y por los tuyos.",
]


def _fortaleza() -> str:
    try:
        lista = _config()["sos"].get("mensajes_fortaleza") or FORTALEZA
    except Exception:
        lista = FORTALEZA
    return random.choice(lista)


def _versiculo() -> str:
    ref, idea, ruta, cap = random.choice(VERSICULOS)
    return f"{ref}: {idea}\nhttps://www.vatican.va/content/bibbia/es/{ruta}/capitolo-{cap}.index.html"


FRASES_SOS_EXACTAS = ["sos", "auxilio", "tentacion", "modo sos"]
FRASES_SOS = ["necesito ayuda ya", "ayudame ya", "estoy tentado", "me siento tentado", "tengo una tentacion",
              "ganas de ver porno", "quiero ver porno", "ganas de recaer", "estoy a punto de recaer", "voy a recaer"]
FRASES_RECAIDA = ["recai", "tuve una recaida", "volvi a caer", "cai otra vez", "reinicia el contador",
                  "reiniciar contador"]
FRASES_CONTADOR = ["dias limpio", "dias limpios", "cuantos dias llevo", "mi contador", "mi racha limpio",
                   "como va mi contador"]
FRASES_DORMIR = ["me voy a dormir", "ya me voy a dormir", "me acuesto", "buenas noches jarvis", "a dormir"]

_notify = None
_tareas: list[asyncio.Task] = []


def set_notify(fn):
    global _notify
    _notify = fn


async def _avisar(mensaje: str, botones: list | None = None, tipo: str = "privado"):
    if _notify:
        await _notify({"tipo": tipo, "mensaje": mensaje, "botones": botones or []})


def _config() -> dict:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    return {
        "noche": cfg.get("horas_riesgo", {"activo": True, "inicio": "22:00", "fin": "05:00",
                                          "grupos": ["redes", "youtube"]}),
        "sos": cfg.get("sos", {"bloqueo_min": 30, "grupos": ["redes", "youtube"]}),
    }


def _sitios(grupos: list[str]) -> list[str]:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))["grupos"]
    return [s for g in grupos for s in cfg.get(g, {}).get("sitios", [])]


# ════════════════════════════════════════════════════════════
#  Contador de días limpio
# ════════════════════════════════════════════════════════════

def _eventos() -> list[dict]:
    return pdb.filas("SELECT * FROM limpio ORDER BY fecha")


def iniciar_contador_si_falta():
    if not pdb.fila("SELECT id FROM limpio WHERE evento IN ('inicio', 'recaida') LIMIT 1"):
        pdb.ejecutar("INSERT INTO limpio (evento, fecha) VALUES ('inicio', ?)", (pdb.ahora().isoformat(timespec="minutes"),))


def estado_contador() -> dict:
    eventos = _eventos()
    reinicios = [datetime.fromisoformat(e["fecha"]) for e in eventos if e["evento"] in ("inicio", "recaida")]
    if not reinicios:
        return {"dias": 0, "record": 0, "victorias": 0, "recaidas": 0}
    ahora = pdb.ahora()
    ultimo = reinicios[-1]
    if ultimo.tzinfo is None:
        ultimo = ultimo.replace(tzinfo=pdb.TZ)
    dias = (ahora.date() - ultimo.date()).days
    rachas = [(b.date() - a.date()).days for a, b in zip(reinicios, reinicios[1:])] + [dias]
    proximo = next((h for h in HITOS if h > dias), None)
    return {
        "dias": dias,
        "record": max(rachas),
        "victorias": sum(1 for e in eventos if e["evento"] == "victoria"),
        "recaidas": sum(1 for e in eventos if e["evento"] == "recaida"),
        "proximo_hito": proximo,
        "desde": ultimo.date().isoformat(),
    }


def contador_texto() -> str:
    e = estado_contador()
    texto = f"🌱 Llevas {e['dias']} día{'s' if e['dias'] != 1 else ''} limpio"
    if e["record"] > e["dias"]:
        texto += f" (tu récord: {e['record']})"
    texto += "."
    if e["dias"] > 0 and e["record"] == e["dias"] and e["recaidas"]:
        texto += " ¡Es tu récord!"
    if e["victorias"]:
        texto += f"\n💪 Tentaciones vencidas con SOS: {e['victorias']}."
    if e.get("proximo_hito"):
        faltan = e["proximo_hito"] - e["dias"]
        texto += f"\n🎯 Próximo hito: {e['proximo_hito']} días (faltan {faltan})."
    return texto


def registrar_recaida(nota: str = "") -> str:
    if es_prueba():
        return "🧪 Registraría la recaída y reiniciaría el contador."
    antes = estado_contador()
    pdb.ejecutar("INSERT INTO limpio (evento, fecha, nota) VALUES ('recaida', ?, ?)",
                 (pdb.ahora().isoformat(timespec="minutes"), nota))
    return (f"Gracias por contármelo, eso requiere honestidad. Una caída no borra los {antes['dias']} días que "
            "construiste ni lo que aprendiste en ellos. Hoy es el día 0 y empezamos de nuevo, sin castigarte.\n\n"
            "Si quieres, cuéntame qué pasó antes (hora, lugar, cómo te sentías). Con eso ajustamos las defensas: "
            "bloqueos, horario o el plan para esos momentos.")


def registrar_victoria():
    pdb.ejecutar("INSERT INTO limpio (evento, fecha) VALUES ('victoria', ?)", (pdb.ahora().isoformat(timespec="minutes"),))


async def revisar_hitos():
    """Cada mañana: felicita (en privado) si hoy se alcanzó un hito."""
    e = estado_contador()
    ya = pdb.ajuste("hitos_anunciados", [])
    if e["dias"] in HITOS and e["dias"] not in ya:
        pdb.guardar_ajuste("hitos_anunciados", ya + [e["dias"]])
        mensajes = {1: "Primer día completo. El primero es el que más cuesta.",
                    7: "¡Una semana entera! Tu cerebro ya empezó a recalibrarse.",
                    30: "¡Un mes! Esto ya no es suerte, es carácter.",
                    90: "¡90 días! Un hito enorme. Celébralo con algo sano que te guste."}
        await _avisar(f"🏅 ¡{e['dias']} días limpio! {mensajes.get(e['dias'], 'Sigue así, cada día cuenta.')}")


# ════════════════════════════════════════════════════════════
#  SOS
# ════════════════════════════════════════════════════════════

async def _quitar_sos_despues(minutos: int):
    await asyncio.sleep(minutos * 60)
    await asyncio.to_thread(blocker.quitar_seccion, SECCION_SOS)


async def _seguimiento_sos():
    await asyncio.sleep(10 * 60)
    await _avisar(f"⏱️ Pasaron 10 minutos. ¿Cómo vas?\n\n💪 {_fortaleza()}",
                  [[{"texto": "💪 Lo superé", "data": "sos:ok"}, {"texto": "😔 Recaí", "data": "sos:recaida"}],
                   [{"texto": "🆘 Sigo mal", "data": "sos:mal"}]])


async def sos() -> dict:
    if es_prueba():
        return {"respuesta": f"🧪 SOS: 🛑 {_fortaleza()} (bloqueo y seguimiento simulados)", "accion": None}
    pdb.ejecutar("INSERT INTO limpio (evento, fecha) VALUES ('sos', ?)", (pdb.ahora().isoformat(timespec="minutes"),))
    cfg = _config()["sos"]
    minutos = cfg.get("bloqueo_min", 30)
    bloqueado = await asyncio.to_thread(blocker.bloquear_seccion, SECCION_SOS, _sitios(cfg.get("grupos", [])))
    celular = ""
    try:
        from . import nextdns_service
        if nextdns_service.activo():
            await nextdns_service.aplicar("sos", nextdns_service.ESTRICTO, 180)
            celular = "📱 En el celular quedaron bloqueados los buscadores y las distracciones por 3 horas. "
    except Exception as e:
        print(f"❌ SOS en el celular: {e!r}")
    for coro in (_quitar_sos_despues(minutos), _seguimiento_sos()):
        _tareas.append(asyncio.create_task(coro))

    e = estado_contador()
    racha = f"Llevas {e['dias']} días. No los cambies por 10 minutos de impulso; el impulso pasa.\n\n" if e["dias"] else ""
    texto = (
        f"🛑 {_fortaleza()}\n\n"
        "Que me escribas ya es una victoria. Haz esto ahora, en orden:\n"
        "1. Levántate y cambia de lugar (otra habitación o sal a la calle).\n"
        "2. Respira: 4 segundos inhalas, 4 sostienes, 6 sueltas. Cinco veces.\n"
        "3. Agua fría en la cara, o una ducha.\n"
        "4. Escríbele o llama a alguien; no tienes que contarle por qué.\n"
        "5. Haz 20 flexiones o sentadillas: el cuerpo descarga la tensión.\n\n"
        f"{racha}"
        + (f"🔒 Activé un bloqueo extra por {minutos} minutos. " if bloqueado else "") + celular
        + "En 10 minutos te pregunto cómo vas.\n\n"
        f"📖 {_versiculo()}"
    )
    return {"respuesta": texto, "accion": None}


async def respuesta_boton_sos(opcion: str) -> str:
    if opcion == "ok":
        registrar_victoria()
        e = estado_contador()
        n = e["victorias"]
        return (f"🏆 ¡Victoria! Esa es la que cuenta. Ya {'van' if n != 1 else 'va'} {n} "
                f"tentaci{'ones vencidas' if n != 1 else 'ón vencida'}. "
                "Ahora haz algo que te llene: sal a caminar, ora un momento o habla con alguien.")
    if opcion == "recaida":
        return registrar_recaida()
    return (f"{_fortaleza()}\n\nAquí estoy. Cuéntame qué está pasando, sin filtros; te escucho.\n\n"
            "Mientras tanto: sal de la habitación, deja el celular en otro lugar y camina 15 minutos. "
            "Si esta lucha se está volviendo muy pesada o frecuente, hablar con alguien de confianza, "
            "un sacerdote o un psicólogo puede ayudarte mucho. Pedir ayuda es de valientes.")


# ════════════════════════════════════════════════════════════
#  Horas de riesgo (noche)
# ════════════════════════════════════════════════════════════

def en_horas_riesgo(momento: datetime | None = None) -> bool:
    cfg = _config()["noche"]
    if not cfg.get("activo", True):
        return False
    t = (momento or pdb.ahora()).time()
    ini, fin = dtime.fromisoformat(cfg["inicio"]), dtime.fromisoformat(cfg["fin"])
    return (t >= ini or t < fin) if ini > fin else (ini <= t < fin)


async def aplicar_noche():
    """Pone o quita el bloqueo nocturno según la hora (se llama al iniciar y en las horas de cambio)."""
    if en_horas_riesgo():
        ok = await asyncio.to_thread(blocker.bloquear_seccion, SECCION_NOCHE, _sitios(_config()["noche"]["grupos"]))
        if ok:
            print("🌙 Horas de riesgo: bloqueo nocturno activo")
    else:
        await asyncio.to_thread(blocker.quitar_seccion, SECCION_NOCHE)


async def checkin_noche():
    await _avisar("🌙 Son las 10:30. Hora de ir bajando: deja el celular cargando lejos de la cama 📵.\n"
                  "¿Te vas a dormir antes de las 11?",
                  [[{"texto": "😴 Me voy a dormir", "data": "dormir"}, {"texto": "📝 Aún tengo algo", "data": "nada"}]],
                  tipo="checkin")


def registrar_dormir() -> str:
    if es_prueba():
        return "🧪 Registraría «Dormir antes de las 11 pm»."
    from . import objetivos_service as obj
    ahora = pdb.ahora()
    o = obj.buscar("dormir")
    if not o:
        return "¡Buenas noches, Erick! Descansa 😴"
    if ahora.time() > dtime(23, 15) or ahora.time() < dtime(4, 0):
        return "Buenas noches 😴. Ya pasaron las 11, así que hoy no cuenta para el objetivo; mañana lo logramos."
    r = obj.registrar(o["id"], origen="noche")
    return f"¡Buenas noches, Erick! 😴 Registré «{o['nombre']}» ({r['progreso']['texto']}). Celular lejos de la cama."


# ════════════════════════════════════════════════════════════
#  Intenciones desde el chat
# ════════════════════════════════════════════════════════════

async def manejar(texto: str, origen: str = "pc") -> dict | None:
    t = norm(texto)
    t = re.sub(r"^(oye |hey |ok )?jarvis ", "", t).strip()
    palabras = t.split()
    if not t:
        return None
    # SOS: frase exacta corta o expresión clara de tentación
    if t in FRASES_SOS_EXACTAS or (any(_contiene(t, f) for f in FRASES_SOS) and len(palabras) <= 12):
        return await sos()
    if any(_contiene(t, f) for f in FRASES_RECAIDA) and len(palabras) <= 10:
        return {"respuesta": registrar_recaida(texto), "accion": None}
    if any(_contiene(t, f) for f in FRASES_CONTADOR) and len(palabras) <= 6:
        return {"respuesta": contador_texto(), "accion": None}
    if any(t == f or t.startswith(f + " ") for f in FRASES_DORMIR) and len(palabras) <= 6:
        return {"respuesta": registrar_dormir(), "accion": None}
    return None


async def detener():
    for t in _tareas:
        if not t.done():
            t.cancel()
