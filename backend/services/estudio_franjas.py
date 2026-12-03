"""Fase ESTUDIO · Etapas 2 y 3: franjas de 1 h 15 min y el mensaje de las 7:45 a. m.

Etapa 2 — Franjas
  La jornada laboral se parte en franjas de 75 min (el planificador las crea con clave «trabajo»).
  Cada franja es de TRABAJO (título «Trabajo» o «Trabajo · <proyecto>») o de ESTUDIO (título = la ruta,
  p. ej. «DataCamp»; la descripción dice qué estudiar). El reparto:
    · meta semanal según la intensidad (normal 8 · intenso 13 · máximo 17 franjas de estudio);
    · ~55 % de las franjas de estudio para la ruta principal (DataCamp);
    · el resto para la secundaria, rotando por módulo: 2 módulos de Backend : 1 de Servidores
      (mientras Coursera esté pago, siempre Backend);
    · siempre quedan al menos 2 franjas de trabajo al día; si llega trabajo y no hay espacio, ese estudio se pierde.
  Lo que el señor elige («en esta franja voy a estudiar servidores») se guarda en `estudio_eleccion`
  y se respeta aunque el horario se rehaga.

Etapa 3 — 7:45 a. m. (días laborales)
  Recall opcional de lo estudiado el día laboral anterior (3 preguntas), refuerzos pendientes y
  «Para hoy tiene…» con las franjas, con botones para confirmar o cambiar.
"""
from __future__ import annotations

import json
import math
import re
from datetime import date, timedelta

from . import productividad_db as pdb
from . import estudio_service as es

ESQUEMA = """
CREATE TABLE IF NOT EXISTS estudio_eleccion (
    fecha TEXT NOT NULL,
    hora TEXT NOT NULL,
    tipo TEXT NOT NULL,              -- trabajo | estudio
    ruta_id INTEGER,
    proyecto TEXT DEFAULT '',
    PRIMARY KEY (fecha, hora)
);
CREATE TABLE IF NOT EXISTS estudio_refuerzos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha TEXT NOT NULL,
    ruta_id INTEGER,
    estudio_bloque_id INTEGER,
    tema TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'pendiente',     -- pendiente | reforzado
    creado TEXT
);
CREATE TABLE IF NOT EXISTS estudio_recall (
    fecha TEXT PRIMARY KEY,
    estado TEXT NOT NULL,            -- enviado | hecho | saltado | fallo
    bloques TEXT DEFAULT '[]'
);
"""

COLUMNAS_BD = [("franja_tipo", "TEXT DEFAULT ''"), ("ruta_id", "INTEGER"), ("estudio_bloque_id", "INTEGER"),
               ("estudio_items", "TEXT DEFAULT ''"), ("descripcion", "TEXT DEFAULT ''"), ("proyecto", "TEXT DEFAULT ''")]

META_SEMANAL = {"normal": 8, "intenso": 13, "maximo": 17}
PARTE_PRINCIPAL = 0.55
MIN_TRABAJO_DIA = 2            # franjas de trabajo que siempre se dejan
FRANJA_H = 1.25
TOPE_H = 1.4                   # se empacan bloques cortos hasta ~1 h 25 min
ROTACION = {"secundaria": 2, "complemento": 1}      # módulos seguidos de cada una
PROYECTOS_INICIALES = ["SolidarIA", "DataSolidarIAHub", "Caracterización de bases de datos"]
EMOJI_RUTA = {"datacamp": "📊", "backend": "🧩", "servidores": "🖥️"}
VIVOS = ("pendiente", "pospuesto", "reprogramado")


def init():
    with pdb.db() as con:
        con.executescript(ESQUEMA)
    for col, tipo in COLUMNAS_BD:
        try:
            pdb.ejecutar(f"ALTER TABLE bloques_dia ADD COLUMN {col} {tipo}")
        except Exception:
            pass
    if pdb.ajuste("estudio_proyectos") is None:
        pdb.guardar_ajuste("estudio_proyectos", PROYECTOS_INICIALES)
    if pdb.ajuste("estudio_intensidad") is None:
        pdb.guardar_ajuste("estudio_intensidad", "intenso")


# ── Utilidades ─────────────────────────────────────────────

def _h12(hhmm: str) -> str:
    from .planificador import h12
    return h12(hhmm)


def _fin(hora: str, dur: int) -> str:
    h, m = map(int, hora.split(":"))
    t = h * 60 + m + int(dur)
    return f"{t // 60:02d}:{t % 60:02d}"


def _emoji(ruta: dict | None) -> str:
    n = es._norm((ruta or {}).get("nombre", ""))
    return next((e for k, e in EMOJI_RUTA.items() if n.startswith(k)), "📘")


def _ruta(rid) -> dict | None:
    return pdb.fila("SELECT * FROM estudio_rutas WHERE id = ?", (rid,)) if rid else None


def _por_papel(papel: str) -> dict | None:
    return pdb.fila("SELECT * FROM estudio_rutas WHERE papel = ? ORDER BY orden, id LIMIT 1", (papel,))


def intensidad() -> str:
    return pdb.ajuste("estudio_intensidad") or "intenso"


def meta_semanal() -> int:
    return META_SEMANAL.get(intensidad(), 13)


def proyectos() -> list[str]:
    return list(pdb.ajuste("estudio_proyectos") or PROYECTOS_INICIALES)


def _franjas(d: date) -> list[dict]:
    return pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND clave = 'trabajo' AND origen = 'plan' "
                     "AND estado NOT IN ('omitido', 'reemplazado') ORDER BY hora", (d.isoformat(),))


def _laboral(d: date) -> bool:
    from .planificador import tipo_dia
    return tipo_dia(d) == "laboral"


