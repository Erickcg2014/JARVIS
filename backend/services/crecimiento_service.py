"""
backend/services/crecimiento_service.py — Crecimiento personal (Fase 8)

• Lectura bíblica diaria (7:30) de un catálogo católico por temas (backend/data/lecturas.json):
  tema, pasaje, versículos clave, idea central, reflexión de Claude aplicada a tu día,
  acción concreta y pregunta. Se lee en tu Biblia (Martín Nieto) o con el botón
  «📖 Leer», que abre el capítulo en la Biblia oficial de la Conferencia Episcopal
  Española (vatican.va).
• Elige según tu momento: tras un SOS o una recaída → tentación; si vienes omitiendo
  o posponiendo bloques → diligencia; si no, rota los temas sin repetir lecturas.
• Evangelio del día (referencia de evangelizo.org + enlace), frase del día y titulares
  de tecnología para los buenos días.
"""
import asyncio
import json
import random
import re
import time
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx

from . import productividad_db as pdb
from .music_service import norm

DATA = Path(__file__).resolve().parents[1] / "data"
CATALOGO = DATA / "lecturas.json"
CONFIG = DATA / "crecimiento.json"

VATICANO = "https://www.vatican.va/content/bibbia/es"
LIBROS = {   # abreviatura → (nombre, ruta en vatican.va)
    "Gn": ("Génesis", "antico-testamento/pentateuco/genesi"),
    "Ex": ("Éxodo", "antico-testamento/pentateuco/esodo"),
    "Rut": ("Rut", "antico-testamento/libri-storici/rut"),
    "1 Sam": ("1 Samuel", "antico-testamento/libri-storici/samuele-1"),
    "2 Sam": ("2 Samuel", "antico-testamento/libri-storici/samuele-2"),
    "1 Re": ("1 Reyes", "antico-testamento/libri-storici/re-1"),
    "2 Re": ("2 Reyes", "antico-testamento/libri-storici/re-2"),
    "Tob": ("Tobías", "antico-testamento/libri-storici/tobi"),
    "Jdt": ("Judit", "antico-testamento/libri-storici/giuditta"),
    "Job": ("Job", "antico-testamento/libri-sapienziali/giobbe"),
    "Sal": ("Salmos", "antico-testamento/libri-sapienziali/salmi"),
    "Prov": ("Proverbios", "antico-testamento/libri-sapienziali/proverbi"),
    "Ecl": ("Eclesiastés", "antico-testamento/libri-sapienziali/qoelet-ecclesiaste"),
    "Sab": ("Sabiduría", "antico-testamento/libri-sapienziali/sapienza"),
    "Sir": ("Eclesiástico (Sirácida)", "antico-testamento/libri-sapienziali/siracide"),
    "Is": ("Isaías", "antico-testamento/libri-profetici/isaia"),
    "Jer": ("Jeremías", "antico-testamento/libri-profetici/geremia"),
    "Ez": ("Ezequiel", "antico-testamento/libri-profetici/ezechiele"),
    "Dn": ("Daniel", "antico-testamento/libri-profetici/daniele"),
    "Jon": ("Jonás", "antico-testamento/libri-profetici/giona"),
    "Mt": ("Mateo", "nuovo-testamento/vangeli/matteo"),
    "Mc": ("Marcos", "nuovo-testamento/vangeli/marco"),
    "Lc": ("Lucas", "nuovo-testamento/vangeli/luca"),
    "Jn": ("Juan", "nuovo-testamento/vangeli/giovanni"),
    "Hch": ("Hechos", "nuovo-testamento/atti-degli-apostoli/atti-degli-apostoli"),
    "Rom": ("Romanos", "nuovo-testamento/lettere-paoline/romani"),
    "1 Cor": ("1 Corintios", "nuovo-testamento/lettere-paoline/corinzi-1"),
    "2 Cor": ("2 Corintios", "nuovo-testamento/lettere-paoline/corinzi-2"),
    "Gál": ("Gálatas", "nuovo-testamento/lettere-paoline/galati"),
    "Ef": ("Efesios", "nuovo-testamento/lettere-paoline/efesini"),
    "Flp": ("Filipenses", "nuovo-testamento/lettere-paoline/filippesi"),
    "Col": ("Colosenses", "nuovo-testamento/lettere-paoline/colossesi"),
    "1 Tes": ("1 Tesalonicenses", "nuovo-testamento/lettere-paoline/tessalonicesi-1"),
    "2 Tes": ("2 Tesalonicenses", "nuovo-testamento/lettere-paoline/tessalonicesi-2"),
    "1 Tim": ("1 Timoteo", "nuovo-testamento/lettere-paoline/timoteo-1"),
    "2 Tim": ("2 Timoteo", "nuovo-testamento/lettere-paoline/timoteo-2"),
    "Tit": ("Tito", "nuovo-testamento/lettere-paoline/tito"),
    "Heb": ("Hebreos", "nuovo-testamento/lettere-paoline/ebrei"),
    "Sant": ("Santiago", "nuovo-testamento/altre-lettere/giacomo"),
    "1 Pe": ("1 Pedro", "nuovo-testamento/altre-lettere/pietro-1"),
    "2 Pe": ("2 Pedro", "nuovo-testamento/altre-lettere/pietro-2"),
    "1 Jn": ("1 Juan", "nuovo-testamento/altre-lettere/giovanni-1"),
    "Ap": ("Apocalipsis", "nuovo-testamento/apocalisse/apocalisse"),
}
# Para el Evangelio del día: nombre completo → abreviatura
NOMBRE_A_ABREV = {norm(n): a for a, (n, _) in LIBROS.items()}
NOMBRE_A_ABREV.update({"san mateo": "Mt", "san marcos": "Mc", "san lucas": "Lc", "san juan": "Jn"})

