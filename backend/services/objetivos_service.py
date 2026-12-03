"""
backend/services/objetivos_service.py — Objetivos semanales (Fase 6.5)

Tres tipos de objetivo (la semana va de lunes a domingo):
    veces   → "gimnasio 3 veces por semana"          meta = 3
    horas   → "DataCamp 5 horas por semana"          meta = 5
    diario  → "inglés 60 minutos todos los días"     meta = 60 (minutos por día)
`dias` limita qué días cuentan: "trabajo 20 h entre semana" → dias = 0,1,2,3,4 (lun-vie).

Estados del progreso:
    cumplido · al_dia · atrasado (va por debajo del ritmo) · en_riesgo (ya casi no alcanza)
Superar la meta es lo mejor: el progreso trae "superado" (True/False) y "extra" (cuánto pasó de la meta),
y el % puede pasar de 100.
"""
import difflib
import json
from datetime import date, timedelta

from . import productividad_db as pdb
from .music_service import norm

DIAS_NOMBRE = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
ICONO_ESTADO = {"cumplido": "✅", "al_dia": "🟢", "atrasado": "🟡", "en_riesgo": "🔴"}

# Tus objetivos + los recomendados que elegiste
SEMILLA = [
    ("Trotar",                     "veces",  2,  "0123456", "ejercicio", ["trotar", "trote", "correr", "fui a trotar", "sali a correr"]),
    ("DataCamp",                   "horas",  5,  "0123456", "estudio",   ["datacamp", "data camp", "curso de datos"]),
    ("Gimnasio",                   "veces",  3,  "0123456", "ejercicio", ["gimnasio", "gym", "pesas", "fui al gym"]),
    ("Inglés",                     "diario", 60, "012345",  "estudio",   ["ingles", "english", "estudie ingles"]),
    ("Trabajo",                    "horas",  20, "01234",   "trabajo",   ["trabajo", "trabaje", "proyecto", "programar"]),
    ("Misa",                       "veces",  2,  "0123456", "fe",        ["misa", "iglesia", "eucaristia"]),
    ("Lavar la losa",              "veces",  4,  "0123456", "hogar",     ["losa", "loza", "lavar la losa", "platos"]),
    ("Aseo",                       "veces",  1,  "0123456", "hogar",     ["aseo", "limpieza", "limpiar", "barrer"]),
    ("Sacar a Sacha",              "veces",  1,  "0123456", "hogar",     ["sacha", "perrita", "pasear a sacha", "sacar a sacha"]),
    ("Lectura bíblica / oración",  "diario", 10, "0123456", "fe",        ["biblia", "oracion", "orar", "lectura biblica", "rezar"]),
    ("Dormir antes de las 11 pm",  "veces",  5,  "0123456", "salud",     ["dormir", "me acoste temprano", "dormi temprano"]),
    ("Leer un libro (30 min)",     "veces",  3,  "0123456", "crecimiento", ["leer", "libro", "lectura"]),
    ("Familia y amigos",           "veces",  2,  "0123456", "relaciones", ["familia", "amigos", "llame a", "visite a"]),
    ("Ajedrez (30 min)",           "veces",  3,  "0123456", "crecimiento", ["ajedrez", "chess"]),
]
# Diciembre 2026: lectura después del almuerzo (5 días entre semana; el fin de semana suma si la hace) y música
NUEVOS_DIC = [
    ("Lectura de la tarde", "veces", 5, "0123456", "crecimiento", ["lectura de la tarde", "lectura despues del almuerzo",
                                                                    "lei despues del almuerzo"]),
    ("Guitarra",            "veces", 2, "0123456", "crecimiento", ["guitarra", "toque guitarra", "practique guitarra"]),
    ("Piano",               "veces", 2, "0123456", "crecimiento", ["piano", "toque piano", "practique piano"]),
]


# ════════════════════════════════════════════════════════════
#  CRUD
# ════════════════════════════════════════════════════════════

def _a_dict(o: dict) -> dict:
    o = dict(o)
    o["frases"] = json.loads(o.get("frases") or "[]")
    o["dias"] = [int(d) for d in str(o["dias"]).split(",") if d.strip() != ""]
    o["activo"] = bool(o["activo"])
    return o


