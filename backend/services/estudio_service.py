"""
backend/services/estudio_service.py — Fase ESTUDIO · Etapa 1: rutas de estudio desde CSV

Cada ruta (DataCamp, Backend, Servidores y BD…) es un CSV con su temario: Fase → Módulo → Bloque.
  · importar(): agrega una ruta nueva o actualiza una existente. Compara por ruta + módulo + bloque:
    agrega lo nuevo, actualiza lo que cambió y NUNCA borra avance (lo que ya no viene queda archivado).
    Siempre primero en modo «vista previa»; se aplica solo cuando el señor confirma.
  · Repetidos entre rutas (mismo curso y capítulo, por su enlace): se estudian una sola vez. Al marcar
    uno como hecho, sus copias en otras rutas quedan hechas también (sin sumar horas dos veces).
  · Fuentes con pago (Coursera, Udemy): «en espera» hasta que el señor las active; con fecha de vencimiento.
  · siguiente(): el bloque que toca en cada ruta (en orden, saltando lo hecho y lo de fuentes no activas).
Los CSV iniciales vienen en backend/estudio_inicial/ y se cargan solos la primera vez.
"""
import csv
import io
import re
import unicodedata
from datetime import date, timedelta
from pathlib import Path

from . import productividad_db as pdb

INICIALES = Path(__file__).resolve().parents[1] / "estudio_inicial"
PAPELES = ("principal", "secundaria", "complemento", "en_cola", "pausada", "terminada")
ESTADOS = ("pendiente", "en_curso", "hecho", "archivado")
HORAS_POR_DEFECTO = 0.33        # bloques sin horas en el CSV (p. ej. Amazon Athena)

ESQUEMA = """
CREATE TABLE IF NOT EXISTS estudio_rutas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL UNIQUE,
    papel TEXT NOT NULL DEFAULT 'complemento',
    color TEXT DEFAULT '',
    orden INTEGER DEFAULT 0,
    creada TEXT
);
CREATE TABLE IF NOT EXISTS estudio_fuentes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ruta_id INTEGER NOT NULL,
    fuente TEXT NOT NULL,
    requiere_pago INTEGER DEFAULT 0,
    estado TEXT NOT NULL DEFAULT 'activa',          -- activa | en_espera | vencida
    activa_hasta TEXT,
    UNIQUE (ruta_id, fuente)
);
CREATE TABLE IF NOT EXISTS estudio_bloques (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ruta_id INTEGER NOT NULL,
    clave TEXT NOT NULL,
    dup_clave TEXT DEFAULT '',
    orden INTEGER DEFAULT 0,
    fase TEXT DEFAULT '',
    grupo TEXT DEFAULT '',
    modulo TEXT DEFAULT '',
    bloque TEXT DEFAULT '',
    descripcion TEXT DEFAULT '',
    lecciones TEXT DEFAULT '',
    recursos TEXT DEFAULT '',
    url TEXT DEFAULT '',
    fuente TEXT DEFAULT '',
    requiere_pago INTEGER DEFAULT 0,
    tipo TEXT DEFAULT '',
    lenguaje TEXT DEFAULT '',
    horas REAL DEFAULT 0,
    sesiones INTEGER DEFAULT 1,
    preguntas TEXT DEFAULT '',
    estado_csv TEXT DEFAULT '',
    estado TEXT NOT NULL DEFAULT 'pendiente',
    cubierto INTEGER DEFAULT 0,
    avance TEXT DEFAULT '',
    horas_hechas REAL DEFAULT 0,
    inicio TEXT,
    fin TEXT,
    UNIQUE (ruta_id, clave)
);
"""

# Nombres de las fases de DataCamp (su CSV trae solo F1…F5)
FASES_DATACAMP = {"F1": "F1 · SQL y modelado", "F2": "F2 · Python, ingesta y AWS",
                  "F3": "F3 · Arquitectura moderna y streaming", "F4": "F4 · Gobernanza y seguridad",
                  "F5": "F5 · Plataformas: Databricks y Google Cloud"}