def _coursera_activo(ruta_id: int) -> bool:
    return any(f["requiere_pago"] and f["estado"] == "activa" for f in es.fuentes(ruta_id))


# ── Cola de contenido de una ruta (simulada: no cambia nada en la base) ─────

class Cola:
    """Bloques pendientes de una ruta, en orden, con lo que falta de cada uno (en sesiones o en horas)."""

    def __init__(self, ruta_id: int):
        self.ruta_id = ruta_id
        self.items: list[dict] = []
        for b in es.siguiente(ruta_id, cuantos=400) or []:
            if b.get("estado_csv") == "DUPLICADO" or b.get("cubierto"):
                continue                       # lo cubre la copia de otra ruta
            ses = max(1, int(b.get("sesiones") or 1))
            hechas = max(_sesiones_hechas(b["id"]), int(b.get("sesiones_hechas") or 0)) if ses > 1 else 0
            self.items.append({"b": b, "ses": ses, "ses_rest": max(1, ses - hechas),
                               "h": float(b.get("horas") or es.HORAS_POR_DEFECTO)})

    def consumir(self, items: list[dict]):
        """Lo que ya cubre una franja de hoy que empezó o pasó (para no repetirlo en las siguientes)."""
        for it in items:
            x = next((y for y in self.items if y["b"]["id"] == it.get("id")), None)
            if not x:
                continue
            if x["ses"] > 1 and x["ses_rest"] > 1:
                x["ses_rest"] -= 1
            else:
                self.items.remove(x)

    def modulo_actual(self) -> str | None:
        return self.items[0]["b"]["modulo"] if self.items else None

    def tomar(self) -> list[dict]:
        """El contenido de una franja: una sesión de un bloque largo, o varios bloques cortos."""
        if not self.items:
            return []
        x = self.items[0]
        if x["ses"] > 1:
            n = x["ses"] - x["ses_rest"] + 1
            x["ses_rest"] -= 1
            if x["ses_rest"] <= 0:
                self.items.pop(0)
            return [{"id": x["b"]["id"], "sesion": n, "de": x["ses"], "min": round(x["h"] / x["ses"] * 60)}]
        out, total = [], 0.0
        while self.items and self.items[0]["ses"] == 1:
            h = self.items[0]["h"]
            if out and total + h > TOPE_H:
                break
            out.append({"id": self.items[0]["b"]["id"], "min": round(h * 60)})
            total += h
            self.items.pop(0)
            if total >= FRANJA_H - 0.15:
                break
        return out


def _sesiones_hechas(bloque_id: int) -> int:
    r = pdb.fila("SELECT COUNT(*) AS n FROM bloques_dia WHERE estudio_bloque_id = ? AND franja_tipo = 'estudio' "
                 "AND (estado IN ('hecho', 'parcial') OR verificado IN ('si', 'parcial'))", (bloque_id,))
    return int(r["n"]) if r else 0


# ── Rotación de la secundaria (2 módulos de Backend : 1 de Servidores) ─────

def _rotacion() -> dict:
    return dict(pdb.ajuste("estudio_rotacion") or {})


def _secundaria_actual(colas: dict[int, Cola], estado: dict) -> dict | None:
    """Ruta secundaria que toca. `estado` se modifica (en la simulación) cuando cambia el módulo."""
    sec, comp = _por_papel("secundaria"), _por_papel("complemento")
    if not sec and not comp:
        return None
    if sec and _coursera_activo(sec["id"]):
        return sec                                     # Coursera pago: se aprovecha, siempre Backend
    if not sec or not comp:
        return sec or comp
    turno = estado.get("papel") or "secundaria"
    ruta = sec if turno == "secundaria" else comp
    cola = colas.setdefault(ruta["id"], Cola(ruta["id"]))
    mod = cola.modulo_actual()
    if estado.get("ruta_id") != ruta["id"]:
        estado.update({"papel": turno, "ruta_id": ruta["id"], "modulo": mod, "hechos": 0})
    elif mod != estado.get("modulo"):
        estado["hechos"] = int(estado.get("hechos", 0)) + 1          # terminó un módulo
        estado["modulo"] = mod
        if estado["hechos"] >= ROTACION[turno] or mod is None:
            otro = "complemento" if turno == "secundaria" else "secundaria"
            r2 = comp if otro == "complemento" else sec
            c2 = colas.setdefault(r2["id"], Cola(r2["id"]))
            estado.update({"papel": otro, "ruta_id": r2["id"], "modulo": c2.modulo_actual(), "hechos": 0})
            return r2
    return ruta


def _actualizar_rotacion_real():
    """Con el avance real (no simulado), guarda en qué turno va la rotación."""
    estado = _rotacion()
    _secundaria_actual({}, estado)
    pdb.guardar_ajuste("estudio_rotacion", estado)


# ── Asignación de las franjas ─────────────────────────────

def _cuota(d: date) -> int:
    """Franjas de estudio para ese día: lo que falta de la meta semanal repartido en los días laborales que quedan."""
    lunes = d - timedelta(days=d.weekday())
    previas = pdb.fila("SELECT COUNT(*) AS n FROM bloques_dia WHERE clave = 'trabajo' AND franja_tipo = 'estudio' "
                       "AND fecha >= ? AND fecha < ? AND estado NOT IN ('omitido', 'reemplazado')",
                       (lunes.isoformat(), d.isoformat()))["n"]
    dias = sum(1 for i in range((lunes + timedelta(days=6) - d).days + 1) if _laboral(d + timedelta(days=i)))
    falta = max(0, meta_semanal() - int(previas))
    return math.ceil(falta / dias) if dias else 0