def sembrar():
    if pdb.fila("SELECT id FROM objetivos LIMIT 1"):
        # El domingo es descanso total: el inglés de ese día ya no cuenta (una sola vez, si sigue de lun a dom)
        if not pdb.ajuste("ingles_sin_domingo"):
            pdb.ejecutar("UPDATE objetivos SET dias = '0,1,2,3,4,5' WHERE nombre = 'Inglés' AND dias = '0,1,2,3,4,5,6'")
            pdb.guardar_ajuste("ingles_sin_domingo", True)
        if not pdb.ajuste("objetivos_lectura_musica"):
            for nombre, tipo, meta, dias, cat, frases in NUEVOS_DIC:
                if not pdb.fila("SELECT id FROM objetivos WHERE nombre = ?", (nombre,)):
                    crear(nombre, tipo, meta, [int(d) for d in dias], cat, frases)
            pdb.guardar_ajuste("objetivos_lectura_musica", True)
        return
    for nombre, tipo, meta, dias, cat, frases in SEMILLA + NUEVOS_DIC:
        crear(nombre, tipo, meta, [int(d) for d in dias], cat, frases)
    pdb.guardar_ajuste("objetivos_lectura_musica", True)
    print(f"🎯 Objetivos iniciales creados ({len(SEMILLA)})")


def listar(incluir_inactivos=False) -> list[dict]:
    sql = "SELECT * FROM objetivos" + ("" if incluir_inactivos else " WHERE activo = 1") + " ORDER BY id"
    return [_a_dict(o) for o in pdb.filas(sql)]


def obtener(objetivo_id: int) -> dict | None:
    o = pdb.fila("SELECT * FROM objetivos WHERE id = ?", (objetivo_id,))
    return _a_dict(o) if o else None


def crear(nombre: str, tipo: str, meta: float, dias: list[int] | None = None,
          categoria: str = "", frases: list[str] | None = None) -> dict:
    if tipo not in ("veces", "horas", "diario"):
        raise ValueError("tipo debe ser 'veces', 'horas' o 'diario'")
    if meta <= 0:
        raise ValueError("la meta debe ser mayor que 0")
    dias = dias if dias else list(range(7))
    frases = sorted({norm(f) for f in [nombre, *(frases or [])] if f and f.strip()})
    oid = pdb.ejecutar(
        "INSERT INTO objetivos (nombre, tipo, meta, dias, categoria, frases, creado) VALUES (?,?,?,?,?,?,?)",
        (nombre.strip(), tipo, float(meta), ",".join(str(d) for d in sorted(set(dias))),
         categoria, json.dumps(frases, ensure_ascii=False), pdb.ahora().isoformat(timespec="seconds")))
    return obtener(oid)


def editar(objetivo_id: int, **campos) -> dict | None:
    permitidos = {"nombre", "tipo", "meta", "dias", "categoria", "frases", "activo"}
    sets, vals = [], []
    for k, v in campos.items():
        if k not in permitidos or v is None:
            continue
        if k == "dias":
            v = ",".join(str(d) for d in sorted(set(v)))
        elif k == "frases":
            v = json.dumps(sorted({norm(f) for f in v}), ensure_ascii=False)
        elif k == "activo":
            v = 1 if v else 0
        sets.append(f"{k} = ?")
        vals.append(v)
    if sets:
        pdb.ejecutar(f"UPDATE objetivos SET {', '.join(sets)} WHERE id = ?", (*vals, objetivo_id))
    return obtener(objetivo_id)


def eliminar(objetivo_id: int) -> bool:
    """Desactiva (no borra) para conservar el historial."""
    return editar(objetivo_id, activo=False) is not None


def buscar(texto: str) -> dict | None:
    """Encuentra un objetivo por id, nombre o sus frases (tolerante a errores)."""
    if str(texto).isdigit():
        return obtener(int(texto))
    t = norm(texto)
    mejor, puntaje = None, 0.0
    for o in listar():
        candidatos = [norm(o["nombre"]), *o["frases"]]
        for c in candidatos:
            if not c:
                continue
            p = 1.0 if c == t else (0.9 if (c in t or t in c) else difflib.SequenceMatcher(None, t, c).ratio())
            if p > puntaje:
                mejor, puntaje = o, p
    return mejor if puntaje >= 0.6 else None


# ════════════════════════════════════════════════════════════
#  Registro de avance
# ════════════════════════════════════════════════════════════

def cantidad_por_defecto(o: dict) -> float:
    return {"veces": 1, "horas": 1, "diario": o["meta"]}[o["tipo"]]


