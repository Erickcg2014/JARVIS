"""Fase ESTUDIO · Etapa 5: avance confirmado, bitácora y conceptos pendientes.

El temario SOLO avanza cuando el señor lo confirma:
  · «terminé el capítulo» (o la lección, el video, el bloque) → ese bloque queda hecho y sigue el próximo, en
    orden. Se puede repetir: si en un día termina dos cursos, sigue avanzando.
  · «terminé 2 capítulos» · «terminé el curso / el módulo» (todo el módulo) · «terminé la sesión» (bloques largos).
  · «avancé hasta X» → avance parcial: si X es una lección del capítulo actual, queda en curso «hasta X»; si X es
    un capítulo más adelante, los anteriores quedan hechos y X en curso.
  · Bitácora: todo lo anterior queda anotado; además «bitácora: …» o «nota de estudio: …».
  · Conceptos pendientes: «no entendí X» / «concepto pendiente: X» · «ya entendí X» · «conceptos pendientes».
Después de cada avance se reacomodan las franjas que quedan de la semana (lo que sigue cambia).
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta

from . import productividad_db as pdb
from . import estudio_service as es

ESQUEMA = """
CREATE TABLE IF NOT EXISTS estudio_bitacora (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha TEXT NOT NULL,
    hora TEXT NOT NULL,
    ruta_id INTEGER,
    bloque_id INTEGER,
    franja_id INTEGER,
    accion TEXT NOT NULL,            -- hecho | avance | sesion | nota | concepto | entendido
    texto TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS estudio_conceptos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ruta_id INTEGER,
    bloque_id INTEGER,
    concepto TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'pendiente',     -- pendiente | resuelto
    creado TEXT,
    resuelto TEXT
);
"""

CONTEXTO_HORAS = 4          # «terminé el capítulo» se refiere a una franja de estudio de las últimas 4 h


def init():
    with pdb.db() as con:
        con.executescript(ESQUEMA)
    try:
        pdb.ejecutar("ALTER TABLE estudio_bloques ADD COLUMN sesiones_hechas INTEGER DEFAULT 0")
    except Exception:
        pass


# ── Utilidades ─────────────────────────────────────────────

def _bloque(bid) -> dict | None:
    return pdb.fila("SELECT * FROM estudio_bloques WHERE id = ?", (bid,)) if bid else None


def _ruta(rid) -> dict | None:
    return pdb.fila("SELECT * FROM estudio_rutas WHERE id = ?", (rid,)) if rid else None


def _nombre(b: dict) -> str:
    return f"{b['modulo']} → {b['bloque']}"


def _pendientes(ruta_id: int) -> list[dict]:
    """Lo que falta de la ruta, en orden (sin los repetidos que cubre otra ruta)."""
    return [b for b in (es.siguiente(ruta_id, cuantos=1000) or [])
            if b.get("estado_csv") != "DUPLICADO" and not b.get("cubierto")]


def bitacora(accion: str, texto: str, ruta_id=None, bloque_id=None, franja_id=None):
    ahora = pdb.ahora()
    pdb.ejecutar("INSERT INTO estudio_bitacora (fecha, hora, ruta_id, bloque_id, franja_id, accion, texto) "
                 "VALUES (?,?,?,?,?,?,?)", (ahora.date().isoformat(), ahora.strftime("%H:%M"), ruta_id, bloque_id,
                                             franja_id, accion, texto))


def _corte(texto: str, patron: str) -> str:
    """Lo que el señor escribió después de la frase clave (con sus mayúsculas y tildes)."""
    partes = re.split(patron, texto, maxsplit=1, flags=re.I)
    return (partes[-1] if len(partes) > 1 else "").strip(" .:«»\"'¿?¡!")


# ── Contexto: ¿de qué franja / ruta / capítulo habla? ─────

def franja_de_estudio(ahora: datetime | None = None) -> dict | None:
    """La franja de estudio en curso o la última de hoy (terminada hace menos de 4 h)."""
    ahora = ahora or pdb.ahora()
    hhmm = ahora.strftime("%H:%M")
    desde = (ahora - timedelta(hours=CONTEXTO_HORAS)).strftime("%H:%M")
    filas = pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND clave = 'trabajo' AND franja_tipo = 'estudio' "
                      "AND estado NOT IN ('omitido', 'reemplazado') AND hora <= ? ORDER BY hora DESC",
                      (ahora.date().isoformat(), hhmm))
    from .estudio_franjas import _fin
    for f in filas:
        if f["estado"] == "iniciado" or _fin(f["hora"], f["duracion"]) >= desde:
            return f
    return None


def _ruta_en_texto(t: str) -> dict | None:
    for pal, nombre in (("datacamp", "datacamp"), ("data camp", "datacamp"), ("backend", "backend"),
                        ("servidor", "servidores"), ("bases de datos", "servidores")):
        if pal in t:
            return es.ruta_por_nombre(nombre)
    return None


def _ultima_ruta() -> dict | None:
    b = pdb.fila("SELECT ruta_id FROM estudio_bitacora WHERE ruta_id IS NOT NULL ORDER BY id DESC LIMIT 1")
    return _ruta(b["ruta_id"]) if b else pdb.fila("SELECT * FROM estudio_rutas WHERE papel = 'principal' LIMIT 1")


def contexto(t: str = "", franja_id: int | None = None) -> tuple[dict | None, dict | None, dict | None]:
    """(franja, ruta, bloque actual)."""
    f = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (franja_id,)) if franja_id else franja_de_estudio()
    ruta = _ruta_en_texto(t) or (_ruta(f["ruta_id"]) if f else None) or _ultima_ruta()
    if not ruta:
        return f, None, None
    if f and f.get("ruta_id") != ruta["id"]:
        f = None                                     # habló de otra ruta: no es esta franja
    bloque = None
    if f:
        for it in json.loads(f.get("estudio_items") or "[]"):
            b = _bloque(it["id"])
            if b and b["estado"] != "hecho":
                bloque = b
                break
    if not bloque:
        pend = _pendientes(ruta["id"])
        bloque = pend[0] if pend else None
    return f, ruta, bloque


# ── Marcar avance ─────────────────────────────────────────

def _hecho(b: dict, franja_id=None) -> None:
    es.marcar(b["id"], "hecho")
    pdb.ejecutar("UPDATE estudio_bloques SET horas_hechas = horas, sesiones_hechas = sesiones WHERE id = ?", (b["id"],))
    bitacora("hecho", _nombre(b), b["ruta_id"], b["id"], franja_id)


def _despues(ruta: dict, hechos: list[dict]) -> str:
    """Respuesta: qué quedó hecho y qué sigue (y en qué franja)."""
    _reacomodar()
    pend = _pendientes(ruta["id"])
    lineas = [f"✅ Hecho: {_nombre(b)}" for b in hechos[:6]]
    if len(hechos) > 6:
        lineas.append(f"… y {len(hechos) - 6} más")
    r = es.rutas()
    x = next((x for x in r if x["id"] == ruta["id"]), {})
    pct = f"{x.get('horas_hechas', 0):g} de {x.get('horas_total', 0):g} h ({x.get('avance_pct', 0)}%)"
    if pend:
        sig = pend[0]
        prox = pdb.fila("SELECT hora, fecha FROM bloques_dia WHERE clave = 'trabajo' AND franja_tipo = 'estudio' AND "
                        "ruta_id = ? AND estado IN ('pendiente', 'pospuesto', 'reprogramado') AND "
                        "(fecha > ? OR (fecha = ? AND hora > ?)) ORDER BY fecha, hora LIMIT 1",
                        (ruta["id"], pdb.hoy().isoformat(), pdb.hoy().isoformat(), pdb.ahora().strftime("%H:%M")))
        cuando = ""
        if prox:
            from .planificador import h12
            dia = "hoy" if prox["fecha"] == pdb.hoy().isoformat() else \
                ("mañana" if prox["fecha"] == (pdb.hoy() + timedelta(days=1)).isoformat() else prox["fecha"])
            cuando = f" (su próxima franja de {ruta['nombre']}: {dia} a las {h12(prox['hora'])})"
        avance = f" ({sig['avance']})" if sig.get("avance") else ""
        lineas.append(f"▶️ Sigue: {_nombre(sig)}{avance}{cuando}")
    else:
        lineas.append(f"🎉 ¡Terminó todo lo pendiente de {ruta['nombre']} con las fuentes activas!")
    lineas.append(f"📘 {ruta['nombre']}: {pct}.")
    return "\n".join(lineas)


def _reacomodar():
    try:
        from . import estudio_franjas as fr
        hoy = pdb.hoy()
        fr._sincronizar_luego(fr.asignar_rango(hoy, fr.semana_desde(hoy)[1]))
    except Exception as e:
        print(f"⚠️ No pude reacomodar las franjas: {e!r}")


def termine(unidad: str = "capitulo", n: int = 1, texto: str = "", nombre: str = "",
            franja_id: int | None = None) -> str:
    """«terminé el capítulo» · «terminé 2 capítulos» · «terminé el curso/módulo» · «terminé la sesión»."""
    init()
    f, ruta, b = contexto(es._norm(texto), franja_id)
    if not ruta or not b:
        return "No tengo un capítulo pendiente para marcar, señor."
    fid = f["id"] if f else None
    if nombre:                                       # «terminé el capítulo Joining Data»
        dest = _buscar(ruta["id"], nombre)
        if dest:
            b = dest
    if unidad in ("modulo", "curso"):
        hechos = [x for x in _pendientes(ruta["id"]) if x["modulo"] == b["modulo"]]
        for x in hechos:
            _hecho(x, fid)
        return _despues(ruta, hechos)
    if unidad == "sesion" and int(b.get("sesiones") or 1) > 1:
        ses = max(int(b.get("sesiones_hechas") or 0), _sesiones_de_franjas(b["id"])) + 1
        if ses < int(b["sesiones"]):
            mins = round(float(b["horas"] or 0) / int(b["sesiones"]) * 60)
            pdb.ejecutar("UPDATE estudio_bloques SET sesiones_hechas = ?, estado = 'en_curso', avance = ?, "
                         "horas_hechas = MIN(horas, COALESCE(horas_hechas, 0) + ?), inicio = COALESCE(inicio, ?) "
                         "WHERE id = ?", (ses, f"sesión {ses}/{b['sesiones']}", mins / 60, pdb.hoy().isoformat(),
                                          b["id"]))
            bitacora("sesion", f"{_nombre(b)} · sesión {ses}/{b['sesiones']}", ruta["id"], b["id"], fid)
            _reacomodar()
            return (f"✅ Sesión {ses}/{b['sesiones']} de {_nombre(b)}. Le quedan {int(b['sesiones']) - ses} "
                    f"{'sesiones' if int(b['sesiones']) - ses > 1 else 'sesión'} de ese capítulo.")
    hechos = []
    pend = _pendientes(ruta["id"])
    i = next((k for k, x in enumerate(pend) if x["id"] == b["id"]), 0)
    for x in pend[i:i + max(1, n)]:
        _hecho(x, fid)
        hechos.append(x)
    return _despues(ruta, hechos)


def _sesiones_de_franjas(bid: int) -> int:
    from .estudio_franjas import _sesiones_hechas
    return _sesiones_hechas(bid)


def _buscar(ruta_id: int, nombre: str, modulo: str | None = None) -> dict | None:
    """Un capítulo pendiente de la ruta por su nombre. Por una parte del nombre solo dentro del módulo actual
    (para no saltarse capítulos por una palabra suelta como «Joins»)."""
    n = es._norm(nombre)
    if len(n) < 3:
        return None
    pend = _pendientes(ruta_id)
    modulo = modulo or (pend[0]["modulo"] if pend else None)
    for x in pend:
        if n == es._norm(x["bloque"]) or n == es._norm(f"{x['modulo']} {x['bloque']}"):
            return x
    for x in pend:
        if x["modulo"] == modulo and n in es._norm(x["bloque"]):
            return x
    return None


def avance_hasta(lugar: str, texto: str = "") -> str:
    """«avancé hasta X»."""
    init()
    f, ruta, b = contexto(es._norm(texto))
    if not ruta or not b:
        return "No tengo un capítulo en curso para anotar el avance, señor."
    fid = f["id"] if f else None
    n = es._norm(lugar)
    lecciones = [x.strip() for x in (b.get("lecciones") or "").split("|") if x.strip()]
    num = re.fullmatch(r"(?:la |el )?(?:leccion|video|parte|ejercicio)? ?(\d+)", n)
    leccion = (lecciones[int(num.group(1)) - 1] if num and 0 < int(num.group(1)) <= len(lecciones) else None) or \
        next((x for x in lecciones if es._norm(x) == n), None) or \
        next((x for x in lecciones if n and n in es._norm(x)), None)
    dest = None if leccion else _buscar(ruta["id"], lugar, b["modulo"])
    if dest and dest["id"] != b["id"]:
        pend = _pendientes(ruta["id"])
        i = next(k for k, x in enumerate(pend) if x["id"] == b["id"])
        j = next(k for k, x in enumerate(pend) if x["id"] == dest["id"])
        hechos = []
        if j > i:
            for x in pend[i:j]:
                _hecho(x, fid)
                hechos.append(x)
        es.marcar(dest["id"], "en_curso", "desde el inicio")
        bitacora("avance", f"{_nombre(dest)} · empezado", ruta["id"], dest["id"], fid)
        return _despues(ruta, hechos) if hechos else f"📍 Anotado: va en {_nombre(dest)}."
    marca = leccion or lugar.strip()
    total = f" ({lecciones.index(leccion) + 1}/{len(lecciones)} lecciones)" if leccion else ""
    es.marcar(b["id"], "en_curso", f"hasta «{marca}»{total}")
    if leccion and lecciones:
        frac = (lecciones.index(leccion) + 1) / len(lecciones)
        pdb.ejecutar("UPDATE estudio_bloques SET horas_hechas = ? WHERE id = ?", (round(float(b["horas"] or 0) * frac, 2),
                                                                                  b["id"]))
    bitacora("avance", f"{_nombre(b)} · hasta «{marca}»", ruta["id"], b["id"], fid)
    _reacomodar()
    return (f"📍 Anotado: {_nombre(b)} va hasta «{marca}»{total}. La próxima franja de {ruta['nombre']} "
            "sigue desde ahí.")


def terminar_franja(bd_id: int) -> str:
    """Botón «Terminé» de una franja de TRABAJO (la de estudio usa «terminé el capítulo»)."""
    f = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bd_id,))
    if not f:
        return "Esa franja ya no está en el horario."
    pdb.ejecutar("UPDATE bloques_dia SET estado = 'hecho', verificado = CASE WHEN COALESCE(verificado, '') = '' "
                 "THEN 'si' ELSE verificado END WHERE id = ?", (bd_id,))
    return f"✅ Franja de {f['titulo']} terminada. ¡Bien, señor!"


# ── Conceptos pendientes ──────────────────────────────────

def concepto(texto: str) -> str:
    init()
    texto = re.sub(r"^(?:bien\s+|muy\s+bien\s+)?(?:el\s+concepto\s+de\s+|lo\s+de\s+|la\s+parte\s+de\s+|"
                   r"lo\s+que\s+es\s+)?", "", texto.strip(" .:«»\"'"), flags=re.I).strip()
    if not texto:
        return "¿Qué concepto anoto como pendiente?"
    f, ruta, b = contexto()
    pdb.ejecutar("INSERT INTO estudio_conceptos (ruta_id, bloque_id, concepto, creado) VALUES (?,?,?,?)",
                 (ruta["id"] if ruta else None, b["id"] if b else None, texto, pdb.ahora().isoformat(timespec="seconds")))
    bitacora("concepto", texto, ruta["id"] if ruta else None, b["id"] if b else None, f["id"] if f else None)
    n = len(conceptos_pendientes())
    donde = f" (en {b['modulo']})" if b else ""
    return (f"❓ Concepto pendiente{donde}: «{texto}». Tiene {n} por aclarar; se los recuerdo en el cierre del "
            "viernes. Cuando lo entienda: «ya entendí …».")


def conceptos_pendientes() -> list[dict]:
    return pdb.filas("SELECT * FROM estudio_conceptos WHERE estado = 'pendiente' ORDER BY id")


def resolver(texto: str) -> str:
    init()
    n = es._norm(texto)
    pend = conceptos_pendientes()
    c = next((x for x in pend if es._norm(x["concepto"]) == n), None) or \
        next((x for x in pend if n and (n in es._norm(x["concepto"]) or es._norm(x["concepto"]) in n)), None)
    if not c:
        return f"No tengo «{texto}» en los conceptos pendientes." + (
            " Pendientes: " + " · ".join(x["concepto"] for x in pend[:6]) if pend else "")
    pdb.ejecutar("UPDATE estudio_conceptos SET estado = 'resuelto', resuelto = ? WHERE id = ?",
                 (pdb.ahora().isoformat(timespec="seconds"), c["id"]))
    bitacora("entendido", c["concepto"], c["ruta_id"], c["bloque_id"])
    q = len(pend) - 1
    return f"💡 «{c['concepto']}» aclarado. " + ("No le quedan conceptos pendientes." if not q else
                                                 f"Le queda{'n' if q > 1 else ''} {q} pendiente{'s' if q > 1 else ''}.")


def texto_conceptos() -> str:
    pend = conceptos_pendientes()
    if not pend:
        return "No tiene conceptos pendientes, señor. 👌"
    return "❓ Conceptos pendientes:\n" + "\n".join(f"• {x['concepto']}" for x in pend)


# ── Bitácora ──────────────────────────────────────────────

ICONO = {"hecho": "✅", "avance": "📍", "sesion": "🔹", "nota": "📝", "concepto": "❓", "entendido": "💡"}


def texto_bitacora(desde: date, hasta: date) -> str:
    filas = pdb.filas("SELECT * FROM estudio_bitacora WHERE fecha BETWEEN ? AND ? ORDER BY fecha, hora, id",
                      (desde.isoformat(), hasta.isoformat()))
    if not filas:
        return "La bitácora de estudio está vacía en ese periodo."
    from .planificador import h12
    out, dia = [], None
    for x in filas:
        if x["fecha"] != dia:
            dia = x["fecha"]
            out.append(f"\n🗓️ {date.fromisoformat(dia).strftime('%d/%m')}")
        out.append(f"{h12(x['hora'])} {ICONO.get(x['accion'], '•')} {x['texto']}")
    hechos = sum(1 for x in filas if x["accion"] == "hecho")
    return f"📓 Bitácora de estudio ({hechos} capítulos terminados):" + "\n".join(out)


def nota(texto: str) -> str:
    init()
    f, ruta, b = contexto()
    bitacora("nota", texto.strip(), ruta["id"] if ruta else None, b["id"] if b else None, f["id"] if f else None)
    return "📝 Anotado en la bitácora de estudio."


# ── Frases ────────────────────────────────────────────────

_NUM = {"un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5}
_UNIDAD = {"capitulo": "capitulo", "seccion": "capitulo", "leccion": "capitulo", "bloque": "capitulo",
           "video": "capitulo", "clase": "capitulo", "sesion": "sesion", "modulo": "modulo", "curso": "curso"}


def manejar(texto: str) -> str | None:
    init()
    t = es._norm(texto)
    t = re.sub(r"^(?:jarvis )+", "", t)
    m = re.fullmatch(r"(?:ya )?(?:termine|acabe|complete|finalice) (?:con )?(?:el |la |los |las |este |esta )?"
                     r"(?:(\d+|un|una|dos|tres|cuatro|cinco) )?(capitulo|seccion|leccion|bloque|sesion|modulo|curso|"
                     r"video|clase)(?:e?s)?(?: (?:de|del|en) (?:la ruta de )?(.+)| (.+))?", t)
    if m:
        n = m.group(1)
        n = int(n) if n and n.isdigit() else _NUM.get(n or "", 1)
        unidad = _UNIDAD[m.group(2)]
        resto = (m.group(3) or m.group(4) or "").strip()
        nombre = ""
        if resto:
            if not _ruta_en_texto(resto):
                f, ruta, _ = contexto(t)
                if not (ruta and _buscar(ruta["id"], resto)):
                    return None                  # «terminé el curso de inglés»: no es de estas rutas
                nombre = _corte(texto, r"(?:cap[ií]tulo|secci[oó]n|lecci[oó]n|bloque|video|clase)s?\s+(?:de\s+|del\s+)?")
        return termine(unidad, n, texto, nombre)
    m = re.fullmatch(r"(?:ya )?(?:avance|llegue) hasta (?:el |la )?(.+)|voy (?:por|en) (?:el |la )?(?:capitulo|leccion|"
                     r"seccion|video) (.+)", t)
    if m:
        lugar = _corte(texto, r"(?:avanc[eé]|llegu[eé])\s+hasta\s+(?:el\s+|la\s+)?|voy\s+(?:por|en)\s+(?:el\s+|la\s+)?"
                              r"(?:cap[ií]tulo|lecci[oó]n|secci[oó]n|video)\s+")
        return avance_hasta(lugar or (m.group(1) or m.group(2)), texto)
    m = re.fullmatch(r"(?:concepto pendiente|anota (?:este )?concepto|duda de estudio)[: ]+(.+)", t)
    if m:
        return concepto(_corte(texto, r"(?:concepto\s+pendiente|anota\s+(?:este\s+)?concepto|duda\s+de\s+estudio)\s*:?\s*"))
    m = re.fullmatch(r"(?:no entendi|no me quedo claro|no comprendi)[: ]+(.+)", t)
    if m and franja_de_estudio():
        return concepto(_corte(texto, r"(?:no\s+entend[ií]|no\s+me\s+qued[oó]\s+claro|no\s+comprend[ií])\s*:?\s*"))
    m = re.fullmatch(r"(?:ya entendi|ya comprendi|ya me quedo claro|aclare|resolvi la duda de|resuelto)[: ]+(.+)", t)
    if m:
        return resolver(_corte(texto, r"(?:ya\s+entend[ií]|ya\s+comprend[ií]|ya\s+me\s+qued[oó]\s+claro|aclar[eé]|"
                                      r"resolv[ií]\s+la\s+duda\s+de|resuelto)\s*:?\s*"))
    if re.fullmatch(r"(?:mis |que |cuales son mis )?conceptos pendientes(?: tengo)?|que conceptos tengo pendientes", t):
        return texto_conceptos()
    m = re.fullmatch(r"(?:bitacora|nota de estudio|apunte de estudio)[: ]+(.+)", t)
    if m:
        return nota(_corte(texto, r"(?:bit[aá]cora|nota\s+de\s+estudio|apunte\s+de\s+estudio)\s*:?\s*"))
    m = re.fullmatch(r"(?:mi |la )?bitacora(?: de estudio)?(?: de (hoy|ayer|la semana|esta semana))?|"
                     r"que estudie (hoy|ayer|esta semana|la semana)", t)
    if m:
        cual = m.group(1) or m.group(2) or "esta semana"
        hoy = pdb.hoy()
        if cual == "hoy":
            return texto_bitacora(hoy, hoy)
        if cual == "ayer":
            return texto_bitacora(hoy - timedelta(days=1), hoy - timedelta(days=1))
        return texto_bitacora(hoy - timedelta(days=hoy.weekday()), hoy)
    return None