def _texto_items(items: list[dict]) -> tuple[str, str]:
    """(módulo principal, descripción) de lo que se estudia en una franja."""
    lineas, modulo = [], ""
    for it in items:
        b = pdb.fila("SELECT * FROM estudio_bloques WHERE id = ?", (it["id"],))
        if not b:
            continue
        modulo = modulo or b["modulo"]
        ses = f" (sesión {it['sesion']}/{it['de']})" if it.get("de") else ""
        desde = f" — siga desde {b['avance'].replace('hasta ', '', 1)}" if b.get("avance") and \
            b["estado"] == "en_curso" and not b["avance"].startswith("sesión") else ""
        lineas.append(f"• {b['modulo']} → {b['bloque']}{ses} · ~{it['min']} min{desde}")
        if b.get("url"):
            lineas.append(f"  {b['url'].split(';')[0].strip()}")
    return modulo, "\n".join(lineas)


def asignar_rango(desde: date, hasta: date) -> list[int]:
    """Decide trabajo/estudio y el contenido de cada franja desde `desde` hasta `hasta`. Devuelve los ids cambiados."""
    init()
    es.init()
    principal = _por_papel("principal")
    colas: dict[int, Cola] = {}
    rot = _rotacion()
    datacamp_obj = pdb.fila("SELECT id FROM objetivos WHERE nombre = 'DataCamp' AND activo = 1")
    ahora = pdb.ahora()
    cambiados: list[int] = []
    d = desde
    while d <= hasta:
        if _laboral(d):
            cambiados += _asignar_dia(d, principal, colas, rot, datacamp_obj["id"] if datacamp_obj else None, ahora)
        d += timedelta(days=1)
    return cambiados


def _asignar_dia(d, principal, colas, rot, datacamp_obj, ahora) -> list[int]:
    filas = _franjas(d)
    if not filas:
        return []
    elecciones = {e["hora"]: e for e in pdb.filas("SELECT * FROM estudio_eleccion WHERE fecha = ?", (d.isoformat(),))}

    def fija(f):       # ya empezó o pasó: no se toca
        return f["estado"] not in VIVOS or (d == ahora.date() and _fin(f["hora"], f["duracion"]) <= ahora.strftime("%H:%M"))

    descansos = [f for f in filas if f.get("franja_tipo") == "descanso" or
                 (elecciones.get(f["hora"]) or {}).get("tipo") == "descanso"]
    n = min(_cuota(d), max(0, len(filas) - len(descansos) - MIN_TRABAJO_DIA))   # el descanso no le quita trabajo
    tipo: dict[int, str] = {}
    for f in filas:
        if fija(f):
            tipo[f["id"]] = f.get("franja_tipo") or "trabajo"
        elif f["hora"] in elecciones:
            tipo[f["id"]] = elecciones[f["hora"]]["tipo"]
    faltan = n - sum(1 for t in tipo.values() if t == "estudio")
    for f in filas:                                   # lo que falta: las primeras franjas libres (mente fresca)
        if f["id"] in tipo:
            continue
        tipo[f["id"]] = "estudio" if faltan > 0 else "trabajo"
        faltan -= tipo[f["id"]] == "estudio"

    estudio = [f for f in filas if tipo[f["id"]] == "estudio"]
    n_p = max(1, round(len(estudio) * PARTE_PRINCIPAL)) if estudio and principal else 0
    n_s = len(estudio) - n_p
    cambiados, ultima, primera_trabajo = [], None, True
    for f in filas:
        t = tipo[f["id"]]
        if fija(f):
            if t == "trabajo":
                primera_trabajo = False
            if t == "estudio" and f.get("ruta_id") and f["estado"] not in ("omitido", "reemplazado"):
                c = colas.setdefault(f["ruta_id"], Cola(f["ruta_id"]))
                if not (f["estado"] in ("hecho", "parcial") or f.get("verificado") in ("si", "parcial")):
                    try:
                        c.consumir(json.loads(f.get("estudio_items") or "[]"))
                    except Exception:
                        pass
                elif not any(it.get("de") for it in json.loads(f.get("estudio_items") or "[]")):
                    c.consumir(json.loads(f.get("estudio_items") or "[]"))
                ultima = "p" if principal and f["ruta_id"] == principal["id"] else "s"
                n_p, n_s = (n_p - 1, n_s) if ultima == "p" else (n_p, n_s - 1)
            continue
        e = elecciones.get(f["hora"]) or {}
        if t == "descanso":
            nuevo = {"titulo": "Descanso antes del almuerzo", "emoji": "☕", "franja_tipo": "descanso",
                     "ruta_id": f.get("ruta_id"), "estudio_bloque_id": None, "estudio_items": "", "proyecto": "",
                     "descripcion": "Descanse de lo que lleva del día: estírese, tome agua, camine. Sin pantallas "
                                    "si puede.", "objetivo_id": None, "modo": None, "verificar": None,
                     "color": "salud"}
        elif t == "trabajo":
            proy = e.get("proyecto") or ""
            nuevo = {"titulo": f"Trabajo · {proy}" if proy else "Trabajo", "emoji": "💼", "franja_tipo": "trabajo",
                     "ruta_id": None, "estudio_bloque_id": None, "estudio_items": "", "proyecto": proy,
                     "descripcion": f"Proyecto: {proy}" if proy else "", "objetivo_id": None, "modo": None,
                     "verificar": "noche" if primera_trabajo else None, "color": "sistema"}
            primera_trabajo = False
        else:
            ruta = _ruta(e.get("ruta_id")) if e.get("ruta_id") else None
            if not ruta:
                usar_p = n_p > 0 and (ultima != "p" or n_s <= 0)
                ruta = principal if usar_p else _secundaria_actual(colas, rot)
                ruta = ruta or principal
            if principal and ruta and ruta["id"] == principal["id"]:
                n_p -= 1; ultima = "p"
            else:
                n_s -= 1; ultima = "s"
            cola = colas.setdefault(ruta["id"], Cola(ruta["id"])) if ruta else None
            items = cola.tomar() if cola else []
            modulo, desc = _texto_items(items)
            nombre = ruta["nombre"] if ruta else "Estudio"
            nuevo = {"titulo": nombre, "emoji": _emoji(ruta), "franja_tipo": "estudio",
                     "ruta_id": ruta["id"] if ruta else None,
                     "estudio_bloque_id": items[0]["id"] if items else None,
                     "estudio_items": json.dumps(items), "proyecto": "",
                     "descripcion": desc or f"Sin pendientes en {nombre} con las fuentes activas: repase lo último.",
                     "objetivo_id": datacamp_obj if principal and ruta and ruta["id"] == principal["id"] else None,
                     "modo": "estudio", "verificar": None, "color": "estudio"}
        if any((f.get(k) or None) != (v or None) for k, v in nuevo.items()):
            pdb.ejecutar(f"UPDATE bloques_dia SET {', '.join(k + ' = ?' for k in nuevo)} WHERE id = ?",
                         (*nuevo.values(), f["id"]))
            cambiados.append(f["id"])
    return cambiados