# Orden en que rotan los temas (tentación y diligencia aparecen más seguido)
ROTACION = ["diligencia", "tentacion", "valores", "emociones", "parabolas", "disciplina",
            "diligencia", "valores", "transformacion", "tentacion", "fe", "emociones"]

# Respaldo si la IA no está disponible
ACCION_TEMA = {
    "tentacion": ("Identifica tu momento de mayor riesgo de hoy y decide desde ya qué harás en su lugar.",
                  "¿Qué situación me pone más cerca de caer, y cómo puedo alejarme de ella?"),
    "diligencia": ("Empieza hoy lo que vienes aplazando, aunque sean solo 10 minutos.",
                   "¿Qué estoy enterrando por miedo o comodidad, como el siervo del talento?"),
    "emociones": ("Antes de reaccionar hoy, respira tres veces y responde con calma.",
                  "¿Qué emoción me está gobernando últimamente y qué necesito entregarle a Dios?"),
    "valores": ("Haz hoy un acto concreto de servicio por alguien de tu casa sin que te lo pidan.",
                "¿A quién estoy pasando de largo, como el sacerdote y el levita?"),
    "parabolas": ("Elige una enseñanza de este pasaje y ponla en práctica antes de que termine el día.",
                  "¿En qué tipo de terreno está cayendo hoy la Palabra en mi corazón?"),
    "transformacion": ("Da hoy un paso concreto para reparar o cambiar algo que sabes que debes cambiar.",
                       "¿Qué parte de mi vida le estoy pidiendo a Dios que transforme?"),
    "fe": ("Entrégale a Dios en una oración corta la preocupación que más te pesa hoy.",
           "¿En qué estoy confiando más en mis fuerzas que en Dios?"),
    "disciplina": ("Cumple hoy tu horario como lo planeaste, empezando por el primer bloque.",
                   "¿Qué disciplina pequeña me acercaría más a la persona que quiero ser?"),
}

