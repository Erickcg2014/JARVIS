"""Agenda del señor: recordatorios, tareas, actividades y eventos (diciembre 2026).

                 ¿Bloque de tiempo?           ¿Cuándo avisa?                              ¿Se pregunta en la noche?
  Recordatorio   No                           a su hora; sin hora: 8:00 a. m. y 2:00 p. m.  No
  Tarea          No                           a su hora; sin hora: 8:00 a. m. y 2:00 p. m.  Sí (9:02 p. m.)
  Actividad      Sí (su duración)             como cualquier bloque                       Sí (9:02 p. m.)
  Evento         Sí, fijo (corre lo que había) como cualquier bloque                       No

· Sin hora: Jarvis pregunta «¿Desea que lo registre a una hora específica?». Si en 10 min no responde, vuelve a
  preguntar; 10 min después lo deja «durante el día» (recordatorio/tarea), busca él el espacio (actividad) o lo deja
  como recordatorio del día (evento sin hora).
· Evento sin hora de fin: se crea de 1 h y se pregunta cuánto dura (si no responde, queda de 1 h).
· Actividad sin duración: se pregunta (1 h por defecto). Si es de trabajo (proyectos, caracterizaciones…), va en las
  franjas de trabajo; si es personal y cae en horas de trabajo, se pregunta antes de reemplazar esas franjas.
· Se repite («cada mes el 5», «todos los lunes», «todos los días») solo si se dice; por defecto no.
· Lo que no se marca «Listo» sigue saliendo en la lista de los días siguientes (con «🗑️ Ya no» para quitarlo).
· En la noche: «¿Hizo…?» para tareas y actividades de hoy; si no → mañana, otro día o ya no va.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from datetime import date, datetime, timedelta

from . import productividad_db as pdb

ESQUEMA = """
CREATE TABLE IF NOT EXISTS agenda (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo TEXT NOT NULL,                 -- recordatorio | tarea | actividad | evento
    texto TEXT NOT NULL,
    fecha TEXT,
    hora TEXT,                          -- HH:MM o NULL (durante el día)
    minutos INTEGER,
    estado TEXT NOT NULL DEFAULT 'pendiente',
        -- esperando_hora | esperando_duracion | esperando_confirmacion | esperando_fecha
        -- pendiente | programado | hecho | descartado | reprogramado | plantilla
    repetir TEXT DEFAULT '',            -- '' | diario | semanal:0,3 | mensual:5
    plantilla_id INTEGER,
    trabajo INTEGER DEFAULT 0,
    avisado INTEGER DEFAULT 0,
    preguntas INTEGER DEFAULT 0,
    pregunta_ts TEXT,
    bloques TEXT DEFAULT '[]',          -- ids de bloques_dia (actividad / evento)
    propuesta TEXT DEFAULT '',          -- {"hora":…} de la pregunta «¿reemplazo el trabajo?»
    creado TEXT,
    hecho_ts TEXT
);
"""

ESPERA_MIN = 10                 # minutos entre la pregunta y el recordatorio de la pregunta
VIGENCIA_RESPUESTA_MIN = 25     # una respuesta corta («a las 10») se toma para la última pregunta de estos minutos
FIN_TARDE = "19:30"
DIAS = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
DIAS_TXT = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
EMOJI = {"recordatorio": "🔔", "tarea": "📝", "actividad": "⏱️", "evento": "📅"}
TRABAJO_PAL = re.compile(r"\b(?:trabajo|caracterizaci\w*|bases? de datos|informe|gba|cliente|codigo|deploy|"
                         r"solidaria|datasolidariahub|sprint|backlog|pull request|despliegue)\b")


VENCE_DIAS = 7                  # una tarea sin fecha de vencimiento vence a los 7 días


def init():
    with pdb.db() as con:
        con.executescript(ESQUEMA)
    try:
        pdb.ejecutar("ALTER TABLE agenda ADD COLUMN vence TEXT")      # fecha de vencimiento (tareas)
    except Exception:
        pass


# ════════════════════════════════════════════════════════════
#  Texto: fecha, hora, duración, repetición
# ════════════════════════════════════════════════════════════

def _n(s: str) -> str:
    """Minúsculas sin tildes, con la MISMA longitud que el original (para recortar el texto original)."""
    out = []
    for ch in s:
        c = unicodedata.normalize("NFD", ch)
        c = "".join(x for x in c if unicodedata.category(x) != "Mn") or ch
        out.append(c[0].lower() if c else ch.lower())
    return "".join(out)


def _h12(hhmm: str) -> str:
    from .planificador import h12
    return h12(hhmm)


def _m(h: str) -> int:
    return int(h[:2]) * 60 + int(h[3:5])


def _hh(t: int) -> str:
    return f"{t // 60:02d}:{t % 60:02d}"


def _cuando(d: date) -> str:
    hoy = pdb.hoy()
    if d == hoy:
        return "hoy"
    if d == hoy + timedelta(days=1):
        return "mañana"
    if 0 < (d - hoy).days < 7:
        return f"el {DIAS_TXT[d.weekday()]}"
    return f"el {DIAS_TXT[d.weekday()]} {d.day} de {MESES[d.month - 1]}"


_RX_FECHA = [
    (r"\bpasado manana\b", lambda m, h: h + timedelta(days=2)),
    (r"\bmanana\b(?! (?:en la|por la|de la))(?<!de la manana)(?<!en la manana)(?<!por la manana)",
     lambda m, h: h + timedelta(days=1)),
    (r"\bhoy\b|\besta (?:tarde|noche|manana)\b", lambda m, h: h),
    (r"\ben (\d{1,2}) dias?\b", lambda m, h: h + timedelta(days=int(m.group(1)))),
    (r"\b(?:el |este |el proximo |el otro )?(lunes|martes|miercoles|jueves|viernes|sabado|domingo)\b",
     lambda m, h: h + timedelta(days=((DIAS.index(m.group(1)) - h.weekday()) % 7) or 7)),
    (r"\bel (?:dia )?(\d{1,2}) de (" + "|".join(MESES) + r")\b",
     lambda m, h: _dia_mes(int(m.group(1)), MESES.index(m.group(2)) + 1, h)),
    (r"\bel (?:dia )?(\d{1,2})\b(?! de cada)(?! (?:horas?|minutos?|min|bases|personas))",
     lambda m, h: _dia_mes(int(m.group(1)), None, h)),
]


def _dia_mes(dia: int, mes: int | None, hoy: date) -> date | None:
    try:
        if mes:
            d = date(hoy.year, mes, dia)
            return d if d >= hoy else date(hoy.year + 1, mes, dia)
        d = date(hoy.year, hoy.month, dia)
        if d < hoy:
            d = date(hoy.year + (hoy.month == 12), hoy.month % 12 + 1, dia)
        return d
    except ValueError:
        return None


def buscar_fecha(t: str) -> tuple[date | None, tuple[int, int] | None]:
    hoy = pdb.hoy()
    for rx, f in _RX_FECHA:
        m = re.search(rx, t)
        if m:
            d = f(m, hoy)
            if d:
                return d, m.span()
    return None, None


_RX_HORA = re.compile(
    r"\b(?:a las|a la|para las|para la|tipo|hacia las|sobre las|como a las)\s+(\d{1,2})(?:[:.](\d{2}))?"
    r"(?:\s*(a\.?\s?m\.?|p\.?\s?m\.?|de la manana|de la tarde|de la noche|en punto))?"
    r"|\b(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?\s?m\.?|p\.?\s?m\.?)(?![a-z])"
    r"|\b(\d{1,2}):(\d{2})\b"
    r"|\b(al mediodia|a mediodia|medio dia|a la medianoche)\b")
_RX_REL = re.compile(r"\ben (\d{1,3}|una|media) (minutos?|min|horas?)\b|\ben media hora\b|\ben una hora\b")


def buscar_hora(t: str) -> tuple[str | None, tuple[int, int] | None]:
    m = _RX_REL.search(t)
    if m:
        txt = m.group(0)
        if "media hora" in txt:
            mins = 30
        elif "una hora" in txt:
            mins = 60
        else:
            n = {"una": 1, "media": 0.5}.get(m.group(1), None)
            n = float(m.group(1)) if n is None else n
            mins = int(n * (60 if m.group(2).startswith("hora") else 1))
        x = pdb.ahora() + timedelta(minutes=mins)
        return x.strftime("%H:%M"), m.span()
    m = _RX_HORA.search(t)
    if not m:
        return None, None
    if m.group(9):
        return ("12:00" if "medio" in m.group(9) else "00:00"), m.span()
    h, mi, suf = (m.group(1), m.group(2), m.group(3)) if m.group(1) else \
        ((m.group(4), m.group(5), m.group(6)) if m.group(4) else (m.group(7), m.group(8), None))
    h, mi = int(h), int(mi or 0)
    suf = re.sub(r"[\s.]", "", suf or "")
    if suf in ("pm", "delatarde", "delanoche") and h < 12:
        h += 12
    elif suf in ("am", "delamanana") and h == 12:
        h = 0
    elif not suf and 1 <= h <= 6:
        h += 12                                       # «a las 3» → 3:00 p. m.
    if not (0 <= h < 24 and 0 <= mi < 60):
        return None, None
    return f"{h:02d}:{mi:02d}", m.span()


_RX_DUR = re.compile(
    r"(?:me (?:tomara|toma|tomaria|llevara|lleva|demorare|demoro|tardare|tardo|va a tomar)|durara|dura|duracion de|"
    r"durante|por|de|unas?|unos)?\s*"
    r"(\d+(?:[.,]\d+)?|una|un|dos|tres|cuatro|cinco|seis|media)\s*(horas?|h\b|minutos?|min\b)(?:\s*y\s*media)?")
_NUM = {"una": 1, "un": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "media": 0.5}


def buscar_duracion(t: str) -> tuple[int | None, tuple[int, int] | None]:
    if re.search(r"\bmedio dia\b|\bmedia jornada\b", t) and not re.search(r"al medio dia", t):
        m = re.search(r"\bmedio dia\b|\bmedia jornada\b", t)
        return 240, m.span()
    for m in _RX_DUR.finditer(t):
        num = m.group(1)
        n = _NUM.get(num)
        n = float(num.replace(",", ".")) if n is None else n
        mins = n * (60 if m.group(2).startswith("h") else 1)
        if "y media" in m.group(0):
            mins += 30
        if 5 <= mins <= 12 * 60:
            return int(mins), m.span()
    return None, None


def buscar_repeticion(t: str, fecha: date | None) -> tuple[str, tuple[int, int] | None]:
    m = re.search(r"\b(?:todos los dias|cada dia|diariamente|a diario)\b", t)
    if m:
        return "diario", m.span()
    m = re.search(r"\b(?:cada mes|todos los meses|mensualmente)(?: el(?: dia)?)? ?(\d{1,2})?\b|"
                  r"\bel (?:dia )?(\d{1,2}) de cada mes\b", t)
    if m:
        dia = m.group(1) or m.group(2) or (str(fecha.day) if fecha else str(pdb.hoy().day))
        return f"mensual:{int(dia)}", m.span()
    m = re.search(r"\b(?:todos los|cada) ((?:(?:lunes|martes|miercoles|jueves|viernes|sabados?|domingos?)"
                  r"(?:,? y |, | )?)+)", t)
    if m:
        dias = sorted({DIAS.index(re.sub(r"s$", "", x) if x not in ("lunes", "martes", "miercoles", "jueves",
                                                                   "viernes") else x)
                       for x in re.findall(r"lunes|martes|miercoles|jueves|viernes|sabados?|domingos?", m.group(1))})
        return "semanal:" + ",".join(map(str, dias)), m.span()
    m = re.search(r"\b(?:cada semana|todas las semanas|semanalmente)\b", t)
    if m:
        return f"semanal:{(fecha or pdb.hoy()).weekday()}", m.span()
    return "", None


def _toca_hoy(rep: str, d: date) -> bool:
    if rep == "diario":
        return True
    if rep.startswith("semanal:"):
        return str(d.weekday()) in rep[8:].split(",")
    if rep.startswith("mensual:"):
        dia = int(rep[8:])
        ultimo = (date(d.year + (d.month == 12), d.month % 12 + 1, 1) - timedelta(days=1)).day
        return d.day == min(dia, ultimo)
    return False


def _rep_txt(rep: str) -> str:
    if rep == "diario":
        return "todos los días"
    if rep.startswith("semanal:"):
        return "cada " + " y ".join(DIAS_TXT[int(x)] for x in rep[8:].split(","))
    if rep.startswith("mensual:"):
        return f"cada mes el día {rep[8:]}"
    return ""


def _limpiar(original: str, quitar: list[tuple[int, int]]) -> str:
    """Quita del texto original los pedazos de fecha, hora, duración… y deja la cosa en sí."""
    chars = list(original)
    for a, z in quitar:
        for i in range(a, min(z, len(chars))):
            chars[i] = " "
    s = re.sub(r"\s+", " ", "".join(chars)).strip(" ,.;:-¿?¡!")
    s = re.sub(r"^(?:(?:que|de|del|a|al|para|el|la|los|las|en|y|me|hacer)\s+)+", "", s, flags=re.I)
    s = re.sub(r"\s+(?:a|para|el|la|de|en|y|me|que)$", "", s, flags=re.I)
    s = s.strip(" ,.;:-")
    return (s[:1].upper() + s[1:]) if s else s


# ════════════════════════════════════════════════════════════
#  Crear
# ════════════════════════════════════════════════════════════

def _fecha_por_defecto(hora: str | None) -> date:
    ahora = pdb.ahora()
    if hora:
        return ahora.date() if hora > ahora.strftime("%H:%M") else ahora.date() + timedelta(days=1)
    return ahora.date()


def _insert(**k) -> int:
    k.setdefault("creado", pdb.ahora().isoformat(timespec="seconds"))
    cols = ", ".join(k)
    return pdb.ejecutar(f"INSERT INTO agenda ({cols}) VALUES ({', '.join('?' for _ in k)})", tuple(k.values()))


def _get(aid: int) -> dict | None:
    return pdb.fila("SELECT * FROM agenda WHERE id = ?", (aid,))


def _upd(aid: int, **k):
    pdb.ejecutar(f"UPDATE agenda SET {', '.join(c + ' = ?' for c in k)} WHERE id = ?", (*k.values(), aid))


def es_trabajo(texto: str) -> bool:
    t = _n(texto)
    try:
        from .estudio_franjas import proyectos
        if any(_n(p) in t for p in proyectos()):
            return True
    except Exception:
        pass
    return bool(TRABAJO_PAL.search(t))


def crear(tipo: str, texto: str, fecha: date | None = None, hora: str | None = None, minutos: int | None = None,
          repetir: str = "", trabajo: bool | None = None, hora_fin: str | None = None,
          vence: date | None = None) -> dict:
    """Devuelve {"texto", "botones"}. Tareas: `vence` (por defecto, 7 días después de su fecha)."""
    init()
    texto = (texto or "").strip() or {"recordatorio": "Recordatorio", "tarea": "Tarea", "actividad": "Actividad",
                                       "evento": "Evento"}[tipo]
    fecha = fecha or _fecha_por_defecto(hora)
    ahora_iso = pdb.ahora().isoformat(timespec="seconds")

    if tipo in ("recordatorio", "tarea"):
        if repetir:
            pid = _insert(tipo=tipo, texto=texto, fecha=fecha.isoformat(), hora=hora, estado="plantilla",
                          repetir=repetir)
            primera = fecha
            for i in range(0, 62):
                if _toca_hoy(repetir, fecha + timedelta(days=i)):
                    primera = fecha + timedelta(days=i)
                    break
            _instancias(primera, solo=pid)
            cuando = f"a las {_h12(hora)}" if hora else "durante el día (8:00 a. m. y 2:00 p. m.)"
            return {"texto": f"{EMOJI[tipo]}🔁 Listo, señor: «{texto}» {_rep_txt(repetir)}, {cuando}. La primera vez: "
                             f"{_cuando(primera)}.", "botones": [[{"texto": "🗑️ Quitar la repetición",
                                                                   "data": f"agx:{pid}"}]]}
        v = None
        if tipo == "tarea":
            v = max(vence, fecha) if vence else fecha + timedelta(days=VENCE_DIAS)
        vtxt = f" Vence {_cuando(v)}." if v else ""
        if not hora:
            aid = _insert(tipo=tipo, texto=texto, fecha=fecha.isoformat(), estado="esperando_hora", preguntas=1,
                          pregunta_ts=ahora_iso, vence=v.isoformat() if v else None)
            return {"texto": f"{EMOJI[tipo]} Anotado: «{texto}» para {_cuando(fecha)}.{vtxt} ¿Desea que lo registre a "
                             "una hora específica? (ej. 10 p. m., 7 a. m.)",
                    "botones": [[{"texto": "🌤️ Durante el día (8:00 a. m. y 2:00 p. m.)", "data": f"agh:{aid}:dia"}]]}
        _insert(tipo=tipo, texto=texto, fecha=fecha.isoformat(), hora=hora, estado="pendiente",
                vence=v.isoformat() if v else None)
        return {"texto": f"{EMOJI[tipo]} Listo, señor: le recuerdo «{texto}» {_cuando(fecha)} a las {_h12(hora)}. "
                         f"No ocupa tiempo en su horario.{vtxt}", "botones": []}

    if tipo == "evento":
        if not hora:
            aid = _insert(tipo="evento", texto=texto, fecha=fecha.isoformat(), estado="esperando_hora", preguntas=1,
                          pregunta_ts=ahora_iso)
            return {"texto": f"📅 Anotado: «{texto}» {_cuando(fecha)}. ¿A qué hora es? (ej. «de 5 a 7», «a las 10 a. m.»)",
                    "botones": []}
        from . import horario_reglas as rg
        a = _m(hora)
        ya = pdb.fila("SELECT * FROM bloques_dia WHERE fecha = ? AND tipo = 'evento' AND hora = ? AND titulo = ? AND "
                      "estado NOT IN ('omitido', 'reemplazado')", (fecha.isoformat(), hora, texto[:80]))
        if ya:
            return {"texto": f"📅 Ya lo tenía, señor: {texto} {_cuando(fecha)} a las {_h12(hora)}.", "botones": []}
        z = _m(hora_fin) if hora_fin else a + int(minutos or 60)
        if z <= a:
            z += 720 if z + 720 > a else 0
        r = rg.insertar_evento(fecha, a, z, texto)
        if not r.get("id"):
            return {"texto": r["texto"], "botones": []}
        aid = _insert(tipo="evento", texto=texto, fecha=fecha.isoformat(), hora=hora, minutos=z - a,
                      estado="programado", bloques=json.dumps([r["id"]]))
        if hora_fin or minutos:
            return {"texto": r["texto"], "botones": []}
        _upd(aid, estado="esperando_duracion", preguntas=1, pregunta_ts=ahora_iso)
        return {"texto": r["texto"] + "\n¿Cuánto dura? Lo dejé de 1 hora.",
                "botones": [[{"texto": t, "data": f"agd:{aid}:{m}"} for t, m in
                             (("30 min", 30), ("1 h", 60), ("2 h", 120), ("3 h", 180))]]}

    # actividad
    trabajo = es_trabajo(texto) if trabajo is None else trabajo
    aid = _insert(tipo="actividad", texto=texto, fecha=fecha.isoformat(), hora=hora, minutos=minutos,
                  trabajo=int(bool(trabajo)), estado="pendiente")
    if not hora and not minutos:
        _upd(aid, estado="esperando_hora", preguntas=1, pregunta_ts=ahora_iso)
        return {"texto": f"⏱️ Anotado: «{texto}» {_cuando(fecha)}. ¿Desea que la registre a una hora específica y "
                         "cuánto le tomará? (ej. «a las 4, 2 horas»)",
                "botones": [[{"texto": t, "data": f"agd:{aid}:{m}"} for t, m in
                             (("1 h", 60), ("2 h", 120), ("3 h", 180), ("Medio día", 240))],
                            [{"texto": "🤖 Busque usted el espacio", "data": f"agh:{aid}:auto"}]]}
    if not minutos:
        _upd(aid, estado="esperando_duracion", preguntas=1, pregunta_ts=ahora_iso)
        return {"texto": f"⏱️ «{texto}» {_cuando(fecha)} a las {_h12(hora)}. ¿Cuánto le tomará?",
                "botones": [[{"texto": t, "data": f"agd:{aid}:{m}"} for t, m in
                             (("1 h", 60), ("2 h", 120), ("3 h", 180), ("Medio día", 240))]]}
    if not hora:
        _upd(aid, estado="esperando_hora", preguntas=1, pregunta_ts=ahora_iso)
        return {"texto": f"⏱️ «{texto}» {_cuando(fecha)} ({_dur(minutos)}). ¿Desea que la registre a una hora "
                         "específica? (ej. 10 a. m., 4 p. m.)",
                "botones": [[{"texto": "🤖 Busque usted el espacio", "data": f"agh:{aid}:auto"}]]}
    return programar(aid)


def _dur(m: int) -> str:
    from .planificador import duracion_txt
    return duracion_txt(int(m))


# ════════════════════════════════════════════════════════════
#  Actividades: ponerlas en el horario
# ════════════════════════════════════════════════════════════

def _franjas_libres(d: date) -> list[dict]:
    try:
        from . import estudio_franjas as fr
        return [f for f in fr._franjas(d) if f["estado"] in fr.VIVOS and f.get("franja_tipo") != "descanso"]
    except Exception:
        return []


def _hueco(d: date, minutos: int, ventanas: list[tuple[str, str]], desde: int = 0) -> int | None:
    from .tarde_familia import _hueco_en
    v = []
    for a, z in ventanas:
        a = max(_m(a), desde)
        if a < _m(z):
            v.append([_hh(a), z])
    return _hueco_en(d, minutos, v) if v else None


def programar(aid: int) -> dict:
    """Pone la actividad en el horario (o pregunta si debe reemplazar trabajo)."""
    from . import planificador as pl
    it = _get(aid)
    d = date.fromisoformat(it["fecha"])
    mins = int(it["minutos"] or 60)
    hoy_min = pl._m(pdb.ahora().strftime("%H:%M")) if d == pdb.hoy() else 0

    # De trabajo: en las franjas de trabajo de ese día
    franjas = [f for f in _franjas_libres(d) if pl._m(f["hora"]) + int(f["duracion"]) > hoy_min]
    if it["trabajo"] and franjas:
        if it["hora"]:
            franjas = [f for f in franjas if pl._m(f["hora"]) + int(f["duracion"]) > _m(it["hora"])]
        orden = sorted(franjas, key=lambda f: (f.get("franja_tipo") == "estudio", f["hora"]))
        elegidas, total = [], 0
        for f in orden:
            if total >= mins * 0.85:
                break
            elegidas.append(f)
            total += int(f["duracion"])
        if elegidas:
            return _en_franjas(aid, sorted(elegidas, key=lambda f: f["hora"]))

    # Personal (o de trabajo sin franjas ese día)
    if it["hora"]:
        a, z = _m(it["hora"]), _m(it["hora"]) + mins
        cruzan = [f for f in franjas if pl._m(f["hora"]) < z and a < pl._m(f["hora"]) + int(f["duracion"])]
        if cruzan:
            return _preguntar_reemplazo(aid, it["hora"], cruzan)
        return _agregar(aid, it["hora"])
    laboral = pl.tipo_dia(d) == "laboral"
    fin_trabajo = max([pl._m(f["hora"]) + int(f["duracion"]) for f in pl.bloques_del_dia(d)
                       if f.get("clave") in ("trabajo", "cierre_estudio") and f["estado"] not in
                       ("omitido", "reemplazado")] or [0])
    ventanas = [(_hh(max(fin_trabajo + 15, _m("16:15"))), FIN_TARDE)] if laboral else [("08:00", FIN_TARDE)]
    t = _hueco(d, mins, ventanas, hoy_min)
    if t is not None:
        return _agregar(aid, _hh(t))
    if laboral and franjas:                               # no cabe después del trabajo: ¿reemplazo franjas?
        elegidas, total = [], 0
        for f in franjas:
            if elegidas and pl._m(f["hora"]) - (pl._m(elegidas[-1]["hora"]) + int(elegidas[-1]["duracion"])) > 10:
                elegidas, total = [], 0                   # tienen que ser seguidas
            elegidas.append(f)
            total += int(f["duracion"])
            if total >= mins * 0.85:
                return _preguntar_reemplazo(aid, elegidas[0]["hora"], elegidas)
    sig = d + timedelta(days=1)
    _upd(aid, estado="esperando_fecha", preguntas=1, pregunta_ts=pdb.ahora().isoformat(timespec="seconds"))
    return {"texto": f"⏱️ {_cuando(d).capitalize()} ya no hay espacio para «{it['texto']}» ({_dur(mins)}). "
                     "¿La paso a otro día?",
            "botones": [[{"texto": f"📅 {_cuando(sig).capitalize()}", "data": f"agr:{aid}:{sig.isoformat()}"},
                         {"texto": "🗓️ Otro día", "data": f"ago:{aid}"}]]}


def _en_franjas(aid: int, franjas: list[dict]) -> dict:
    from . import estudio_franjas as fr
    it = _get(aid)
    d = date.fromisoformat(it["fecha"])
    corto = it["texto"][:40]
    for f in franjas:
        pdb.ejecutar("INSERT OR REPLACE INTO estudio_eleccion (fecha, hora, tipo, ruta_id, proyecto) VALUES (?,?,?,?,?)",
                     (f["fecha"], f["hora"], "trabajo", None, corto))
    ids = fr.asignar_rango(d, fr.semana_desde(d)[1])
    fr._sincronizar_luego(ids + [f["id"] for f in franjas])
    _upd(aid, estado="programado", bloques=json.dumps([f["id"] for f in franjas]),
         hora=franjas[0]["hora"])
    estudio = [f for f in franjas if f.get("franja_tipo") == "estudio"]
    rangos = " · ".join(f"{_h12(f['hora'])}–{_h12(fr._fin(f['hora'], f['duracion']))}" for f in franjas)
    nota = (" Usé también la franja de estudio de " + ", ".join(_h12(f["hora"]) for f in estudio) +
            "; ese estudio se repone en los próximos días.") if estudio else ""
    return {"texto": f"💼 Listo, señor: «{it['texto']}» va en sus franjas de trabajo {_cuando(d)}: {rangos}.{nota}",
            "botones": []}


def _preguntar_reemplazo(aid: int, hora: str, franjas: list[dict]) -> dict:
    it = _get(aid)
    a = max(hora, franjas[0]["hora"])
    z = _hh(_m(a) + int(it["minutos"] or 60))
    _upd(aid, estado="esperando_confirmacion", preguntas=1, pregunta_ts=pdb.ahora().isoformat(timespec="seconds"),
         propuesta=json.dumps({"hora": hora}))
    return {"texto": f"Señor, ¿desea que reemplace el bloque de trabajo de {_h12(a)} a {_h12(z)} para su actividad "
                     f"«{it['texto']}»?",
            "botones": [[{"texto": "✅ Sí, reemplácelo", "data": f"agy:{aid}"},
                         {"texto": "🕐 Busque otra hora", "data": f"agz:{aid}"}]]}


def _agregar(aid: int, hora: str) -> dict:
    from . import horario_edicion as ed
    it = _get(aid)
    d = date.fromisoformat(it["fecha"])
    r = ed.agregar(d, hora, int(it["minutos"] or 60), it["texto"], clave="extra")
    if not r.get("id"):                                    # encima de algo fijo: propone otra hora
        _upd(aid, estado="esperando_hora", preguntas=1, pregunta_ts=pdb.ahora().isoformat(timespec="seconds"))
        return {"texto": r["texto"] + " Dígame la hora y la ajusto.", "botones": []}
    pdb.ejecutar("UPDATE bloques_dia SET verificar = NULL, emoji = '⏱️' WHERE id = ?", (r["id"],))
    _upd(aid, estado="programado", hora=hora, bloques=json.dumps([r["id"]]))
    try:
        from . import estudio_franjas as fr
        fr._sincronizar_luego(fr.asignar_rango(d, fr.semana_desde(d)[1]))
    except Exception:
        pass
    return {"texto": "⏱️ " + r["texto"].removeprefix("📌 "), "botones": []}


# ════════════════════════════════════════════════════════════
#  Respuestas (botones y mensajes cortos)
# ════════════════════════════════════════════════════════════

def _esperando() -> dict | None:
    lim = (pdb.ahora() - timedelta(minutes=VIGENCIA_RESPUESTA_MIN)).isoformat(timespec="seconds")
    return pdb.fila("SELECT * FROM agenda WHERE estado LIKE 'esperando_%' AND pregunta_ts >= ? ORDER BY pregunta_ts "
                    "DESC, id DESC LIMIT 1", (lim,))


def poner_hora(aid: int, hora: str | None) -> dict:
    """hora None = durante el día (recordatorio/tarea) o «busque usted» (actividad)."""
    it = _get(aid)
    if not it:
        return {"texto": "Ya no encontré ese pendiente.", "botones": []}
    if it["tipo"] in ("recordatorio", "tarea"):
        d = date.fromisoformat(it["fecha"])
        if hora and d == pdb.hoy() and hora <= pdb.ahora().strftime("%H:%M"):
            d = d + timedelta(days=1)
        _upd(aid, hora=hora, fecha=d.isoformat(), estado="pendiente", avisado=0)
        if hora:
            return {"texto": f"{EMOJI[it['tipo']]} Listo: le recuerdo «{it['texto']}» {_cuando(d)} a las {_h12(hora)}. "
                             "No ocupa tiempo en su horario.", "botones": []}
        return {"texto": f"{EMOJI[it['tipo']]} Listo: «{it['texto']}» queda para {_cuando(d)}, durante el día "
                         f"(se lo recuerdo a las 8:00 a. m. y a las 2:00 p. m.)." + _nota_tarde(d), "botones": []}
    if it["tipo"] == "evento":
        if not hora:
            return _evento_sin_hora(aid)
        _upd(aid, estado="cancelado_interno")
        return crear("evento", it["texto"], date.fromisoformat(it["fecha"]), hora, it["minutos"])
    _upd(aid, hora=hora, estado="pendiente")
    if not it["minutos"]:
        if hora:
            _upd(aid, estado="esperando_duracion", preguntas=1, pregunta_ts=pdb.ahora().isoformat(timespec="seconds"))
            return {"texto": f"⏱️ A las {_h12(hora)}. ¿Cuánto le tomará «{it['texto']}»?",
                    "botones": [[{"texto": t, "data": f"agd:{aid}:{m}"} for t, m in
                                 (("1 h", 60), ("2 h", 120), ("3 h", 180), ("Medio día", 240))]]}
        _upd(aid, minutos=60)
    return programar(aid)


def _nota_tarde(d: date) -> str:
    if d == pdb.hoy() and pdb.ahora().strftime("%H:%M") >= "14:00":
        return " Como ya pasaron las 2:00 p. m., si no lo marca hoy, se lo recuerdo mañana a las 8:00 a. m."
    return ""


def _evento_sin_hora(aid: int) -> dict:
    it = _get(aid)
    _upd(aid, tipo="recordatorio", texto=f"Evento: {it['texto']} (sin hora)", hora=None, estado="pendiente")
    d = date.fromisoformat(it["fecha"])
    return {"texto": f"📅 Sin la hora no lo puedo poner en el horario: queda como recordatorio de {_cuando(d)} "
                     f"(8:00 a. m. y 2:00 p. m.). Cuando sepa la hora, dígamela.", "botones": []}


def poner_duracion(aid: int, minutos: int) -> dict:
    it = _get(aid)
    if not it:
        return {"texto": "Ya no encontré ese pendiente.", "botones": []}
    if it["tipo"] == "evento":
        b = json.loads(it["bloques"] or "[]")
        if b:
            from . import horario_reglas as rg
            bd = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (b[0],))
            pdb.ejecutar("UPDATE bloques_dia SET duracion = ? WHERE id = ?", (minutos, b[0]))
            c = rg.Cambios()
            c.ids.append(b[0])
            a = _m(bd["hora"])
            rg.despejar(date.fromisoformat(bd["fecha"]), a, a + minutos, b[0], f"cancelado por «{bd['titulo'][:40]}»",
                        True, c)
            rg.ordenar_dia(date.fromisoformat(bd["fecha"]), c)
            c.sync()
        _upd(aid, minutos=minutos, estado="programado")
        return {"texto": f"📅 Listo: «{it['texto']}» de {_h12(it['hora'])} a {_h12(_hh(_m(it['hora']) + minutos))}.",
                "botones": []}
    _upd(aid, minutos=minutos, estado="pendiente")
    if not it["hora"]:
        _upd(aid, estado="esperando_hora", preguntas=1, pregunta_ts=pdb.ahora().isoformat(timespec="seconds"))
        return {"texto": f"⏱️ {_dur(minutos)}. ¿A qué hora la registro? (ej. 10 a. m., 4 p. m.)",
                "botones": [[{"texto": "🤖 Busque usted el espacio", "data": f"agh:{aid}:auto"}]]}
    return programar(aid)


def marcar(aid: int, estado: str) -> str:
    it = _get(aid)
    if not it:
        return "Ya no encontré ese pendiente."
    if estado == "descartado" and it["estado"] == "plantilla":
        _upd(aid, estado="descartado")
        pdb.ejecutar("UPDATE agenda SET estado = 'descartado' WHERE plantilla_id = ? AND estado = 'pendiente'", (aid,))
        return f"🗑️ Listo: ya no le repito «{it['texto']}»."
    _upd(aid, estado=estado, hecho_ts=pdb.ahora().isoformat(timespec="seconds"))
    if estado == "hecho":
        for b in json.loads(it.get("bloques") or "[]"):
            pdb.ejecutar("UPDATE bloques_dia SET verificado = 'si', estado = CASE WHEN estado IN ('pendiente', "
                         "'iniciado', 'reprogramado') THEN 'hecho' ELSE estado END WHERE id = ? AND clave <> 'trabajo'",
                         (b,))
        return f"✅ ¡Bien, señor! «{it['texto']}» hecho."
    return f"🗑️ Listo: quité «{it['texto']}»."


def posponer(aid: int, minutos: int | None = None, fecha: date | None = None) -> dict:
    it = _get(aid)
    if not it:
        return {"texto": "Ya no encontré ese pendiente.", "botones": []}
    if it["tipo"] == "actividad":
        nuevo = _insert(tipo="actividad", texto=it["texto"], fecha=(fecha or pdb.hoy() + timedelta(days=1)).isoformat(),
                        minutos=it["minutos"], trabajo=it["trabajo"], estado="pendiente")
        _upd(aid, estado="reprogramado")
        return programar(nuevo)
    if minutos:
        x = pdb.ahora() + timedelta(minutes=minutos)
        _upd(aid, fecha=x.date().isoformat(), hora=x.strftime("%H:%M"), estado="pendiente", avisado=0)
        return {"texto": f"⏰ Se lo recuerdo a las {_h12(x.strftime('%H:%M'))}.", "botones": []}
    d = fecha or pdb.hoy() + timedelta(days=1)
    _upd(aid, fecha=d.isoformat(), estado="pendiente", avisado=0)
    if it["tipo"] == "tarea" and (not it.get("vence") or it["vence"] < d.isoformat()):
        _upd(aid, vence=d.isoformat())                    # reprogramada después del vencimiento: vence ese día
    cuando = f" a las {_h12(it['hora'])}" if it.get("hora") else ""
    return {"texto": f"📅 Listo: «{it['texto']}» pasa a {_cuando(d)}{cuando}.", "botones": []}


def boton(data: str) -> dict:
    r = _boton(data)
    return {**r, "texto": limpio(r.get("texto", ""))}


def _boton(data: str) -> dict:
    """agl:id listo · agx:id ya no · agp:id:min · agm:id mañana · agh:id:dia|auto · agd:id:min · ags/agn:id (noche)
    · agr:id:fecha · ago:id otro día · agy:id sí reemplace · agz:id otra hora."""
    init()
    p = data.split(":")
    cod, aid = p[0], int(p[1])
    if cod == "agl":
        return {"texto": marcar(aid, "hecho"), "botones": []}
    if cod == "agx":
        return {"texto": marcar(aid, "descartado"), "botones": []}
    if cod == "agp":
        return posponer(aid, minutos=int(p[2]))
    if cod == "agm":
        return posponer(aid)
    if cod == "agh":
        return poner_hora(aid, None)
    if cod == "agd":
        return poner_duracion(aid, int(p[2]))
    if cod == "ags":
        return {"texto": marcar(aid, "hecho"), "botones": []}
    if cod == "agn":
        it = _get(aid)
        d1, d2 = pdb.hoy() + timedelta(days=1), pdb.hoy() + timedelta(days=2)
        return {"texto": f"¿Para cuándo dejo «{it['texto']}»?",
                "botones": [[{"texto": f"📅 {_cuando(d1).capitalize()}", "data": f"agr:{aid}:{d1.isoformat()}"},
                             {"texto": f"📅 {_cuando(d2).capitalize()}", "data": f"agr:{aid}:{d2.isoformat()}"}],
                            [{"texto": "🗓️ Otro día", "data": f"ago:{aid}"},
                             {"texto": "🗑️ Ya no va", "data": f"agx:{aid}"}]]}
    if cod == "agr":
        return posponer(aid, fecha=date.fromisoformat(p[2]))
    if cod == "ago":
        _upd(aid, estado="esperando_fecha", preguntas=1, pregunta_ts=pdb.ahora().isoformat(timespec="seconds"))
        return {"texto": "¿Qué día? (ej. «el lunes», «el 15», «pasado mañana»)", "botones": []}
    if cod == "agy":
        it = _get(aid)
        hora = json.loads(it.get("propuesta") or "{}").get("hora") or it["hora"]
        return _agregar(aid, hora)
    if cod == "agz":
        it = _get(aid)
        _upd(aid, estado="esperando_hora", preguntas=1, pregunta_ts=pdb.ahora().isoformat(timespec="seconds"))
        return {"texto": f"¿A qué hora pongo «{it['texto']}»? (ej. 4 p. m.) O si prefiere, la paso a otro día.",
                "botones": [[{"texto": f"📅 {_cuando(pdb.hoy() + timedelta(days=1)).capitalize()}",
                              "data": f"agr:{aid}:{(date.fromisoformat(it['fecha']) + timedelta(days=1)).isoformat()}"},
                             {"texto": "🗓️ Otro día", "data": f"ago:{aid}"}]]}
    return {"texto": "No entendí ese botón.", "botones": []}


def _responder_espera(it: dict, t: str) -> dict | None:
    """Mensaje corto que responde a la última pregunta («a las 10», «2 horas», «el lunes», «durante el día»)."""
    if len(t.split()) > 9:
        return None
    est = it["estado"]
    if est == "esperando_confirmacion":
        if re.fullmatch(r"(?:si|dale|ok|okey|claro|listo|hagale|de una|reemplazalo|si reemplazalo)(?: por favor)?", t):
            return boton(f"agy:{it['id']}")
        if re.fullmatch(r"no(?: gracias)?|mejor no|otra hora", t):
            return boton(f"agz:{it['id']}")
        return None
    if est == "esperando_fecha":
        d, _ = buscar_fecha(t)
        if d and re.fullmatch(r"(?:para |el |mejor |pasala |pasalo |dejalo |dejala )*[a-z0-9 ]{1,30}", t):
            return posponer(it["id"], fecha=d)
        return None
    if est == "esperando_duracion":
        if re.search(r"\bhasta las? (\d{1,2})", t) and it.get("hora"):
            h, _ = buscar_hora(t.replace("hasta", "a"))
            if h and _m(h) > _m(it["hora"]):
                return poner_duracion(it["id"], _m(h) - _m(it["hora"]))
        mins, _ = buscar_duracion(t)
        return poner_duracion(it["id"], mins) if mins else None
    # esperando_hora
    if re.fullmatch(r"(?:(?:en|durante) el dia|sin hora|no|no gracias|asi esta bien|como recordatorio del dia|"
                    r"durante el dia(?: por favor)?|cuando sea|en cualquier momento|busca(?:lo|la)? (?:tu|usted)|"
                    r"elige (?:tu|usted)|donde (?:quepa|haya espacio))", t):
        return poner_hora(it["id"], None)
    m_rango = re.search(r"de (?:las? )?(\d{1,2}(?::\d{2})?(?: ?[ap]\.? ?m\.?)?) a (?:las? )?(\d{1,2}(?::\d{2})?"
                        r"(?: ?[ap]\.? ?m\.?)?)", t)
    if m_rango and it["tipo"] in ("evento", "actividad"):
        a, _ = buscar_hora("a las " + m_rango.group(1))
        z, _ = buscar_hora("a las " + m_rango.group(2))
        if a and z:
            za = _m(z) if _m(z) > _m(a) else _m(z) + 720
            _upd(it["id"], minutos=za - _m(a))
            return poner_hora(it["id"], a)
    hora, span = buscar_hora(t)
    if not hora:
        m = re.fullmatch(r"(?:si,? )?(?:a las |las |a la )?(\d{1,2})(?::(\d{2}))?", t)
        if m:
            hora, _ = buscar_hora(f"a las {m.group(1)}" + (f":{m.group(2)}" if m.group(2) else ""))
            span = (0, len(t))
    if not hora:
        return None
    # Solo si el mensaje es la hora (no «comenzaré a las 10» ni otra cosa con una hora adentro)
    resto = (t[:span[0]] + " " + t[span[1]:]) if span else t
    if it["tipo"] == "actividad":
        _, s2 = buscar_duracion(resto)
        if s2:
            resto = resto[:s2[0]] + " " + resto[s2[1]:]
    resto = re.sub(r"\b(?:si|mejor|ponlo|ponla|ponmelo|registralo|registrala|a|las|la|el|por favor|para|de|en|"
                   r"tarde|noche|manana|hoy|y|dale|ok|okey|listo|creo|que|seria|sera|eso)\b|[,.]", " ", resto)
    if resto.strip():
        return None
    if it["tipo"] == "actividad":
        mins, _ = buscar_duracion(t)
        if mins:
            _upd(it["id"], minutos=mins)
    d, _ = buscar_fecha(t)
    if d:
        _upd(it["id"], fecha=d.isoformat())
    return poner_hora(it["id"], hora)


# ════════════════════════════════════════════════════════════
#  Frases
# ════════════════════════════════════════════════════════════

_PRE = r"^(?:jarvis[, ]+)?(?:por favor[, ]+)?(?:oye[, ]+)?"
RX_REC = re.compile(_PRE + r"(?:recuerdame|acuerdame|recordarme|me recuerdas|me puedes recordar|recuerdeme|"
                           r"(?:registra|registrame|crea|creame|pon|ponme|agrega|agregame|anota|anotame|programa|"
                           r"programame|hazme) (?:un |el |este )?recordatorio|recordatorio)\b[ :,]*")
RX_TAR = re.compile(_PRE + r"(?:(?:hoy|manana|pasado manana|para manana|el \w+|para el \w+) )?(?:(?:registra|registrame|crea|creame|pon|ponme|agrega|agregame|anota|anotame) "
                           r"(?:una |la |esta )?tarea|nueva tarea|tarea|tengo (?:la |una )?tarea(?: de)?|"
                           r"tendre (?:la |una )?tarea(?: de)?)\b[ :,]*")
RX_EVT = re.compile(_PRE + r"(?:(?:hoy|manana|pasado manana|el \w+|este \w+) )?(?:tengo|tendre|voy a tener) "
                           r"(?:un |una )?(?:evento|cita|compromiso)\b")
RX_ACT = re.compile(_PRE + r"(?:(?:registra|registrame|crea|creame|agrega|agregame|pon|ponme|programa|programame) "
                           r"(?:una |la )?actividad|actividad)\b[ :,]*")
RX_ACT_DUR = re.compile(r"\b(?:tengo que|tendre que|debo|voy a|necesito|me toca|hay que)\b.*"
                        r"\b(?:me (?:tomara|toma|tomaria|llevara|lleva|demorare|demoro|tardare|tardo|va a tomar)|"
                        r"durara)\b")
RX_PENDIENTES = re.compile(_PRE + r"(?:que (?:tengo|hay) pendiente|mis (?:pendientes|recordatorios|tareas)|"
                                  r"(?:que|cuales) (?:recordatorios|tareas) tengo(?: hoy| manana)?|pendientes(?: de hoy)?|"
                                  r"que tengo que hacer hoy)$")


def buscar_vence(t: str) -> tuple[date | None, tuple[int, int] | None]:
    """«vence el 12 de diciembre» · «fecha límite el 15 de enero» · «a más tardar el viernes» · «hasta el 20»."""
    m = re.search(r"\b(?:que )?(?:vence|se vence|vencimiento|fecha limite|plazo|a mas tardar|maximo|hasta|"
                  r"antes del?|con entrega)\b(?: (?:es|el|del|para|hasta|:))*\s*", t)
    if not m:
        return None, None
    d, s = buscar_fecha(t[m.end():] if t[m.end():].startswith("el ") else "el " + t[m.end():])
    if not d or not s:
        return None, None
    corr = 0 if t[m.end():].startswith("el ") else 3
    return d, (m.start(), m.end() + s[1] - corr)


def _extraer(original: str, t: str, tipo: str, prefijo: re.Match | None) -> dict:
    quitar = []
    if prefijo:
        quitar.append(prefijo.span())
    vence = None
    if tipo == "tarea":
        vence, s = buscar_vence(t)
        if s:
            quitar.append(s)
            t = t[:s[0]] + " " * (s[1] - s[0]) + t[s[1]:]      # que la fecha de vencimiento no sea «el día»
    fecha, s = buscar_fecha(t)
    if s:
        quitar.append(s)
    hora_fin = None
    rango = re.search(r"\b(?:de|desde) (?:las? )?(\d{1,2}(?::\d{2})?(?: ?[ap]\.? ?m\.?)?) (?:a|hasta) (?:las? )?"
                      r"(\d{1,2}(?::\d{2})?(?: ?[ap]\.? ?m\.?)?)", t)
    hora = None
    if rango:
        a, _ = buscar_hora("a las " + rango.group(1))
        z, _ = buscar_hora("a las " + rango.group(2))
        if a and z:
            hora, hora_fin = a, (z if _m(z) > _m(a) else _hh(min(_m(z) + 720, 23 * 60 + 59)))
            quitar.append(rango.span())
    if not hora:
        hora, s = buscar_hora(t)
        if s:
            quitar.append(s)
    minutos, s = (buscar_duracion(t) if tipo in ("actividad", "evento") else (None, None))
    if s:
        quitar.append(s)
    rep, s = buscar_repeticion(t, fecha)
    if s:
        quitar.append(s)
    quitar += [m.span() for m in re.finditer(r"\b(?:me (?:tomara|toma|tomaria|llevara|lleva|demorare|demoro|"
                                             r"tardare|tardo|va a tomar)|durara|tengo que|tendre que|debo|"
                                             r"necesito|me toca|hay que)\b", t)]
    if tipo == "evento":
        quitar += [m.span() for m in re.finditer(r"\b(?:tengo|tendre|voy a tener) (?:un |una )?", t)]
        quitar = [q for q in quitar if not (prefijo and q == prefijo.span())]
        quitar += [m.span() for m in re.finditer(r"^(?:jarvis[, ]+)?(?:por favor[, ]+)?", t) if m.group(0)]
    texto = _limpiar(original, quitar)
    if tipo == "evento":
        texto = texto or "Evento"
    return {"fecha": fecha, "hora": hora, "hora_fin": hora_fin, "minutos": minutos, "repetir": rep, "texto": texto,
            "vence": vence}


async def manejar(texto: str, origen: str = "") -> dict | None:
    init()
    t = _n(texto)
    t_simple = re.sub(r"[¿?¡!,;]+", " ", t)
    t_simple = re.sub(r"\s+", " ", t_simple).strip()
    t_simple = re.sub(r"^jarvis ", "", t_simple)

    # 1) ¿Responde a una pregunta abierta («a las 10», «2 horas», «el lunes», «durante el día»)?
    esp = _esperando()
    if esp:
        r = _responder_espera(esp, t_simple.rstrip("."))
        if r:
            return _salida(r)

    if RX_PENDIENTES.search(t_simple):
        return _salida(lista_texto())

    for rx, tipo in ((RX_REC, "recordatorio"), (RX_TAR, "tarea"), (RX_ACT, "actividad")):
        m = rx.search(t)
        if m:
            x = _extraer(texto, t, tipo, m)
            return _salida(crear(tipo, x["texto"], x["fecha"], x["hora"], x["minutos"], x["repetir"],
                                 hora_fin=x["hora_fin"], vence=x["vence"]))
    m = RX_EVT.search(t)
    if m:
        x = _extraer(texto, t, "evento", m)
        titulo = x["texto"] or "Evento"
        return _salida(crear("evento", titulo, x["fecha"], x["hora"], x["minutos"], hora_fin=x["hora_fin"]))
    if RX_ACT_DUR.search(t) and (buscar_duracion(t)[0] or 0) > 0:
        x = _extraer(texto, t, "actividad", None)
        return _salida(crear("actividad", x["texto"], x["fecha"], x["hora"], x["minutos"]))
    return None


def limpio(texto: str) -> str:
    """«10:00 a. m..» → «10:00 a. m.»"""
    return re.sub(r"m\.\.", "m.", texto or "")


def _salida(r: dict) -> dict:
    acc = {"tipo": "botones", "botones": r["botones"]} if r.get("botones") else None
    return {"respuesta": limpio(r["texto"]), "accion": acc}


# ════════════════════════════════════════════════════════════
#  Listas (8:00 a. m., 2:00 p. m., «¿qué tengo pendiente?»)
# ════════════════════════════════════════════════════════════

def _instancias(d: date, solo: int | None = None):
    """Crea las de hoy de los recordatorios/tareas que se repiten."""
    q = "SELECT * FROM agenda WHERE estado = 'plantilla'" + (" AND id = ?" if solo else "")
    for p in pdb.filas(q, (solo,) if solo else ()):
        if p["fecha"] and d.isoformat() < p["fecha"]:
            continue
        if not _toca_hoy(p["repetir"], d):
            continue
        if pdb.fila("SELECT id FROM agenda WHERE plantilla_id = ? AND fecha = ?", (p["id"], d.isoformat())):
            continue
        _insert(tipo=p["tipo"], texto=p["texto"], fecha=d.isoformat(), hora=p["hora"], estado="pendiente",
                plantilla_id=p["id"])


def pendientes(d: date | None = None) -> list[dict]:
    d = d or pdb.hoy()
    return pdb.filas("SELECT * FROM agenda WHERE tipo IN ('recordatorio', 'tarea') AND estado = 'pendiente' AND "
                     "fecha <= ? ORDER BY fecha, COALESCE(hora, '99:99'), id", (d.isoformat(),))


def _linea(it: dict, hoy: date) -> str:
    hora = f"{_h12(it['hora'])} · " if it.get("hora") else ""
    viejo = f" (desde {_cuando(date.fromisoformat(it['fecha']))})" if it["fecha"] < hoy.isoformat() else ""
    rep = " 🔁" if it.get("plantilla_id") else ""
    return f"• {hora}{it['texto']}{rep}{viejo}{_vence_txt(it, hoy)}"


def _vence_txt(it: dict, hoy: date) -> str:
    if it.get("tipo") != "tarea" or not it.get("vence"):
        return ""
    v = date.fromisoformat(it["vence"])
    dias = (v - hoy).days
    if dias < 0:
        return f" · ⚠️ venció {_cuando(v) if dias > -7 else v.strftime('%d/%m')}"
    if dias == 0:
        return " · ⚠️ vence HOY"
    if dias == 1:
        return " · ⏳ vence mañana"
    return f" · vence {_cuando(v)}"


def lista_texto(momento: str = "consulta") -> dict:
    """momento: manana (8:00) · tarde (2:00) · consulta."""
    init()
    hoy = pdb.hoy()
    _instancias(hoy)
    items = pendientes(hoy)
    ahora = pdb.ahora().strftime("%H:%M")
    if momento == "tarde":                    # a las 2: lo del día (sin hora) y las tareas que siguen pendientes
        items = [i for i in items if not i.get("hora") or i["tipo"] == "tarea" or i["fecha"] < hoy.isoformat()]
    rec = [i for i in items if i["tipo"] == "recordatorio"]
    tar = [i for i in items if i["tipo"] == "tarea"]
    acts = pdb.filas("SELECT * FROM agenda WHERE tipo IN ('actividad', 'evento') AND estado = 'programado' AND "
                     "fecha = ? ORDER BY hora", (hoy.isoformat(),)) if momento != "tarde" else []
    if not (rec or tar or acts):
        return {"texto": "No tiene recordatorios ni tareas pendientes, señor. 👌" if momento == "consulta" else "",
                "botones": []}
    from .planificador import dia_tranquilo
    calma = dia_tranquilo(hoy)
    cab = {"manana": "🌿 Para hoy, sin afán:" if calma else "📋 Señor, para hoy:",
           "tarde": "🔔 Le recuerdo, señor:", "consulta": "📋 Sus pendientes:"}[momento]
    partes = [cab]
    if rec:
        partes.append("🔔 Recordatorios:\n" + "\n".join(_linea(i, hoy) for i in rec))
    if tar:
        partes.append("📝 Tareas:\n" + "\n".join(_linea(i, hoy) for i in tar))
    if acts:
        partes.append("⏱️ Actividades y eventos:\n" + "\n".join(
            f"• {_h12(a['hora'])} · {a['texto']}" for a in acts if a.get("hora")))
    botones = []
    for i in (rec + tar)[:8]:
        if i.get("hora") and i["hora"] > ahora and i["fecha"] == hoy.isoformat() and i["tipo"] == "recordatorio":
            continue                           # el de las 10 se lo aviso a las 10
        botones.append([{"texto": f"✅ {i['texto'][:28]}", "data": f"agl:{i['id']}"},
                        {"texto": "🗑️", "data": f"agx:{i['id']}"}])
    return {"texto": "\n\n".join(partes), "botones": botones}


def mensaje_noche() -> dict | None:
    """9:02 p. m.: ¿hizo las tareas y actividades de hoy? (recordatorios y eventos no)."""
    init()
    hoy = pdb.hoy().isoformat()
    items = pdb.filas("SELECT * FROM agenda WHERE ((tipo = 'tarea' AND estado = 'pendiente' AND fecha = ?) OR "
                      "(tipo = 'actividad' AND estado = 'programado' AND fecha = ?)) ORDER BY COALESCE(hora, '99:99')",
                      (hoy, hoy))
    if not items:
        return None
    from .planificador import dia_tranquilo
    cab = "🌿 Antes de descansar:" if dia_tranquilo(pdb.hoy()) else "📝 Antes de cerrar el día, señor:"
    lineas = [cab] + [f"• {EMOJI[i['tipo']]} {i['texto']}{_vence_txt(i, pdb.hoy())}" for i in items] + ["¿Las hizo?"]
    botones = [[{"texto": f"✅ {i['texto'][:26]}", "data": f"ags:{i['id']}"},
                {"texto": "❌ No", "data": f"agn:{i['id']}"}] for i in items[:8]]
    return {"texto": "\n".join(lineas), "botones": botones}


# ════════════════════════════════════════════════════════════
#  Cada minuto
# ════════════════════════════════════════════════════════════

async def tic(ahora: datetime | None = None):
    init()
    ahora = ahora or pdb.ahora()
    from .horario_service import _avisar
    if pdb.ajuste("agenda_instancias") != ahora.date().isoformat():
        _instancias(ahora.date())
        pdb.guardar_ajuste("agenda_instancias", ahora.date().isoformat())
    # Tareas vencidas: se avisa una vez (desde las 8 a. m.) y salen de la lista
    if ahora.strftime("%H:%M") >= "08:00":
        for it in pdb.filas("SELECT * FROM agenda WHERE tipo = 'tarea' AND estado = 'pendiente' AND vence IS NOT NULL "
                            "AND vence < ?", (ahora.date().isoformat(),)):
            _upd(it["id"], estado="vencida")
            hoy_, man = ahora.date(), ahora.date() + timedelta(days=1)
            await _avisar(f"⚠️ Señor, venció la tarea «{it['texto']}» (vencía {_cuando(date.fromisoformat(it['vence']))}). "
                          "¿La reprogramo o la quito?",
                          [[{"texto": "📅 Hoy", "data": f"agr:{it['id']}:{hoy_.isoformat()}"},
                            {"texto": "📅 Mañana", "data": f"agr:{it['id']}:{man.isoformat()}"}],
                           [{"texto": "🗓️ Otro día", "data": f"ago:{it['id']}"},
                            {"texto": "🗑️ Ya no va", "data": f"agx:{it['id']}"}]], tipo="recordatorio")

    # Preguntas sin respuesta: a los 10 min se vuelve a preguntar; 10 min después, lo que va por defecto
    for it in pdb.filas("SELECT * FROM agenda WHERE estado LIKE 'esperando_%'"):
        try:
            pasaron = (ahora - datetime.fromisoformat(it["pregunta_ts"])).total_seconds() / 60
        except Exception:
            continue
        if pasaron < ESPERA_MIN:
            continue
        if it["preguntas"] <= 1:
            _upd(it["id"], preguntas=2, pregunta_ts=ahora.isoformat(timespec="seconds"))
            r = _segunda_pregunta(it)
        else:
            r = _por_defecto(it)
        if r and r.get("texto"):
            await _avisar(limpio(r["texto"]), r.get("botones") or [], tipo="recordatorio")

    # Recordatorios y tareas con hora
    for it in pdb.filas("SELECT * FROM agenda WHERE tipo IN ('recordatorio', 'tarea') AND estado = 'pendiente' AND "
                        "avisado = 0 AND hora IS NOT NULL AND fecha = ? AND hora <= ?",
                        (ahora.date().isoformat(), ahora.strftime("%H:%M"))):
        _upd(it["id"], avisado=1)
        etiqueta = "Recordatorio" if it["tipo"] == "recordatorio" else "Tarea"
        await _avisar(f"{EMOJI[it['tipo']]} {etiqueta}, señor: {it['texto']}",
                      [[{"texto": "✅ Listo", "data": f"agl:{it['id']}"},
                        {"texto": "⏰ En 1 hora", "data": f"agp:{it['id']}:60"},
                        {"texto": "📅 Mañana", "data": f"agm:{it['id']}"}]], tipo="recordatorio")


def _segunda_pregunta(it: dict) -> dict:
    tipo, txt = it["tipo"], it["texto"]
    if it["estado"] == "esperando_hora" and tipo in ("recordatorio", "tarea"):
        nombre = "del recordatorio" if tipo == "recordatorio" else "de la tarea"
        return {"texto": f"Señor, no me ha confirmado la hora {nombre} «{txt}». ¿Me puede confirmar la hora o lo "
                         "agrego para durante el día?",
                "botones": [[{"texto": "🌤️ Durante el día", "data": f"agh:{it['id']}:dia"}]]}
    if it["estado"] == "esperando_hora" and tipo == "actividad":
        return {"texto": f"Señor, no me ha confirmado la hora de «{txt}». ¿Me la confirma o busco yo el espacio?",
                "botones": [[{"texto": "🤖 Busque usted el espacio", "data": f"agh:{it['id']}:auto"}]]}
    if it["estado"] == "esperando_hora" and tipo == "evento":
        return {"texto": f"Señor, ¿a qué hora es «{txt}»? Si no la sabe, lo dejo como recordatorio del día.",
                "botones": [[{"texto": "🌤️ Recordármelo en el día", "data": f"agh:{it['id']}:dia"}]]}
    if it["estado"] == "esperando_duracion":
        return {"texto": f"¿Cuánto dura «{txt}»? Si no me dice, lo dejo de 1 hora.",
                "botones": [[{"texto": t, "data": f"agd:{it['id']}:{m}"} for t, m in
                             (("30 min", 30), ("1 h", 60), ("2 h", 120), ("3 h", 180))]]}
    if it["estado"] == "esperando_confirmacion":
        return {"texto": f"¿Reemplazo el trabajo para «{txt}»? Si no me dice, no toco el trabajo y busco otro espacio.",
                "botones": [[{"texto": "✅ Sí", "data": f"agy:{it['id']}"},
                             {"texto": "🕐 Otra hora", "data": f"agz:{it['id']}"}]]}
    if it["estado"] == "esperando_fecha":
        return {"texto": f"¿Para qué día dejo «{txt}»? Si no me dice, la paso a mañana.", "botones": []}
    return {}


def _por_defecto(it: dict) -> dict:
    est, tipo = it["estado"], it["tipo"]
    if est == "esperando_hora":
        if tipo in ("recordatorio", "tarea"):
            r = poner_hora(it["id"], None)
            return {"texto": "🌤️ " + r["texto"].split(" ", 1)[1], "botones": []}
        if tipo == "evento":
            return _evento_sin_hora(it["id"])
        if not it["minutos"]:
            _upd(it["id"], minutos=60)
        _upd(it["id"], estado="pendiente")
        r = programar(it["id"])
        return {"texto": "No me confirmó la hora, así que busqué yo el espacio. " + r["texto"], "botones": r["botones"]}
    if est == "esperando_duracion":
        if tipo == "evento":
            _upd(it["id"], estado="programado")
            return {}
        return poner_duracion(it["id"], 60)
    if est == "esperando_confirmacion":
        _upd(it["id"], estado="pendiente", hora=None)
        it2 = _get(it["id"])
        from . import planificador as pl
        d = date.fromisoformat(it2["fecha"])
        t = _hueco(d, int(it2["minutos"] or 60), [("16:15", FIN_TARDE)],
                   pl._m(pdb.ahora().strftime("%H:%M")) if d == pdb.hoy() else 0)
        if t is not None:
            r = _agregar(it["id"], _hh(t))
            return {"texto": "No toqué el trabajo. " + r["texto"], "botones": []}
        return posponer(it["id"], fecha=d + timedelta(days=1))
    if est == "esperando_fecha":
        return posponer(it["id"], fecha=pdb.hoy() + timedelta(days=1))
    return {}


# ════════════════════════════════════════════════════════════
#  Para la app (página «Tareas») y la IA
# ════════════════════════════════════════════════════════════

def para_app() -> list[dict]:
    init()
    _instancias(pdb.hoy())
    out = []
    for it in pdb.filas("SELECT * FROM agenda WHERE tipo IN ('recordatorio', 'tarea', 'actividad') AND estado IN "
                        "('pendiente', 'programado', 'hecho', 'esperando_hora', 'esperando_duracion', "
                        "'esperando_fecha', 'esperando_confirmacion') AND (estado <> 'hecho' OR hecho_ts >= ?) "
                        "ORDER BY fecha, COALESCE(hora, '99:99'), id",
                        ((pdb.ahora() - timedelta(days=7)).isoformat(),)):
        hora = f" · {_h12(it['hora'])}" if it.get("hora") else (" · durante el día" if it["tipo"] != "actividad" else "")
        hora += _vence_txt(it, pdb.hoy())
        out.append({"id": it["id"], "titulo": f"{EMOJI[it['tipo']]} {it['texto']}",
                    "descripcion": f"{it['tipo'].capitalize()} · {_cuando(date.fromisoformat(it['fecha']))}{hora}"
                                   + (f" · 🔁 {_rep_txt(it['repetir'])}" if it.get("repetir") else ""),
                    "estado": "hecho" if it["estado"] == "hecho" else
                    ("en_progreso" if it["estado"] == "programado" else "pendiente"),
                    "prioridad": "alta" if it["fecha"] < pdb.hoy().isoformat() else "media",
                    "fecha_limite": it.get("vence") or it["fecha"], "tipo": it["tipo"], "hora": it.get("hora"),
                    "fecha": it["fecha"], "vence": it.get("vence")})
    return out