async def asignar_y_sincronizar(desde: date, hasta: date) -> list[int]:
    ids = asignar_rango(desde, hasta)
    if ids:
        try:
            from . import planificador as pl
            sinc = [i for i in ids if pl._toca_calendario(i)]
            if sinc:
                await pl.sincronizar_eventos(sinc)
        except Exception as e:
            print(f"⚠️ No pude actualizar las franjas en el calendario: {e!r}")
    return ids


def _sincronizar_luego(ids: list[int]):
    """Escribe en Google Calendar los cambios, en segundo plano (si hay un loop corriendo)."""
    import asyncio
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    from . import planificador as pl
    sinc = sorted({i for i in ids if pl._toca_calendario(i)})
    if sinc:
        loop.create_task(pl.sincronizar_eventos(sinc))


def semana_desde(d: date) -> tuple[date, date]:
    return d, d - timedelta(days=d.weekday()) + timedelta(days=6)


# ── Cambiar una franja por mensaje ────────────────────────

def _franja_objetivo(d: date, cual: str, hora: str | None) -> dict | None:
    filas = [f for f in _franjas(d) if f["estado"] in VIVOS or f["estado"] == "iniciado"]
    ahora = pdb.ahora().strftime("%H:%M")
    if hora:
        return next((f for f in filas if f["hora"] <= hora < _fin(f["hora"], f["duracion"])), None) or \
            next((f for f in filas if f["hora"] >= hora), None)
    actual = next((f for f in filas if f["hora"] <= ahora < _fin(f["hora"], f["duracion"])), None)
    futuras = [f for f in filas if f["hora"] > ahora]
    if cual in ("siguiente", "proxima"):
        return futuras[0] if futuras else None
    return actual or (futuras[0] if futuras else None)


def _elegir(f: dict, tipo: str, ruta: dict | None = None, proyecto: str = "") -> str:
    pdb.ejecutar("INSERT OR REPLACE INTO estudio_eleccion (fecha, hora, tipo, ruta_id, proyecto) VALUES (?,?,?,?,?)",
                 (f["fecha"], f["hora"], tipo, ruta["id"] if ruta else None, proyecto))
    if f["estado"] == "iniciado":                      # ya arrancó: se cambia igual (lo pidió el señor)
        pdb.ejecutar("UPDATE bloques_dia SET estado = 'pendiente' WHERE id = ?", (f["id"],))
    d = date.fromisoformat(f["fecha"])
    ids = asignar_rango(d, semana_desde(d)[1])
    _sincronizar_luego(ids + [f["id"]])
    if f["estado"] == "iniciado":
        pdb.ejecutar("UPDATE bloques_dia SET estado = 'iniciado' WHERE id = ?", (f["id"],))
    g = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (f["id"],))
    rango = f"{_h12(g['hora'])} – {_h12(_fin(g['hora'], g['duracion']))}"
    cola = f"\n{g['descripcion']}" if g.get("descripcion") else ""
    return f"Listo, señor: la franja de {rango} queda para {g.get('emoji') or ''} {g['titulo']}.{cola}"


def _proyecto_en(texto: str) -> str:
    t = es._norm(texto)
    for p in sorted(proyectos(), key=len, reverse=True):
        if es._norm(p) in t:
            return p
    return ""


def cambiar_por_id(bd_id: int, tipo: str) -> str:
    f = pdb.fila("SELECT * FROM bloques_dia WHERE id = ? AND clave = 'trabajo'", (bd_id,))
    if not f:
        return "Esa franja ya no está en el horario."
    return _elegir(f, "estudio" if tipo == "estudio" else "trabajo")


# ── Descanso antes del almuerzo (2 por semana) ───────────

DESCANSOS_SEMANA = 2


def es_pre_almuerzo(f: dict) -> bool:
    """La franja que termina justo cuando empieza el almuerzo (la de las 12 m.)."""
    if f.get("clave") != "trabajo" or f["hora"] < "11:00":
        return False
    alm = pdb.fila("SELECT hora FROM bloques_dia WHERE fecha = ? AND clave = 'almuerzo_comer' AND estado NOT IN "
                   "('omitido', 'reemplazado')", (f["fecha"],))
    if not alm:
        return False
    h, m = map(int, alm["hora"].split(":"))
    fh, fm = map(int, _fin(f["hora"], f["duracion"]).split(":"))
    return 0 <= (h * 60 + m) - (fh * 60 + fm) <= 10