PAPEL_INICIAL = {"datacamp": "principal", "backend": "secundaria", "servidores y bases de datos": "complemento"}
COLOR_INICIAL = {"datacamp": "#22c55e", "backend": "#3b82f6", "servidores y bases de datos": "#f59e0b"}
FUENTES_CON_PAGO = {"coursera", "udemy"}


def init():
    with pdb.db() as con:
        con.executescript(ESQUEMA)


# ── Utilidades ─────────────────────────────────────────────

def _norm(t: str) -> str:
    t = unicodedata.normalize("NFD", (t or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9.]+", " ", t)).strip()


def _limpio_modulo(m: str) -> str:
    """Quita las marcas del CSV: «(DUPLICADO: ya en …)», «[track …]», «(variante …)», «(3 capítulos BONUS…)»."""
    m = re.sub(r"\(DUPLICADO[^)]*\)", "", m or "")
    m = re.sub(r"\[[^\]]*\]", "", m)
    m = re.sub(r"\((?:variante|\d+ cap[ií]tulos)[^)]*\)", "", m, flags=re.I)
    return re.sub(r"\s{2,}", " ", m).strip(" ·-")


def _url_base(u: str) -> str:
    u = (u or "").split(";")[0].strip().lower()
    u = re.sub(r"^https?://(www\.)?", "", u).rstrip("/")
    return re.sub(r"/(es|pt|de|fr)/", "/", u)


def _num(v, defecto=0.0) -> float:
    try:
        return float(str(v).replace(",", ".")) if str(v).strip() else defecto
    except ValueError:
        return defecto


def _si(v) -> int:
    return 1 if _norm(str(v)) in ("si", "yes", "true", "1") else 0


# ── Lectura del CSV (acepta el formato estándar y el de DataCamp) ─────────────

def leer_csv(texto: str, ruta: str | None = None) -> tuple[str, list[dict]]:
    """Devuelve (nombre_ruta, filas normalizadas)."""
    texto = texto.lstrip("﻿")
    filas = list(csv.DictReader(io.StringIO(texto)))
    if not filas:
        raise ValueError("El CSV está vacío.")
    cols = {c.strip().lower() for c in filas[0].keys() if c}
    datacamp = "plan_curso" in cols or "horas_estimadas_bloque" in cols
    if not datacamp and not {"modulo", "bloque"} <= cols:
        raise ValueError("No reconozco el formato: faltan las columnas «modulo» y «bloque».")
    nombre = (ruta or (filas[0].get("plan") or "").strip() or ("DataCamp" if datacamp else "")).strip()
    if not nombre:
        raise ValueError("No sé a qué ruta pertenece: falta la columna «plan» (o dígame el nombre de la ruta).")
    salida = []
    for i, f in enumerate(filas, 1):
        f = {(k or "").strip().lower(): (v or "").strip() for k, v in f.items()}
        if not f.get("bloque"):
            continue
        modulo_txt = f.get("modulo", "")
        duplicado = "DUPLICADO" in modulo_txt.upper() or f.get("estado", "").upper() == "DUPLICADO"
        modulo = _limpio_modulo(modulo_txt)
        if datacamp:
            fase = FASES_DATACAMP.get(f.get("fase", ""), f.get("fase", ""))
            fuente = f.get("plataforma", "DataCamp")
            horas = _num(f.get("horas_estimadas_bloque"), HORAS_POR_DEFECTO)
        else:
            fase = f.get("fase", "")
            fuente = f.get("fuente", "")
            horas = _num(f.get("horas_estimadas"), HORAS_POR_DEFECTO)
        fuente_base = _norm(fuente).split(" ")[0] if fuente else ""
        url = f.get("url_fuente", "")
        salida.append({
            "orden": int(_num(f.get("orden"), i)),
            "fase": fase,
            "grupo": _limpio_modulo(f.get("plan_curso", "")),
            "modulo": modulo,
            "bloque": f["bloque"],
            "descripcion": f.get("descripcion", ""),
            "lecciones": f.get("lecciones", ""),
            "recursos": f.get("recursos", ""),
            "url": url,
            "fuente": fuente,
            "requiere_pago": _si(f.get("requiere_pago")) or int(fuente_base in FUENTES_CON_PAGO),
            "tipo": f.get("tipo", ""),
            "lenguaje": f.get("lenguaje", ""),
            "horas": round(horas, 2),
            "sesiones": max(1, int(_num(f.get("sesiones_75min"), 1))),
            "preguntas": f.get("preguntas_recall", ""),
            "estado_csv": "DUPLICADO" if duplicado else f.get("estado", ""),
            "clave": f"{_norm(modulo)}|{_norm(f['bloque'])}",
            "dup_clave": f"{_url_base(url)}|{_norm(f['bloque'])}" if url else "",
        })
    # Orden real: por fase (en el orden en que aparecen ordenadas) y luego por el número del CSV
    fases = sorted({s["fase"] for s in salida}, key=_orden_fase)
    rango = {f: i for i, f in enumerate(fases)}
    salida.sort(key=lambda s: (rango[s["fase"]], s["orden"]))
    for i, s in enumerate(salida, 1):
        s["orden"] = i
    return nombre, salida


def _orden_fase(f: str):
    """«F2», «B3 …», «FASE 4 — …» ordenan por su número; lo que no tiene número (laboratorio) va al final."""
    m = re.search(r"(\d+)", f or "")
    return (0, int(m.group(1)), f) if m else (1, 0, f)


# ── Importar / actualizar ─────────────────────────────────

CAMPOS = ("orden", "fase", "grupo", "modulo", "bloque", "descripcion", "lecciones", "recursos", "url", "fuente",
          "requiere_pago", "tipo", "lenguaje", "horas", "sesiones", "preguntas", "estado_csv", "dup_clave")


def importar(texto: str, ruta: str | None = None, aplicar: bool = False) -> dict:
    """Vista previa (aplicar=False) o aplicación de un CSV. Nunca borra avance."""
    nombre, filas = leer_csv(texto, ruta)
    r = pdb.fila("SELECT * FROM estudio_rutas WHERE lower(nombre) = lower(?)", (nombre,))
    previos = {b["clave"]: b for b in pdb.filas("SELECT * FROM estudio_bloques WHERE ruta_id = ?", (r["id"],))} if r else {}
    nuevos, cambiados, iguales = [], [], []
    vistos = set()
    for f in filas:
        if f["clave"] in vistos:                       # misma fila repetida dentro del CSV
            f["clave"] += f"|{f['orden']}"
        vistos.add(f["clave"])
        p = previos.get(f["clave"])
        if not p:
            nuevos.append(f)
        elif any(str(p.get(c) if p.get(c) is not None else "") != str(f[c]) for c in CAMPOS if c != "orden") \
                or p["estado"] == "archivado":
            cambiados.append((p, f))
        else:
            iguales.append((p, f))
    archivar = [p for k, p in previos.items() if k not in vistos and p["estado"] != "archivado"]
    horas = round(sum(f["horas"] for f in filas if f["estado_csv"] != "DUPLICADO"), 1)
    resumen = {"ruta": nombre, "existe": bool(r), "bloques": len(filas), "nuevos": len(nuevos),
               "modificados": len(cambiados), "archivados": len(archivar), "sin_cambio": len(iguales),
               "repetidos": sum(1 for f in filas if f["estado_csv"] == "DUPLICADO"), "horas": horas,
               "fases": len({f["fase"] for f in filas}), "modulos": len({f["modulo"] for f in filas})}
    resumen["texto"] = _texto_resumen(resumen)
    if not aplicar:
        return resumen

    if not r:
        clave = _norm(nombre)
        n = pdb.fila("SELECT COUNT(*) AS n FROM estudio_rutas")["n"]
        rid = pdb.ejecutar("INSERT INTO estudio_rutas (nombre, papel, color, orden, creada) VALUES (?,?,?,?,?)",
                           (nombre, PAPEL_INICIAL.get(clave, "en_cola"), COLOR_INICIAL.get(clave, ""), n + 1,
                            pdb.hoy().isoformat()))
    else:
        rid = r["id"]
    with pdb.db() as con:
        for f in nuevos:
            con.execute(f"INSERT INTO estudio_bloques (ruta_id, clave, {', '.join(CAMPOS)}) VALUES "
                        f"(?, ?, {', '.join('?' for _ in CAMPOS)})", (rid, f["clave"], *[f[c] for c in CAMPOS]))
        for p, f in cambiados + iguales:               # el orden se actualiza siempre; el avance nunca se toca
            con.execute(f"UPDATE estudio_bloques SET {', '.join(c + ' = ?' for c in CAMPOS)}, "
                        "estado = CASE WHEN estado = 'archivado' THEN 'pendiente' ELSE estado END WHERE id = ?",
                        (*[f[c] for c in CAMPOS], p["id"]))
        for p in archivar:
            con.execute("UPDATE estudio_bloques SET estado = 'archivado' WHERE id = ?", (p["id"],))
        # Fuentes de la ruta: las de pago quedan en espera hasta que el señor las active
        for fuente, pago in {(f["fuente"], f["requiere_pago"]) for f in filas if f["fuente"]}:
            con.execute("INSERT OR IGNORE INTO estudio_fuentes (ruta_id, fuente, requiere_pago, estado) "
                        "VALUES (?,?,?,?)", (rid, fuente, pago, "en_espera" if pago else "activa"))
    _sincronizar_repetidos()
    resumen["aplicado"] = True
    resumen["texto"] = _texto_resumen(resumen)
    return resumen


def _texto_resumen(r: dict) -> str:
    accion = "Actualizar" if r["existe"] else "Agregar"
    t = (f"📚 {accion} ruta «{r['ruta']}»: {r['fases']} fases, {r['modulos']} módulos, {r['bloques']} bloques, "
         f"unas {r['horas']:g} h (sin contar repetidos).")
    if r["existe"]:
        t += f"\n+{r['nuevos']} nuevos · {r['modificados']} modificados · {r['archivados']} archivados · " \
             f"{r['sin_cambio']} sin cambio. Su avance se conserva."
    if r["repetidos"]:
        t += f"\n🔁 {r['repetidos']} bloques repetidos de otras rutas: se estudian una sola vez."
    if r.get("aplicado"):
        t = "✅ " + t[2:]
    return t


def _sincronizar_repetidos():
    """Si un bloque repetido ya está hecho en cualquier ruta, sus copias quedan hechas (cubierto=1, sin horas)."""
    hechos = {b["dup_clave"] for b in pdb.filas(
        "SELECT dup_clave FROM estudio_bloques WHERE dup_clave <> '' AND estado = 'hecho' AND cubierto = 0")}
    for d in hechos:
        pdb.ejecutar("UPDATE estudio_bloques SET estado = 'hecho', cubierto = 1, fin = COALESCE(fin, ?) "
                     "WHERE dup_clave = ? AND estado IN ('pendiente', 'en_curso')", (pdb.hoy().isoformat(), d))


# ── Carga inicial ─────────────────────────────────────────

def cargar_iniciales() -> list[str]:
    """La primera vez: importa los CSV de backend/estudio_inicial/ (DataCamp, Servidores, Backend)."""
    init()
    if pdb.ajuste("estudio_semilla"):
        return []
    hechos = []
    for nombre in ("datacamp.csv", "servidores.csv", "backend.csv"):
        p = INICIALES / nombre
        if p.exists():
            try:
                r = importar(p.read_text(encoding="utf-8-sig"), "DataCamp" if nombre == "datacamp.csv" else None,
                             aplicar=True)
                hechos.append(r["texto"])
            except Exception as e:
                print(f"⚠️ No pude importar {nombre}: {e!r}")
                return hechos
    pdb.guardar_ajuste("estudio_semilla", True)
    for t in hechos:
        print(t.replace("\n", " | "))
    return hechos


# ── Consultas ─────────────────────────────────────────────

def rutas() -> list[dict]:
    salida = []
    for r in pdb.filas("SELECT * FROM estudio_rutas ORDER BY CASE papel WHEN 'principal' THEN 0 WHEN 'secundaria' "
                       "THEN 1 WHEN 'complemento' THEN 2 ELSE 3 END, orden"):
        b = pdb.filas("SELECT estado, horas, estado_csv FROM estudio_bloques WHERE ruta_id = ? AND estado <> 'archivado'",
                      (r["id"],))
        propios = [x for x in b if x["estado_csv"] != "DUPLICADO"]      # los repetidos cuentan en su ruta original
        total = sum(x["horas"] for x in propios)
        hechas = sum(x["horas"] for x in propios if x["estado"] == "hecho")
        sig = siguiente(r["id"])
        salida.append({**r, "bloques": len(b), "hechos": sum(1 for x in b if x["estado"] == "hecho"),
                       "horas_total": round(total, 1), "horas_hechas": round(hechas, 1),
                       "avance_pct": round(100 * hechas / total) if total else 0,
                       "fuentes": fuentes(r["id"]), "siguiente": sig})
    return salida


def fuentes(ruta_id: int) -> list[dict]:
    _vencer_fuentes()
    return pdb.filas("SELECT fuente, requiere_pago, estado, activa_hasta FROM estudio_fuentes WHERE ruta_id = ? "
                     "ORDER BY requiere_pago, fuente", (ruta_id,))


def _fuentes_activas(ruta_id: int) -> set[str]:
    _vencer_fuentes()
    return {f["fuente"] for f in pdb.filas("SELECT fuente FROM estudio_fuentes WHERE ruta_id = ? AND estado = 'activa'",
                                           (ruta_id,))}


def _vencer_fuentes():
    hoy = pdb.hoy().isoformat()
    pdb.ejecutar("UPDATE estudio_fuentes SET estado = 'vencida' WHERE estado = 'activa' AND activa_hasta IS NOT NULL "
                 "AND activa_hasta < ?", (hoy,))


def siguiente(ruta_id: int, cuantos: int = 1) -> list[dict] | dict | None:
    """El bloque que toca en la ruta: el primero en orden que no está hecho y cuya fuente está activa.
    Lo que está «en curso» va primero."""
    activas = _fuentes_activas(ruta_id)
    cands = [b for b in pdb.filas("SELECT * FROM estudio_bloques WHERE ruta_id = ? AND estado IN ('en_curso', "
                                  "'pendiente') ORDER BY (estado = 'en_curso') DESC, orden", (ruta_id,))
             if not b["fuente"] or b["fuente"] in activas]
    # Lo de una fuente de pago activa (Coursera pagado) va antes que lo gratis: hay que aprovechar el mes
    pagas = [b for b in cands if b["requiere_pago"]]
    if pagas and not any(b["estado"] == "en_curso" for b in cands):
        cands = pagas + [b for b in cands if not b["requiere_pago"]]
    if cuantos == 1:
        return cands[0] if cands else None
    return cands[:cuantos]


def arbol(ruta_id: int) -> dict:
    """Ruta en árbol fase → módulo → bloques (para la página «Plan de estudio»)."""
    r = pdb.fila("SELECT * FROM estudio_rutas WHERE id = ?", (ruta_id,))
    if not r:
        return {}
    fases: dict = {}
    for b in pdb.filas("SELECT id, orden, fase, grupo, modulo, bloque, fuente, requiere_pago, horas, sesiones, estado, "
                       "cubierto, avance, url, recursos, estado_csv FROM estudio_bloques WHERE ruta_id = ? AND "
                       "estado <> 'archivado' ORDER BY orden", (ruta_id,)):
        f = fases.setdefault(b["fase"], {"fase": b["fase"], "modulos": {}, "horas": 0, "hechas": 0})
        m = f["modulos"].setdefault(b["modulo"], {"modulo": b["modulo"], "grupo": b["grupo"], "fuente": b["fuente"],
                                                  "bloques": [], "horas": 0, "hechas": 0})
        m["bloques"].append(b)
        if b["estado_csv"] != "DUPLICADO":
            m["horas"] += b["horas"]; f["horas"] += b["horas"]
            if b["estado"] == "hecho":
                m["hechas"] += b["horas"]; f["hechas"] += b["horas"]
    for f in fases.values():
        f["modulos"] = list(f["modulos"].values())
    return {**r, "fases": list(fases.values()), "fuentes": fuentes(ruta_id), "siguiente": siguiente(ruta_id)}


# ── Avance de un bloque (la Etapa 5 lo usa desde las franjas) ─────

def marcar(bloque_id: int, estado: str, avance: str = "") -> dict | None:
    """hecho | en_curso | pendiente. «Hecho» también deja hechas sus copias en otras rutas."""
    b = pdb.fila("SELECT * FROM estudio_bloques WHERE id = ?", (bloque_id,))
    if not b or estado not in ESTADOS:
        return None
    hoy = pdb.hoy().isoformat()
    pdb.ejecutar("UPDATE estudio_bloques SET estado = ?, avance = ?, cubierto = 0, inicio = COALESCE(inicio, ?), "
                 "fin = CASE WHEN ? = 'hecho' THEN ? ELSE NULL END WHERE id = ?",
                 (estado, avance if estado != "hecho" else "", hoy, estado, hoy, bloque_id))
    if estado == "hecho":
        _sincronizar_repetidos()
    return pdb.fila("SELECT * FROM estudio_bloques WHERE id = ?", (bloque_id,))


# ── Cambios de la ruta y de las fuentes ───────────────────

def ruta_por_nombre(texto: str) -> dict | None:
    t = _norm(texto)
    for r in pdb.filas("SELECT * FROM estudio_rutas"):
        n = _norm(r["nombre"])
        if t == n or t in n or n.split(" ")[0] == t.split(" ")[0]:
            return r
    return None


def activar_fuente(fuente: str, meses: int | None = None, ruta: str | None = None) -> str:
    """«Jarvis, activé Coursera por 2 meses»."""
    f = _norm(fuente)
    filas = [x for x in pdb.filas("SELECT ef.*, r.nombre FROM estudio_fuentes ef JOIN estudio_rutas r "
                                  "ON r.id = ef.ruta_id") if _norm(x["fuente"]).startswith(f)
             and (not ruta or _norm(ruta) in _norm(x["nombre"]))]
    if not filas:
        return f"No encontré la fuente «{fuente}» en ninguna ruta."
    hasta = (pdb.hoy() + timedelta(days=30 * meses)).isoformat() if meses else None
    for x in filas:
        pdb.ejecutar("UPDATE estudio_fuentes SET estado = 'activa', activa_hasta = ? WHERE id = ?", (hasta, x["id"]))
    rutas_txt = ", ".join(sorted({x["nombre"] for x in filas}))
    cola = f" hasta el {date.fromisoformat(hasta).strftime('%d/%m/%Y')}" if hasta else ""
    return (f"✅ {filas[0]['fuente']} activo{cola} en {rutas_txt}. Mientras esté pago, va primero dentro de la "
            "ruta para aprovecharlo.")


def pausar_fuente(fuente: str) -> str:
    f = _norm(fuente)
    nombre = ""
    for x in pdb.filas("SELECT * FROM estudio_fuentes"):
        if _norm(x["fuente"]).startswith(f) and x["estado"] == "activa":
            pdb.ejecutar("UPDATE estudio_fuentes SET estado = 'en_espera' WHERE id = ?", (x["id"],))
            nombre = x["fuente"]
    return (f"⏸️ {nombre} en pausa; su avance queda guardado." if nombre
            else f"{fuente.capitalize()} no estaba activo.")


def cambiar_papel(ruta: str, papel: str) -> str:
    r = ruta_por_nombre(ruta)
    if not r:
        return f"No encontré la ruta «{ruta}»."
    if papel not in PAPELES:
        return f"Papel no válido: use {', '.join(PAPELES)}."
    pdb.ejecutar("UPDATE estudio_rutas SET papel = ? WHERE id = ?", (papel, r["id"]))
    return f"Listo: «{r['nombre']}» queda como {papel}."


def resumen_texto() -> str:
    out = []
    for r in rutas():
        sig = r["siguiente"]
        sig_t = f"\n   ▶️ Sigue: {sig['modulo']} → {sig['bloque']}" if sig else "\n   ✅ Nada pendiente con las fuentes activas"
        espera = [f["fuente"] for f in r["fuentes"] if f["estado"] != "activa"]
        esp_t = f" · en espera: {', '.join(espera)}" if espera else ""
        out.append(f"📘 {r['nombre']} ({r['papel']}): {r['avance_pct']}% · {r['horas_hechas']:g}/{r['horas_total']:g} h"
                   f"{esp_t}{sig_t}")
    return "\n".join(out) or "Todavía no hay rutas de estudio cargadas."


# ── Frases (atajo del chat) ───────────────────────────────

_NUM = {"un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6}


async def manejar(texto: str, origen: str = "pc") -> dict | None:
    """«activé Coursera por 2 meses» · «pausa Coursera» · «¿cómo voy en el estudio?» · «¿qué sigue en DataCamp?»"""
    t = _norm(texto)
    t = re.sub(r"^(?:jarvis )+", "", t)
    from . import estudio_franjas                    # franjas, proyectos, intensidad y refuerzos (Etapas 2 y 3)
    r = estudio_franjas.manejar(texto)
    if not r:
        from . import estudio_guia                   # «siguiente paso» · «¿en qué paso voy?» · «nivel B» (Etapa 4)
        r = estudio_guia.manejar(texto)
    if r:
        return {"respuesta": r, "accion": None}
    m = re.fullmatch(r"(?:ya )?(?:active|activa|activar|pague|compre|empece|inicie) (?:el |la |mi )?"
                     r"(coursera|udemy|platzi)(?: (?:por|durante) (\d+|un|uno|una|dos|tres|cuatro|cinco|seis) mes(?:es)?)?",
                     t)
    if m:
        init()
        meses = m.group(2)
        meses = int(meses) if meses and meses.isdigit() else _NUM.get(meses or "", None)
        return {"respuesta": activar_fuente(m.group(1), meses), "accion": None}
    m = re.fullmatch(r"(?:pausa|pausar|cancele|cancela|se me vencio|termino) (?:el |la |mi )?(coursera|udemy|platzi)", t)
    if m:
        init()
        return {"respuesta": pausar_fuente(m.group(1)), "accion": None}
    if re.fullmatch(r"(?:como voy (?:en|con) (?:el |mi |mis )?(?:estudio|rutas?(?: de estudio)?|plan de estudio)|"
                    r"(?:mis )?rutas de estudio|avance (?:del|de mi) estudio)", t):
        init()
        return {"respuesta": resumen_texto(), "accion": None}
    m = re.fullmatch(r"que (?:sigue|me toca|toca) (?:en|de) (.+)", t)
    if m:
        init()
        r = ruta_por_nombre(m.group(1))
        if r:
            b = siguiente(r["id"])
            if not b:
                return {"respuesta": f"En {r['nombre']} no queda nada pendiente con las fuentes activas.", "accion": None}
            return {"respuesta": f"▶️ {r['nombre']}: {b['modulo']} → {b['bloque']} (~{b['horas']:g} h, "
                                 f"{b['sesiones']} franja{'s' if b['sesiones'] > 1 else ''}).", "accion": None}
    return None