def registrar(objetivo_id: int, cantidad: float | None = None, fecha: date | str | None = None,
              nota: str = "", origen: str = "") -> dict:
    o = obtener(objetivo_id)
    if not o:
        raise ValueError("No existe ese objetivo")
    if cantidad is None:
        cantidad = cantidad_por_defecto(o)
    if isinstance(fecha, str):
        fecha = date.fromisoformat(fecha)
    fecha = fecha or pdb.hoy()
    rid = pdb.ejecutar(
        "INSERT INTO registros (objetivo_id, fecha, cantidad, nota, origen, creado) VALUES (?,?,?,?,?,?)",
        (objetivo_id, fecha.isoformat(), float(cantidad), nota, origen, pdb.ahora().isoformat(timespec="seconds")))
    return {"id": rid, "objetivo": o["nombre"], "cantidad": cantidad, "fecha": fecha.isoformat(),
            "progreso": progreso(o, fecha)}


def deshacer_ultimo(objetivo_id: int) -> bool:
    r = pdb.fila("SELECT id FROM registros WHERE objetivo_id = ? ORDER BY id DESC LIMIT 1", (objetivo_id,))
    if not r:
        return False
    pdb.ejecutar("DELETE FROM registros WHERE id = ?", (r["id"],))
    return True


# ════════════════════════════════════════════════════════════
#  Progreso
# ════════════════════════════════════════════════════════════

def semana(ref: date | None = None) -> tuple[date, date]:
    ref = ref or pdb.hoy()
    lunes = ref - timedelta(days=ref.weekday())
    return lunes, lunes + timedelta(days=6)


def _registros(objetivo_id: int, desde: date, hasta: date) -> list[dict]:
    return pdb.filas("SELECT fecha, cantidad FROM registros WHERE objetivo_id = ? AND fecha BETWEEN ? AND ?",
                     (objetivo_id, desde.isoformat(), hasta.isoformat()))


def _fmt_horas(h: float) -> str:
    if h == int(h):
        return f"{int(h)} h"
    horas, minutos = int(h), round((h - int(h)) * 60)
    return f"{horas} h {minutos} min" if horas else f"{minutos} min"


def progreso(o: dict, ref: date | None = None) -> dict:
    ref = ref or pdb.hoy()
    lunes, domingo = semana(ref)
    validos = [lunes + timedelta(days=i) for i in range(7) if i in o["dias"]]
    regs = [r for r in _registros(o["id"], lunes, domingo) if date.fromisoformat(r["fecha"]) in validos]
    pasados = [d for d in validos if d < ref]
    restantes = [d for d in validos if d >= ref]

    if o["tipo"] == "diario":
        por_dia: dict[str, float] = {}
        for r in regs:
            por_dia[r["fecha"]] = por_dia.get(r["fecha"], 0) + r["cantidad"]
        cumplidos = {d for d, m in por_dia.items() if m >= o["meta"] - 0.01}
        hecho = len(cumplidos)
        meta_semana = len(validos)
        fallados = [d for d in pasados if d.isoformat() not in cumplidos]
        hoy_min = por_dia.get(ref.isoformat(), 0)
        hoy_ok = ref.isoformat() in cumplidos
        if hecho >= meta_semana:
            estado = "cumplido"
        elif len(fallados) >= 2:
            estado = "en_riesgo"
        elif fallados:
            estado = "atrasado"
        else:
            estado = "al_dia"
        texto = f"{hecho}/{meta_semana} días"
        if ref in validos and not hoy_ok:
            texto += f" · hoy {int(hoy_min)}/{int(o['meta'])} min"
        extra_min = sum(max(0.0, m - o["meta"]) for m in por_dia.values())
        total_min = sum(por_dia.values())
        if extra_min >= 1:
            texto += f" · +{int(extra_min)} min extra"
        return {"objetivo_id": o["id"], "nombre": o["nombre"], "tipo": o["tipo"], "hecho": hecho,
                "superado": estado == "cumplido" and extra_min >= 1, "extra": round(extra_min),
                "pct_tiempo": round(100 * total_min / max(o["meta"] * meta_semana, 1)),
                "meta": meta_semana, "pct": round(100 * hecho / max(meta_semana, 1)), "estado": estado,
                "texto": texto, "pendiente_hoy": ref in validos and not hoy_ok,
                "faltante_hoy_min": max(0, o["meta"] - hoy_min) if ref in validos else 0,
                "dias_fallados": len(fallados)}

    hecho = sum(r["cantidad"] for r in regs)
    meta = o["meta"]
    faltante = max(0.0, meta - hecho)
    esperado = meta * len(pasados) / max(len(validos), 1)
    n_rest = len(restantes)

    if hecho >= meta - 1e-6:
        estado = "cumplido"
    elif n_rest == 0:
        estado = "en_riesgo"
    elif (o["tipo"] == "veces" and faltante > n_rest) or (o["tipo"] == "horas" and faltante / n_rest > 4):
        estado = "en_riesgo"
    elif hecho + 1e-6 < esperado - (0.5 if o["tipo"] == "veces" else 1):
        estado = "atrasado"
    else:
        estado = "al_dia"

    extra = max(0.0, hecho - meta)
    if o["tipo"] == "veces":
        texto = f"{int(hecho)}/{int(meta)} {'vez' if meta == 1 else 'veces'}"
        if extra:
            texto += f" · ¡+{int(extra)} extra!"
    else:
        texto = f"{_fmt_horas(hecho)}/{_fmt_horas(meta)}"
        if extra >= 0.25:
            texto += f" · ¡+{_fmt_horas(extra)} extra!"
    hecho_hoy = sum(r["cantidad"] for r in regs if r["fecha"] == ref.isoformat())
    return {"objetivo_id": o["id"], "nombre": o["nombre"], "tipo": o["tipo"], "hecho": round(hecho, 2),
            "superado": extra > 1e-6, "extra": round(extra, 2),
            "meta": meta, "pct": round(100 * hecho / meta), "estado": estado, "texto": texto,
            "faltante": round(faltante, 2), "dias_restantes": n_rest, "hecho_hoy": hecho_hoy,
            "pendiente_hoy": False}