def descansos_restantes(d: date | None = None) -> int:
    d = d or pdb.hoy()
    lunes = d - timedelta(days=d.weekday())
    usados = pdb.fila("SELECT COUNT(*) AS n FROM bloques_dia WHERE clave = 'trabajo' AND franja_tipo = 'descanso' "
                      "AND fecha BETWEEN ? AND ? AND estado NOT IN ('reemplazado')",
                      (lunes.isoformat(), (lunes + timedelta(days=6)).isoformat()))["n"]
    return max(0, DESCANSOS_SEMANA - int(usados))


def oferta_descanso(b: dict) -> dict | None:
    """El aviso de la franja de las 12: «¿bloque o descanso antes del almuerzo?» (si le quedan descansos)."""
    if not es_pre_almuerzo(b) or b.get("franja_tipo") == "descanso":
        return None
    n = descansos_restantes(date.fromisoformat(b["fecha"]))
    if n <= 0:
        return None
    que = "estudio" if b.get("franja_tipo") == "estudio" else "trabajo"
    cola = (f"\n📋 {b['descripcion']}" if b.get("descripcion") and que == "estudio" else "")
    return {"texto": f"🕗 Son las {_h12(b['hora'])}: {b.get('emoji') or ''} {b['titulo']}.{cola}\n"
                     f"Señor, ¿desea realizar el bloque de {que} o tomar el descanso antes del almuerzo? "
                     f"Le {'quedan' if n > 1 else 'queda'} {n} descanso{'s' if n > 1 else ''} esta semana.",
            "botones": [[{"texto": f"▶️ Hacer el bloque de {que}", "data": f"blq:{b['id']}:empezar"},
                         {"texto": "☕ Descanso", "data": f"est:desc:{b['id']}"}]]}


def tomar_descanso(bd_id: int) -> str:
    f = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bd_id,))
    if not f or not es_pre_almuerzo(f):
        return "El descanso es solo para la franja antes del almuerzo, señor."
    if f.get("franja_tipo") == "descanso":
        return "Ya está en su descanso antes del almuerzo. ☕"
    if f["estado"] not in VIVOS:
        return "Ese bloque ya arrancó o pasó; el descanso queda para otro día."
    d = date.fromisoformat(f["fecha"])
    n = descansos_restantes(d)
    if n <= 0:
        return f"Ya usó sus {DESCANSOS_SEMANA} descansos de esta semana, señor. Se renuevan el lunes."
    era_estudio = f.get("franja_tipo") == "estudio"
    ruta = _ruta(f.get("ruta_id")) if era_estudio else None
    pdb.ejecutar("INSERT OR REPLACE INTO estudio_eleccion (fecha, hora, tipo, ruta_id, proyecto) VALUES (?,?,?,?,?)",
                 (f["fecha"], f["hora"], "descanso", f.get("ruta_id"), ""))
    ids = asignar_rango(d, semana_desde(d)[1])
    _sincronizar_luego(ids + [f["id"]])
    fin = _h12(_fin(f["hora"], f["duracion"]))
    texto = (f"☕ Listo, señor: descanso hasta las {fin}{'' if fin.endswith('.') else '.'} Le {'queda' if n - 1 == 1 else 'quedan'} {n - 1} "
             f"descanso{'' if n - 1 == 1 else 's'} esta semana.")
    if era_estudio:
        quedan_laborales = any(_laboral(d + timedelta(days=i)) for i in range(1, 7 - d.weekday()))
        if quedan_laborales:
            texto += f" El estudio de {ruta['nombre'] if ruta else 'esta franja'} no se pierde: lo repongo en las franjas de los próximos días."
        else:
            texto += " " + _reponer_en_fin_de_semana(f, ruta, d)
    return texto


def _reponer_en_fin_de_semana(f: dict, ruta: dict | None, d: date) -> str:
    """Viernes (o último día laboral): el estudio del descanso va al sábado en la tarde, tranquilo y sin avisos."""
    from . import horario_reglas as rg
    from .planificador import h12
    sab = d + timedelta(days=1)
    dur = int(f["duracion"])
    t = _libre_tarde(sab, dur)
    if t is None:
        return "No encontré espacio el sábado en la tarde; esa franja de estudio se pierde."
    nombre = ruta["nombre"] if ruta else "Estudio"
    obj = None
    if ruta and _por_papel("principal") and ruta["id"] == _por_papel("principal")["id"]:
        o = pdb.fila("SELECT id FROM objetivos WHERE nombre = 'DataCamp' AND activo = 1")
        obj = o["id"] if o else None
    hora = f"{t // 60:02d}:{t % 60:02d}"
    pdb.ejecutar("INSERT INTO bloques_dia (bloque_id, fecha, titulo, objetivo_id, hora, hora_plan, duracion, modo, "
                 "clave, tipo, emoji, color, minima, origen, verificado, verificar, fijo, descripcion, ruta_id) "
                 "VALUES (NULL,?,?,?,?,?,?, 'estudio', 'estudio_repuesto', 'semanal', ?, 'estudio', '', 'extra', '', "
                 "'noche', 1, ?, ?)",
                 (sab.isoformat(), f"{nombre} (repuesto del descanso del {_dia_nombre(d)})", obj, hora, hora, dur,
                  _emoji(ruta), f.get("descripcion") or "", ruta["id"] if ruta else None))
    c = rg.Cambios()
    rg.limpiar_huecos(sab, t, t + dur, c)
    c.sync()
    return (f"El estudio no se pierde: lo pasé al sábado a las {h12(hora)} ({nombre}), sin avisos; "
            "si le provoca, lo hace.")


def _dia_nombre(d: date) -> str:
    return ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"][d.weekday()]