PALABRAS_TEMA = {
    "emociones": ["ira", "enojo", "enojado", "rabia", "furia", "ansiedad", "ansioso", "angustia", "estres",
                  "triste", "tristeza", "deprimido", "miedo", "preocupado", "preocupacion", "emociones", "calma"],
    "diligencia": ["pereza", "perezoso", "flojera", "procrastinar", "procrastinacion", "postergar", "aplazar",
                   "desmotivado", "ganas", "constancia", "tiempo", "trabajo"],
    "tentacion": ["tentacion", "tentado", "pureza", "lujuria", "porno", "recaida", "caer", "castidad"],
    "valores": ["perdon", "perdonar", "empatia", "compasion", "servicio", "servir", "humildad", "gratitud",
                "generosidad", "caridad", "amor", "projimo", "juzgar", "misericordia", "valores", "ayudar"],
    "fe": ["fe", "confianza", "confiar", "esperanza", "duda", "dudas"],
    "disciplina": ["disciplina", "dominio", "templanza", "sobriedad", "autocontrol", "habitos"],
    "transformacion": ["cambiar", "cambio", "conversion", "empezar de nuevo", "transformacion"],
    "parabolas": ["parabola", "parabolas", "enseñanza", "ensenanza"],
}


# ════════════════════════════════════════════════════════════
#  Catálogo y base de datos
# ════════════════════════════════════════════════════════════