def progreso_semana(ref: date | None = None) -> list[dict]:
    return [progreso(o, ref) for o in listar()]


def barra(pct: int, largo: int = 8) -> str:
    llenos = round(largo * min(pct, 100) / 100)
    return "▰" * llenos + "▱" * (largo - llenos)


def resumen_texto(ref: date | None = None, compacto: bool = False) -> str:
    ps = progreso_semana(ref)
    if not ps:
        return "Aún no tienes objetivos."
    if compacto:   # para el contexto de la IA
        return "\n".join(f"- [{p['objetivo_id']}] {p['nombre']}: {p['texto']} ({p['estado']})" for p in ps)
    orden = {"en_riesgo": 0, "atrasado": 1, "al_dia": 2, "cumplido": 3}
    ps.sort(key=lambda p: (orden[p["estado"]], -p["pct"]))
    cumplidos = sum(1 for p in ps if p["estado"] == "cumplido")
    lineas = [f"🎯 Semana: {cumplidos}/{len(ps)} objetivos cumplidos"]
    superados = sum(1 for p in ps if p.get("superado"))
    if superados:
        lineas[0] += f" · 🌟 {superados} superados"
    for p in ps:
        icono = "🌟" if p.get("superado") else ICONO_ESTADO[p["estado"]]
        lineas.append(f"{icono} {p['nombre']}  {barra(p['pct'])}  {p['texto']}")
    return "\n".join(lineas)


def sugerencia(p: dict) -> str:
    """Acción concreta para avanzar un objetivo hoy."""
    o = obtener(p["objetivo_id"])
    if p["tipo"] == "diario":
        return f"{int(p['faltante_hoy_min'])} min de {o['nombre'].lower()}"
    if p["tipo"] == "horas":
        por_dia = p["faltante"] / max(p["dias_restantes"], 1)
        bloque = max(0.5, min(2.0, round(por_dia * 2) / 2))
        return f"{_fmt_horas(bloque)} de {o['nombre']}"
    return o["nombre"].lower() if p["faltante"] else ""


def prioridades_hoy(ref: date | None = None, limite: int = 4) -> list[dict]:
    """Lo que conviene avanzar hoy: diarios pendientes + lo atrasado/en riesgo."""
    ref = ref or pdb.hoy()
    candidatos = []
    for p in progreso_semana(ref):
        o = obtener(p["objetivo_id"])
        if ref.weekday() not in o["dias"] or p["estado"] == "cumplido":
            continue
        if p["tipo"] == "diario" and not p["pendiente_hoy"]:
            continue
        urgencia = {"en_riesgo": 0, "atrasado": 1, "al_dia": 2}[p["estado"]]
        if p["tipo"] == "diario":
            urgencia = min(urgencia, 1)
        elif p["tipo"] == "veces" and p.get("hecho_hoy"):
            continue          # ya lo hizo hoy, no insistir
        candidatos.append((urgencia, p))
    candidatos.sort(key=lambda x: x[0])
    return [p | {"sugerencia": sugerencia(p)} for _, p in candidatos[:limite]]


def racha_semanas(o: dict, ref: date | None = None) -> int:
    """Semanas seguidas (anteriores a la actual) en las que se cumplió el objetivo."""
    ref = ref or pdb.hoy()
    lunes, _ = semana(ref)
    racha = 0
    for i in range(1, 53):
        p = progreso(o, lunes - timedelta(days=7 * i) + timedelta(days=6))
        if p["estado"] != "cumplido":
            break
        racha += 1
    return racha