def _libre_tarde(d: date, dur: int, desde: str = "14:00", hasta: str = "19:30") -> int | None:
    """Primer espacio libre de `dur` min en la tarde de `d` (sin cruzarse con nada; los huecos ceden)."""
    from . import horario_reglas as rg
    ocupado = [rg.intervalo(x) for x in rg.activos(d) if x.get("tipo") != "hueco"]
    h, m = map(int, desde.split(":"))
    t, fin = h * 60 + m, int(hasta[:2]) * 60 + int(hasta[3:])
    t = (t + 4) // 5 * 5
    while t + dur <= fin:
        choque = next((z for a, z in ocupado if a < t + dur and t < z), None)
        if choque is None:
            return t
        t = (choque + 4) // 5 * 5
    return None


# ── Proyectos e intensidad ────────────────────────────────

def agregar_proyecto(nombre: str) -> str:
    nombre = nombre.strip(" .«»\"'")
    ps = proyectos()
    if any(es._norm(p) == es._norm(nombre) for p in ps):
        return f"«{nombre}» ya está en sus proyectos."
    ps.append(nombre)
    pdb.guardar_ajuste("estudio_proyectos", ps)
    return f"✅ Proyecto «{nombre}» agregado. Proyectos: {', '.join(ps)}."


def quitar_proyecto(nombre: str) -> str:
    ps = [p for p in proyectos() if es._norm(p) != es._norm(nombre)]
    if len(ps) == len(proyectos()):
        return f"No encontré el proyecto «{nombre}»."
    pdb.guardar_ajuste("estudio_proyectos", ps)
    return f"Listo, quité «{nombre}». Proyectos: {', '.join(ps) or 'ninguno'}."


def cambiar_intensidad(nivel: str) -> str:
    nivel = {"maxima": "maximo", "alto": "intenso", "alta": "intenso", "media": "normal", "medio": "normal"}.get(nivel, nivel)
    if nivel not in META_SEMANAL:
        return "Los niveles son: normal, intenso o máximo."
    pdb.guardar_ajuste("estudio_intensidad", nivel)
    hoy = pdb.hoy()
    _sincronizar_luego(asignar_rango(hoy, semana_desde(hoy)[1]))
    return (f"✅ Nivel {nivel.replace('maximo', 'máximo')}: {META_SEMANAL[nivel]} franjas de estudio a la semana "
            f"(~{META_SEMANAL[nivel] * FRANJA_H:g} h). Ajusté las franjas que quedan de esta semana.")


# ── «Para hoy tiene…» ─────────────────────────────────────

def para_hoy(d: date | None = None, con_botones: bool = True) -> dict:
    d = d or pdb.hoy()
    filas = _franjas(d)
    if not filas:
        return {"texto": "Hoy no tiene franjas de trabajo/estudio.", "botones": []}
    lineas, botones = [], []
    for f in filas:
        rango = f"{_h12(f['hora'])} – {_h12(_fin(f['hora'], f['duracion']))}"
        lineas.append(f"{rango} {f.get('emoji') or ''} {f['titulo']}")
        if f.get("franja_tipo") == "estudio" and f.get("descripcion"):
            lineas += ["   " + x for x in f["descripcion"].splitlines() if not x.strip().startswith("http")]
        if con_botones and f["estado"] in VIVOS:
            otro = "trabajo" if f.get("franja_tipo") == "estudio" else "estudio"
            botones.append([{"texto": f"🔁 {_h12(f['hora'])} → {'💼 Trabajo' if otro == 'trabajo' else '📘 Estudio'}",
                             "data": f"est:fr:{f['id']}:{otro}"}])
    n = sum(1 for f in filas if f.get("franja_tipo") == "estudio")
    cab = f"📋 Para hoy tiene {len(filas)} franjas ({n} de estudio, {len(filas) - n} de trabajo):"
    pie = ("\nPara cambiar una: «Jarvis, en esta franja voy a estudiar servidores» o «la franja de las 10 es de "
           "trabajo en SolidarIA».")
    return {"texto": "\n".join([cab, *lineas]) + pie, "botones": botones}


# ── Etapa 3: recall de las 7:45 a. m. ─────────────────────

def _dia_laboral_anterior(d: date) -> date | None:
    for i in range(1, 8):
        x = d - timedelta(days=i)
        if _laboral(x):
            return x
    return None


def estudiado_el(d: date) -> list[dict]:
    """Bloques del CSV estudiados ese día: franjas de estudio hechas/empezadas y bloques marcados hechos ese día."""
    ids: list[int] = []
    for f in pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND franja_tipo = 'estudio' AND "
                       "(estado IN ('hecho', 'parcial', 'iniciado') OR verificado IN ('si', 'parcial'))",
                       (d.isoformat(),)):
        try:
            ids += [it["id"] for it in json.loads(f.get("estudio_items") or "[]")]
        except Exception:
            pass
    ids += [b["id"] for b in pdb.filas("SELECT id FROM estudio_bloques WHERE fin = ?", (d.isoformat(),))]
    try:                                              # lo anotado en la bitácora (etapa 5)
        ids += [b["bloque_id"] for b in pdb.filas("SELECT bloque_id FROM estudio_bitacora WHERE fecha = ? AND accion IN "
                                                  "('hecho', 'avance', 'sesion') AND bloque_id IS NOT NULL",
                                                  (d.isoformat(),))]
    except Exception:
        pass
    vistos, out = set(), []
    for i in ids:
        if i in vistos:
            continue
        vistos.add(i)
        b = pdb.fila("SELECT * FROM estudio_bloques WHERE id = ?", (i,))
        if b:
            out.append(b)
    return out