def init():
    with pdb.db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS lecturas_dia (
            fecha       TEXT PRIMARY KEY,
            lectura_id  TEXT NOT NULL,
            motivo      TEXT DEFAULT '',
            reflexion   TEXT DEFAULT '',
            evangelio   TEXT DEFAULT '',
            leida       INTEGER DEFAULT 0,
            creado      TEXT
        );
        CREATE TABLE IF NOT EXISTS lecturas_favoritas (
            lectura_id  TEXT PRIMARY KEY,
            creado      TEXT
        );
        """)


_cache_catalogo: dict | None = None


def catalogo() -> dict:
    global _cache_catalogo
    if _cache_catalogo is None:
        _cache_catalogo = json.loads(CATALOGO.read_text(encoding="utf-8"))
    return _cache_catalogo


def lectura(lectura_id: str) -> dict | None:
    return next((l for l in catalogo()["lecturas"] if l["id"] == lectura_id), None)


def referencia(l: dict) -> str:
    return f"{l['libro']} {l['cap']},{l['versos']}"


def referencia_larga(l: dict) -> str:
    nombre = LIBROS.get(l["libro"], (l["libro"], ""))[0]
    return f"{nombre} {l['cap']},{l['versos']}"


def url_vaticano(libro: str, cap: int) -> str | None:
    ruta = LIBROS.get(libro, (None, None))[1]
    return f"{VATICANO}/{ruta}/capitolo-{cap}.index.html" if ruta else None


def enriquecer(l: dict) -> dict:
    tema = catalogo()["temas"][l["tema"]]
    return {**l, "referencia": referencia(l), "referencia_larga": referencia_larga(l),
            "url": url_vaticano(l["libro"], l["cap"]), "tema_nombre": tema["nombre"], "tema_icono": tema["icono"],
            "favorita": bool(pdb.fila("SELECT 1 FROM lecturas_favoritas WHERE lectura_id = ?", (l["id"],)))}


# ════════════════════════════════════════════════════════════
#  Elección de la lectura
# ════════════════════════════════════════════════════════════

def _usadas_recientes(dias: int = 120) -> dict[str, str]:
    desde = (pdb.hoy() - timedelta(days=dias)).isoformat()
    return {r["lectura_id"]: r["fecha"] for r in
            pdb.filas("SELECT lectura_id, fecha FROM lecturas_dia WHERE fecha >= ?", (desde,))}


def _tema_por_contexto() -> tuple[str | None, str]:
    """¿Pasó algo en las últimas 24 h que pida un tema concreto?"""
    desde = (pdb.ahora() - timedelta(hours=24)).isoformat(timespec="minutes")
    ev = pdb.filas("SELECT evento FROM limpio WHERE fecha >= ? AND evento IN ('sos', 'recaida')", (desde,))
    if ev:
        return "tentacion", "porque ayer fue un día de lucha"
    ayer = (pdb.hoy() - timedelta(days=1)).isoformat()
    try:
        bloques = pdb.filas("SELECT estado, motivo, posposiciones FROM bloques_dia WHERE fecha = ?", (ayer,))
    except Exception:
        bloques = []
    flojos = sum(1 for b in bloques if b["estado"] == "omitido" and b["motivo"] in ("cansancio", "distraccion"))
    pospuestos = sum(b["posposiciones"] for b in bloques)
    if flojos >= 1 or pospuestos >= 2:
        return "diligencia", "para retomar el ritmo después de ayer"
    return None, ""


def elegir(tema: str | None = None, excluir: set[str] | None = None) -> tuple[dict, str]:
    motivo = ""
    if not tema:
        tema, motivo = _tema_por_contexto()
    if not tema:
        tema = ROTACION[pdb.hoy().toordinal() % len(ROTACION)]
    usadas = _usadas_recientes()
    excluir = excluir or set()
    candidatas = [l for l in catalogo()["lecturas"] if l["tema"] == tema and l["id"] not in excluir]
    if not candidatas:
        candidatas = [l for l in catalogo()["lecturas"] if l["id"] not in excluir]
    nunca = [l for l in candidatas if l["id"] not in usadas]
    if nunca:
        elegida = random.Random(pdb.hoy().toordinal()).choice(nunca)
    else:
        elegida = min(candidatas, key=lambda l: usadas.get(l["id"], ""))
    return elegida, motivo


def tema_desde_texto(texto: str) -> str | None:
    return _detectar(texto)[0]


def _detectar(texto: str) -> tuple[str | None, str | None]:
    """→ (tema, palabra que lo activó)"""
    t = norm(texto)
    for tema, palabras in PALABRAS_TEMA.items():
        for p in palabras:
            if re.search(rf"\b{re.escape(norm(p))}\b", t):
                return tema, norm(p)
    return None, None


# Raíces para encontrar el pasaje que habla justo de lo que pidió
RAICES = {"ira": ["ira", "enoj", "enojo"], "enojo": ["ira", "enoj"], "rabia": ["ira", "enoj"], "furia": ["ira", "enoj"],
          "ansiedad": ["angust", "preocup", "inquiet"], "ansioso": ["angust", "preocup", "inquiet"],
          "angustia": ["angust", "preocup"], "estres": ["angust", "preocup", "inquiet"],
          "preocupado": ["preocup", "angust"], "preocupacion": ["preocup", "angust"],
          "triste": ["trist", "acongoj", "desanim"], "tristeza": ["trist", "acongoj", "desanim"],
          "deprimido": ["desanim", "trist", "agotad"], "miedo": ["miedo", "teme", "turbe"],
          "pereza": ["perez", "aplaz", "enterr"], "perezoso": ["perez"], "flojera": ["perez"],
          "procrastinar": ["aplaz", "despues", "tiempo"], "procrastinacion": ["aplaz", "despues", "tiempo"],
          "postergar": ["aplaz", "postergac"], "aplazar": ["aplaz"],
          "perdon": ["perdon"], "perdonar": ["perdon"], "gratitud": ["gracias", "gratitud"],
          "humildad": ["humild"], "servicio": ["servi"], "servir": ["servi"], "juzgar": ["juz", "viga"],
          "generosidad": ["generos", "ofrenda", "limosna"], "compasion": ["compasi", "misericord"],
          "empatia": ["compasi", "prójimo", "projimo"]}


def _mejor_para(tema: str, palabra: str | None) -> dict | None:
    raices = RAICES.get(palabra or "", [])
    if not raices:
        return None
    puntajes = []
    for l in catalogo()["lecturas"]:
        if l["tema"] != tema:
            continue
        texto = norm(l["titulo"] + " " + l["idea"])
        p = sum(1 for r in raices if re.search(rf"\b{re.escape(norm(r))}", texto))
        if p:
            puntajes.append((p, l))
    if not puntajes:
        return None
    mejor = max(p for p, _ in puntajes)
    return random.choice([l for p, l in puntajes if p == mejor])


# ════════════════════════════════════════════════════════════
#  Evangelio del día
# ════════════════════════════════════════════════════════════

def _abreviar(nombre_libro: str) -> str | None:
    n = norm(nombre_libro)
    if n in NOMBRE_A_ABREV:
        return NOMBRE_A_ABREV[n]
    for nombre, abrev in NOMBRE_A_ABREV.items():
        if nombre and (nombre in n or n in nombre):
            return abrev
    return None


def parsear_referencia(texto: str) -> dict | None:
    """'Lucas 21,1-4.' o 'San Lucas 21, 1-4' → {libro, cap, versos, url}"""
    limpio = re.sub(r"<[^>]+>", "", texto or "").strip().rstrip(".")
    m = re.match(r"^\s*(.+?)\s+(\d+)\s*[,:]\s*([\d\-–.,\sab]+)$", limpio)
    if not m:
        return None
    abrev = _abreviar(m.group(1))
    if not abrev:
        return None
    cap = int(m.group(2))
    return {"texto": limpio, "libro": abrev, "cap": cap, "versos": m.group(3).strip(), "url": url_vaticano(abrev, cap)}


async def evangelio_del_dia(fecha: date | None = None) -> dict | None:
    fecha = fecha or pdb.hoy()
    url = ("https://feed.evangelizo.org/v2/reader.php"
           f"?date={fecha.strftime('%Y%m%d')}&type=reading_lt&content=GSP&lang=SP")
    try:
        async with httpx.AsyncClient(timeout=12, follow_redirects=True) as c:
            r = await c.get(url)
            r.raise_for_status()
        ref = parsear_referencia(r.text)
        if ref:
            return ref
        print(f"⚠️ Evangelio del día: no entendí la referencia «{r.text[:60]}»")
    except Exception as e:
        print(f"⚠️ Evangelio del día no disponible: {e}")
    return None


# ════════════════════════════════════════════════════════════
#  Lectura del día
# ════════════════════════════════════════════════════════════

REFLEXION_MAX_SEG = 10
EVANGELIO_MAX_SEG = 6


async def _con_limite(coro, segundos: float, por_defecto):
    try:
        return await asyncio.wait_for(coro, segundos)
    except asyncio.TimeoutError:
        print(f"⏱️ Lectura: una parte tardó más de {segundos} s y se omitió")
        return por_defecto
    except Exception as e:
        print(f"⚠️ Lectura: {e!r}")
        return por_defecto


async def _valor(v):
    return v


async def evangelio_guardado_o_nuevo() -> dict | None:
    """Evangelio de hoy; si la lectura se guardó sin él (internet lento), lo vuelve a intentar."""
    d = await hoy()
    if d.get("evangelio"):
        return d["evangelio"]
    ev = await _con_limite(evangelio_del_dia(), EVANGELIO_MAX_SEG, None)
    if ev:
        pdb.ejecutar("UPDATE lecturas_dia SET evangelio = ? WHERE fecha = ?",
                     (json.dumps(ev, ensure_ascii=False), pdb.hoy().isoformat()))
    return ev


async def precalentar():
    """Deja lista la lectura de hoy al encender (si ya pasaron las 5 a. m.), para que pedirla sea instantáneo."""
    if pdb.ahora().hour >= 5 and not _registro(pdb.hoy()):
        await hoy()
        print("📖 Lectura de hoy preparada")


def _registro(fecha: date) -> dict | None:
    return pdb.fila("SELECT * FROM lecturas_dia WHERE fecha = ?", (fecha.isoformat(),))


async def _reflexion(l: dict, motivo: str) -> str:
    try:
        from .ai_service import reflexion_lectura
        from . import objetivos_service as obj
        prios = ", ".join(p["sugerencia"] for p in obj.prioridades_hoy(limite=3))
        texto = await reflexion_lectura(enriquecer(l), motivo, prios)
        if texto:
            return texto
    except Exception as e:
        print(f"⚠️ Reflexión sin IA: {e}")
    accion, pregunta = ACCION_TEMA[l["tema"]]
    return f"🎯 Acción de hoy: {accion}\n❓ Para pensar: {pregunta}"


async def hoy(forzar_nueva: bool = False, tema: str | None = None) -> dict:
    """Lectura del día (se calcula una vez y queda guardada)."""
    fecha = pdb.hoy()
    reg = _registro(fecha)
    if reg and not forzar_nueva:
        return _armar(reg)

    excluir = {reg["lectura_id"]} if reg else set()
    l, motivo = elegir(tema, excluir)
    ev_guardado = json.loads(reg["evangelio"]) if reg and reg["evangelio"] else None
    # La reflexión (Claude) y el Evangelio (internet) se piden a la vez y con tiempo máximo:
    # si alguno tarda, la lectura sale igual y con lo que haya.
    reflexion, ev = await asyncio.gather(
        _con_limite(_reflexion(l, motivo), REFLEXION_MAX_SEG, None),
        _con_limite(evangelio_del_dia(fecha), EVANGELIO_MAX_SEG, None) if not ev_guardado else _valor(ev_guardado))
    if not reflexion:
        accion, pregunta = ACCION_TEMA[l["tema"]]
        reflexion = f"🎯 Acción de hoy: {accion}\n❓ Para pensar: {pregunta}"
    pdb.ejecutar(
        "INSERT INTO lecturas_dia (fecha, lectura_id, motivo, reflexion, evangelio, leida, creado) "
        "VALUES (?,?,?,?,?,0,?) ON CONFLICT(fecha) DO UPDATE SET lectura_id = excluded.lectura_id, "
        "motivo = excluded.motivo, reflexion = excluded.reflexion, evangelio = excluded.evangelio, leida = 0",
        (fecha.isoformat(), l["id"], motivo, reflexion, json.dumps(ev, ensure_ascii=False) if ev else "",
         pdb.ahora().isoformat(timespec="seconds")))
    return _armar(_registro(fecha))


def _armar(reg: dict) -> dict:
    l = lectura(reg["lectura_id"]) or catalogo()["lecturas"][0]
    return {"fecha": reg["fecha"], "lectura": enriquecer(l), "motivo": reg["motivo"],
            "reflexion": reg["reflexion"], "evangelio": json.loads(reg["evangelio"]) if reg["evangelio"] else None,
            "leida": bool(reg["leida"])}


def mensaje(d: dict) -> str:
    l = d["lectura"]
    partes = [f"📖 Lectura de hoy · {l['tema_icono']} {l['tema_nombre']}" + (f" ({d['motivo']})" if d["motivo"] else ""),
              f"{l['titulo']}\n{l['referencia_larga']}",
              f"Versículos clave: {', '.join(l['clave'])}",
              l["idea"],
              d["reflexion"]]
    if d.get("evangelio"):
        partes.append(f"✝️ Evangelio del día: {d['evangelio']['texto']}")
    partes.append("Léela en tu Biblia o con el botón «📖 Leer».")
    return "\n\n".join(p for p in partes if p)


def botones(d: dict) -> list:
    filas = []
    if d["lectura"].get("url"):
        filas.append([{"texto": "📖 Leer el pasaje", "url": d["lectura"]["url"]}])
    if d.get("evangelio") and d["evangelio"].get("url"):
        filas.append([{"texto": "✝️ Evangelio del día", "url": d["evangelio"]["url"]}])
    filas.append([{"texto": "✅ La leí", "data": "lec:leida"}, {"texto": "⭐ Favorita", "data": "lec:fav"},
                  {"texto": "🔄 Otra", "data": "lec:otra"}])
    return filas


def marcar_leida() -> str:
    fecha = pdb.hoy()
    reg = _registro(fecha)
    if not reg:
        return "Aún no hay lectura de hoy."
    if reg["leida"]:
        return "Ya la habías marcado como leída hoy 🙏"
    pdb.ejecutar("UPDATE lecturas_dia SET leida = 1 WHERE fecha = ?", (fecha.isoformat(),))
    try:
        from . import objetivos_service as obj
        o = obj.buscar("lectura biblica")
        if o:
            r = obj.registrar(o["id"], origen="lectura")
            return f"🙏 ¡Bien! Lectura registrada en «{o['nombre']}» ({r['progreso']['texto']})."
    except Exception as e:
        print(f"⚠️ No pude registrar la lectura en el objetivo: {e}")
    return "🙏 Lectura marcada como leída."


def alternar_favorita(lectura_id: str | None = None) -> str:
    if not lectura_id:
        reg = _registro(pdb.hoy())
        if not reg:
            return "Aún no hay lectura de hoy."
        lectura_id = reg["lectura_id"]
    if pdb.fila("SELECT 1 FROM lecturas_favoritas WHERE lectura_id = ?", (lectura_id,)):
        pdb.ejecutar("DELETE FROM lecturas_favoritas WHERE lectura_id = ?", (lectura_id,))
        return "Quitada de favoritas."
    pdb.ejecutar("INSERT INTO lecturas_favoritas (lectura_id, creado) VALUES (?, ?)",
                 (lectura_id, pdb.ahora().isoformat(timespec="seconds")))
    return "⭐ Guardada en tus favoritas."


async def sugerir(tema_o_texto: str | None = None) -> dict:
    """Una lectura para un momento concreto (no reemplaza la del día)."""
    if tema_o_texto in catalogo()["temas"]:
        tema, palabra = tema_o_texto, None
    else:
        tema, palabra = _detectar(tema_o_texto or "")
    l = _mejor_para(tema, palabra) if tema else None
    if not l:
        l, _ = elegir(tema or "fe")
    return enriquecer(l)


def historial(dias: int = 60) -> list[dict]:
    desde = (pdb.hoy() - timedelta(days=dias)).isoformat()
    out = []
    for r in pdb.filas("SELECT fecha, lectura_id, leida FROM lecturas_dia WHERE fecha >= ? ORDER BY fecha DESC", (desde,)):
        l = lectura(r["lectura_id"])
        if l:
            out.append({"fecha": r["fecha"], "leida": bool(r["leida"]), **enriquecer(l)})
    return out


def favoritas() -> list[dict]:
    return [enriquecer(l) for r in pdb.filas("SELECT lectura_id FROM lecturas_favoritas ORDER BY creado DESC")
            if (l := lectura(r["lectura_id"]))]


# ════════════════════════════════════════════════════════════
#  Frase del día y noticias
# ════════════════════════════════════════════════════════════

def _config() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {"frases": [], "noticias": {"feeds": [], "cantidad": 3}}


def frase_del_dia() -> str:
    frases = _config().get("frases", [])
    if not frases:
        return ""
    f = frases[pdb.hoy().toordinal() % len(frases)]
    return f"💬 «{f['texto']}» — {f['autor']}"


_cache_noticias: dict = {"ts": 0, "items": []}


def _parsear_feed(xml: str, fuente: str) -> list[dict]:
    items = []
    raiz = ET.fromstring(xml)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for it in raiz.iter("item"):                       # RSS
        titulo = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        fecha = it.findtext("pubDate") or ""
        try:
            ts = parsedate_to_datetime(fecha).timestamp()
        except Exception:
            ts = 0
        if titulo:
            items.append({"titulo": titulo, "link": link, "fuente": fuente, "ts": ts})
    for it in raiz.findall("a:entry", ns):              # Atom
        titulo = (it.findtext("a:title", default="", namespaces=ns) or "").strip()
        enlace = it.find("a:link", ns)
        link = enlace.get("href", "") if enlace is not None else ""
        if titulo:
            items.append({"titulo": titulo, "link": link, "fuente": fuente, "ts": 0})
    return items


async def noticias() -> list[dict]:
    if time.time() - _cache_noticias["ts"] < 3600 and _cache_noticias["items"]:
        return _cache_noticias["items"]
    cfg = _config().get("noticias", {})
    feeds = cfg.get("feeds", [])
    cantidad = cfg.get("cantidad", 3)

    async def traer(f):
        try:
            async with httpx.AsyncClient(timeout=10, follow_redirects=True,
                                         headers={"User-Agent": "Mozilla/5.0 Jarvis"}) as c:
                r = await c.get(f["url"])
                r.raise_for_status()
            return _parsear_feed(r.text, f["nombre"])[:6]
        except Exception as e:
            print(f"⚠️ Noticias de {f['nombre']} no disponibles: {e}")
            return []

    grupos = await asyncio.gather(*(traer(f) for f in feeds))
    # Intercala fuentes para no traer 3 titulares del mismo sitio
    elegidas, i = [], 0
    while len(elegidas) < cantidad and any(i < len(g) for g in grupos):
        for g in grupos:
            if i < len(g) and len(elegidas) < cantidad:
                elegidas.append(g[i])
        i += 1
    _cache_noticias.update(ts=time.time(), items=elegidas)
    return elegidas


async def bloque_buenos_dias() -> str:
    partes = []
    frase = frase_del_dia()
    if frase:
        partes.append(frase)
    news = await noticias()
    if news:
        partes.append("📰 Tecnología hoy:\n" + "\n".join(f"  • {n['titulo']} ({n['fuente']})" for n in news))
    return "\n\n".join(partes)


# ════════════════════════════════════════════════════════════
#  Intenciones desde el chat
# ════════════════════════════════════════════════════════════

FRASES_HOY = ["lectura de hoy", "la lectura de hoy", "lectura del dia", "lectura biblica de hoy", "dame la lectura",
              "lectura de la biblia de hoy"]
FRASES_EVANGELIO = ["evangelio de hoy", "evangelio del dia"]


async def manejar(texto: str, origen: str = "pc") -> dict | None:
    t = norm(texto)
    t = re.sub(r"^(oye |hey |ok )?jarvis ", "", t).strip()
    if len(t.split()) > 9:
        return None
    if any(f in t for f in FRASES_EVANGELIO) or t in ("evangelio", "el evangelio"):
        ev = await evangelio_guardado_o_nuevo()
        if not ev:
            return {"respuesta": "No pude consultar el Evangelio de hoy. Intenta más tarde.", "accion": None}
        return {"respuesta": f"✝️ Evangelio del día: {ev['texto']}. Léelo en tu Biblia o con el botón.",
                "accion": {"tipo": "botones", "botones": [[{"texto": "✝️ Leer el Evangelio", "url": ev["url"]}]]}}
    if any(f in t for f in FRASES_HOY) or t in ("lectura", "la lectura", "lectura biblica", "versiculo"):
        d = await hoy()
        return {"respuesta": mensaje(d), "accion": {"tipo": "botones", "botones": botones(d)}}
    m = re.search(r"(?:lectura|pasaje|cita|versiculo)s? (?:sobre|para|de|contra) (.+)", t)
    if m:
        l = await sugerir(m.group(1))
        return {"respuesta": f"{l['tema_icono']} {l['titulo']} — {l['referencia_larga']}\n\n{l['idea']}\n\n"
                             f"Versículos clave: {', '.join(l['clave'])}",
                "accion": {"tipo": "botones", "botones": [[{"texto": "📖 Leer el pasaje", "url": l["url"]}]]}}
    return None