def preguntas(bloques: list[dict], n: int = 3) -> list[str]:
    qs: list[str] = []
    for b in bloques:
        for q in re.split(r"\s*\|\s*", b.get("preguntas") or ""):
            if q.strip() and len(qs) < n:
                qs.append(q.strip())
    if len(qs) < n and bloques:                      # DataCamp no trae preguntas: unas genéricas
        b = bloques[0]
        lecc = [x.strip() for x in (b.get("lecciones") or "").split("|") if x.strip()]
        genericas = [f"Sin mirar: explique con sus palabras de qué trata «{b['bloque']}».",
                     f"¿Qué comando, función o concepto clave vio en «{lecc[0] if lecc else b['bloque']}» y para qué sirve?",
                     "¿Dónde lo aplicaría en SolidarIA o en su trabajo? Escriba un ejemplo corto."]
        qs += genericas[:n - len(qs)]
    return qs


def refuerzos_pendientes() -> list[dict]:
    return pdb.filas("SELECT * FROM estudio_refuerzos WHERE estado = 'pendiente' ORDER BY id")


def agregar_refuerzo(tema: str) -> str:
    tema = tema.strip(" .«»\"'")
    if not tema:
        return "¿Qué tema debo anotar para reforzar?"
    d = _dia_laboral_anterior(pdb.hoy()) or pdb.hoy()
    bl = estudiado_el(d)
    pdb.ejecutar("INSERT INTO estudio_refuerzos (fecha, ruta_id, estudio_bloque_id, tema, creado) VALUES (?,?,?,?,?)",
                 (pdb.hoy().isoformat(), bl[0]["ruta_id"] if bl else None, bl[0]["id"] if bl else None, tema,
                  pdb.ahora().isoformat(timespec="seconds")))
    if pdb.fila("SELECT fecha FROM estudio_recall WHERE fecha = ?", (pdb.hoy().isoformat(),)):
        pdb.ejecutar("UPDATE estudio_recall SET estado = 'fallo' WHERE fecha = ?", (pdb.hoy().isoformat(),))
    n = len(refuerzos_pendientes())
    return f"📌 Anotado para reforzar: «{tema}». Tiene {n} refuerzo{'s' if n != 1 else ''} pendiente{'s' if n != 1 else ''}."


def reforzado(ref_id: int) -> str:
    r = pdb.fila("SELECT * FROM estudio_refuerzos WHERE id = ?", (ref_id,))
    if not r:
        return "No encontré ese refuerzo."
    pdb.ejecutar("UPDATE estudio_refuerzos SET estado = 'reforzado' WHERE id = ?", (ref_id,))
    return f"✅ «{r['tema']}» reforzado."


def recall(accion: str) -> str:
    hoy = pdb.hoy().isoformat()
    estado = {"ok": "hecho", "saltar": "saltado", "fallo": "fallo"}[accion]
    pdb.ejecutar("INSERT INTO estudio_recall (fecha, estado) VALUES (?, ?) ON CONFLICT(fecha) DO UPDATE SET estado = ?",
                 (hoy, estado, estado))
    b = pdb.fila("SELECT * FROM bloques_dia WHERE fecha = ? AND clave = 'recall' AND estado IN ('pendiente', "
                 "'pospuesto', 'reprogramado', 'iniciado')", (hoy,))
    if b:
        pdb.ejecutar("UPDATE bloques_dia SET estado = ?, verificado = ? WHERE id = ?",
                     ("hecho" if accion != "saltar" else "omitido", "si" if accion != "saltar" else "",
                      b["id"]))
    if accion == "ok":
        return "✅ Recall hecho. ¡Buen arranque, señor!"
    if accion == "saltar":
        return "⏭️ Sin recall hoy. Arrancamos con la primera franja."
    return ("¿Qué falló? Escríbame «fallé en …» (o «refuerzo: …») con el tema, y lo anoto para reforzarlo. "
            "Puede anotar varios.")


def mensaje_manana(d: date | None = None) -> dict | None:
    """7:45 a. m. en días laborales: recall opcional + refuerzos + «Para hoy tiene…»."""
    init()
    d = d or pdb.hoy()
    if not _laboral(d):
        return None
    _sincronizar_luego(asignar_rango(d, semana_desde(d)[1]))
    _actualizar_rotacion_real()
    ant = _dia_laboral_anterior(d)
    bloques = estudiado_el(ant) if ant else []
    partes = ["🧠 Buenos días, señor. Recall opcional (15 min, hágalo a mano y sin mirar):"]
    if bloques:
        cuando = ("Ayer" if ant == d - timedelta(days=1) else
                  "El viernes" if ant.weekday() == 4 else "El último día laboral")
        partes.append(f"{cuando} estudió:")
        partes += [f"• {b['modulo']} → {b['bloque']}" for b in bloques[:5]]
        partes.append("Preguntas:")
        partes += [f"{i}. {q}" for i, q in enumerate(preguntas(bloques), 1)]
    else:
        ult = pdb.fila("SELECT * FROM estudio_bloques WHERE estado = 'hecho' AND fin IS NOT NULL ORDER BY fin DESC, "
                       "orden DESC LIMIT 1")
        partes.append("No tengo confirmado estudio del día laboral anterior." +
                      (f" Si quiere, repase lo último que terminó: {ult['modulo']} → {ult['bloque']}." if ult else ""))
    refs = refuerzos_pendientes()
    if refs:
        partes.append("📌 Por reforzar: " + " · ".join(r["tema"] for r in refs[:5]))
    try:
        from .estudio_avance import conceptos_pendientes
        cps = conceptos_pendientes()
        if cps:
            partes.append("❓ Conceptos por aclarar: " + " · ".join(c["concepto"] for c in cps[:5]))
    except Exception:
        pass
    ph = para_hoy(d)
    partes += ["", ph["texto"]]
    botones = [[{"texto": "✅ Hice el recall", "data": "est:ok"}, {"texto": "⏭️ Saltar", "data": "est:saltar"},
                {"texto": "❌ Algo falló", "data": "est:fallo"}]]
    botones += [[{"texto": f"✔️ Reforcé: {r['tema'][:30]}", "data": f"est:ref:{r['id']}"}] for r in refs[:3]]
    botones += ph["botones"]
    pdb.ejecutar("INSERT OR IGNORE INTO estudio_recall (fecha, estado, bloques) VALUES (?, 'enviado', ?)",
                 (d.isoformat(), json.dumps([b["id"] for b in bloques])))
    return {"texto": "\n".join(partes), "botones": botones}


# ── Frases (atajo del chat) ───────────────────────────────

_RUTA_PAL = r"(datacamp|data camp|backend|back end|servidores?|bases? de datos|estudi(?:o|ar))"


def _hora(h: str, m: str | None, ampm: str | None) -> str:
    h_, m_ = int(h), int(m or 0)
    ampm = (ampm or "").replace(".", "").replace(" ", "")
    if ampm == "pm" and h_ < 12:
        h_ += 12
    elif not ampm and 1 <= h_ <= 6:
        h_ += 12                                         # «la de las 2» en horario laboral = 2 p. m.
    return f"{h_:02d}:{m_:02d}"


def manejar(texto: str) -> str | None:
    init()
    t = es._norm(texto)
    t = re.sub(r"^(?:jarvis )+", "", t)
    m = re.fullmatch(r"(?:nuevo proyecto|agrega(?:r)? (?:el )?proyecto|proyecto nuevo)[: ]+(.+)", t)
    if m:
        crudo = re.split(r"proyecto\s*(?:nuevo)?\s*:?\s*", texto, maxsplit=1, flags=re.I)[-1]
        return agregar_proyecto(crudo or m.group(1))
    m = re.fullmatch(r"(?:quita(?:r)?|elimina(?:r)?|borra(?:r)?) (?:el )?proyecto (.+)", t)
    if m:
        p = next((x for x in proyectos() if es._norm(x) == m.group(1)), m.group(1))
        return quitar_proyecto(p)
    if re.fullmatch(r"(?:mis |cuales son mis |que )?proyectos(?: tengo)?", t):
        return "Sus proyectos: " + (", ".join(proyectos()) or "ninguno") + "."
    m = re.fullmatch(r"(?:nivel|intensidad|ritmo) (?:de estudio )?(?:en )?(normal|intenso|maximo|maxima|alto|alta|medio|media)", t)
    if m:
        return cambiar_intensidad(m.group(1))
    m = re.fullmatch(r"(?:falle|me fallo|me costo|no recorde|no me acorde de|refuerzo|reforzar|tengo que reforzar)"
                     r"(?: en| con| de)?[: ]+(.+)", t)
    explicito = bool(re.match(r"(?:refuerzo|reforzar|tengo que reforzar)", t))
    recall_hoy = pdb.fila("SELECT fecha FROM estudio_recall WHERE fecha = ?", (pdb.hoy().isoformat(),))
    if m and (explicito or (recall_hoy and pdb.ahora().hour < 13)):
        crudo = re.split(r"(?:fall[eé]|fall[oó]|cost[oó]|record[eé]|acord[eé] de|refuerzo|reforzar)\s*(?:en|con|de)?\s*:?\s*",
                         texto, maxsplit=1, flags=re.I)[-1]
        return agregar_refuerzo(crudo or m.group(1))
    if re.fullmatch(r"(?:quiero |deseo |voy a )?(?:tomo |tomar |tomarme )?(?:el |mi |un )?descanso (?:antes del almuerzo|"
                    r"de las 12|del mediodia)|a las 12 (?:tomo el )?descanso|descanso a las 12", t):
        f = next((x for x in _franjas(pdb.hoy()) if es_pre_almuerzo(x)), None)
        return tomar_descanso(f["id"]) if f else "Hoy no hay franja antes del almuerzo, señor."
    if re.fullmatch(r"(?:que tengo |cuales son mis |mis )?franjas(?: de hoy)?|para hoy que tengo|que franjas tengo hoy", t):
        return para_hoy(con_botones=False)["texto"]
    if "franja" not in t:
        return None
    hora = None
    mh = re.search(r"(?:de las|a las) (\d{1,2})(?:[:.](\d{2}))?(?: ?(a\.? ?m\.?|p\.? ?m\.?))?", t)
    if mh:
        hora = _hora(mh.group(1), mh.group(2), mh.group(3))
    cual = "siguiente" if re.search(r"(?:siguiente|proxima) franja|franja (?:siguiente|que sigue)", t) else "esta"
    f = _franja_objetivo(pdb.hoy(), cual, hora)
    if not f:
        return "No encontré esa franja en el horario de hoy, señor."
    if re.search(r"trabaj|proyecto", t):
        return _elegir(f, "trabajo", proyecto=_proyecto_en(texto))
    for p in proyectos():
        if es._norm(p) in t:
            return _elegir(f, "trabajo", proyecto=p)
    mr = re.search(_RUTA_PAL.replace(r"|estudi(?:o|ar)", ""), t) or re.search(_RUTA_PAL, t)
    if mr:
        pal = mr.group(1)
        ruta = None
        if not pal.startswith("estudi"):
            ruta = es.ruta_por_nombre({"data camp": "datacamp", "back end": "backend", "servidor": "servidores",
                                       "base de datos": "servidores", "bases de datos": "servidores"}.get(pal, pal))
        return _elegir(f, "estudio", ruta=ruta)
    return None
