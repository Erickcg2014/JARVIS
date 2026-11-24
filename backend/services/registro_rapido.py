"""
backend/services/registro_rapido.py — Registrar avances sin pasar por la IA (Fase 11)

"fui al gym", "ya saqué a Sacha", "ayer lavé la losa", "estudié inglés una hora y media"
se registran en ~50 ms en vez de ~2-4 s con Claude.

Es conservador a propósito: si hay la mínima duda (pregunta, negación, dos objetivos
posibles, falta la duración de un objetivo por horas…) devuelve None y responde la IA.
"""
import re
from datetime import timedelta

from . import metricas
from . import objetivos_service as obj
from . import productividad_db as pdb
from .music_service import norm

# Verbos en pasado con los que se reporta algo hecho
VERBOS = {
    "fui", "sali", "hice", "lave", "saque", "pasee", "limpie", "barri", "estudie", "trabaje", "lei",
    "ore", "rece", "jugue", "trote", "corri", "visite", "llame", "termine", "complete", "practique",
    "entrene", "asisti", "medite", "aspire", "trapee",
}
PREFIJOS = r"^(?:(?:oye|hey|ok) )?(?:jarvis )?(?:(?:ya|hoy|ayer|antier|anteayer|tambien|por fin|listo) )*"
NUMEROS = {"un": 1, "una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6,
           "media": 0.5, "diez": 10, "quince": 15, "veinte": 20, "treinta": 30, "cuarenta": 40,
           "cuarenta y cinco": 45, "noventa": 90}
MAX_PALABRAS = 10


def _numero(txt: str) -> float | None:
    txt = txt.strip().replace(",", ".")
    try:
        return float(txt)
    except ValueError:
        return NUMEROS.get(txt)


def duracion_min(t: str) -> float | None:
    """Minutos mencionados en el texto normalizado, o None."""
    t = f" {t} "
    if " hora y media " in t or " una hora y media " in t:
        base = re.search(r" (\d+|un|una|dos|tres|cuatro) horas? y media ", t)
        return ((_numero(base.group(1)) if base else 1) + 0.5) * 60
    if " media hora " in t:
        return 30
    m = re.search(r" (\d+) ?h ?(\d{1,2}) ", t)                                     # 1h30, 1 h 30
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    total, encontrado = 0.0, False
    m = re.search(r" (\d+(?:[.,]\d+)?|un|una|dos|tres|cuatro|cinco|seis) (?:horas?|h) ", t)
    if m:
        total += _numero(m.group(1)) * 60
        encontrado = True
    m = re.search(r" (\d+|diez|quince|veinte|treinta|cuarenta y cinco|cuarenta|noventa) (?:minutos?|mins?) ", t)
    if m:
        total += _numero(m.group(1))
        encontrado = True
    return total if encontrado else None


def _veces(t: str) -> int | None:
    m = re.search(r"(?:^| )(\d+|dos|tres|cuatro) veces(?: |$)", t)
    return int(_numero(m.group(1))) if m else None


def _candidatos(t: str) -> list[tuple[str, dict]]:
    """Objetivos cuyo nombre o frase aparece completa en el texto: (frase encontrada, objetivo)."""
    res = []
    for o in obj.listar():
        mejor = ""
        for f in [norm(o["nombre"]), *[norm(x) for x in o["frases"]]]:
            if len(f) >= 3 and len(f) > len(mejor) and re.search(rf"(^| ){re.escape(f)}( |$)", t):
                mejor = f
        if mejor:
            res.append((mejor, o))
    res.sort(key=lambda x: -len(x[0]))
    # "lectura" dentro de "lectura biblica" no cuenta como otro objetivo
    return [c for i, c in enumerate(res) if not any(c[0] in g[0] for g in res[:i])]


def interpretar(texto: str) -> dict | None:
    """Devuelve {objetivo, cantidad, fecha} o None si no es un reporte claro."""
    if "?" in texto or "¿" in texto:
        return None
    t = norm(texto)
    palabras = t.split()
    if not palabras or len(palabras) > MAX_PALABRAS:
        return None
    if re.search(r"(^| )(no|nunca|casi|iba|quiero|voy|vamos|debo|tengo que|deberia|pense)( |$)", t):
        return None
    cuerpo = re.sub(PREFIJOS, "", t)
    if not cuerpo or cuerpo.split()[0] not in VERBOS:
        return None

    cands = _candidatos(t)
    if not cands:
        return None
    if len(cands) > 1:
        return None                              # habla de dos objetivos: que decida la IA
    o = cands[0][1]

    fecha = pdb.hoy()
    if re.search(r"(^| )ayer( |$)", t):
        fecha -= timedelta(days=1)
    elif re.search(r"(^| )(antier|anteayer)( |$)", t):
        fecha -= timedelta(days=2)

    minutos = duracion_min(t)
    if o["tipo"] == "veces":
        cantidad = _veces(t) or 1
    elif o["tipo"] == "diario":                  # meta en minutos por día
        cantidad = minutos if minutos else o["meta"]
    else:                                        # "horas" por semana: sin duración, mejor que pregunte la IA
        if not minutos:
            return None
        cantidad = round(minutos / 60, 2)
    return {"objetivo": o, "cantidad": cantidad, "fecha": fecha}


def _cantidad_texto(o: dict, c: float) -> str:
    if o["tipo"] == "veces":
        return f"{int(c)} {'vez' if c == 1 else 'veces'}"
    if o["tipo"] == "diario":
        return f"{int(c)} min"
    h, m = int(c), round((c - int(c)) * 60)
    return f"{h} h" + (f" {m} min" if m else "") if h else f"{m} min"


async def manejar(texto: str, origen: str = "pc") -> dict | None:
    r = interpretar(texto)
    if not r:
        return None
    o, cantidad, fecha = r["objetivo"], r["cantidad"], r["fecha"]

    if metricas.es_prueba():
        return {"respuesta": f"🧪 Registraría {o['nombre']}: {_cantidad_texto(o, cantidad)}.", "accion": None}

    reg = obj.registrar(o["id"], cantidad, fecha, origen=f"rapido:{origen}")
    p = reg["progreso"]
    cuando = "" if fecha == pdb.hoy() else (" (ayer)" if fecha == pdb.hoy() - timedelta(days=1) else f" ({fecha:%d/%m})")
    if p.get("superado"):
        cierre = "🌟 ¡Superó la meta de la semana! Así se sube de nivel, señor."
    elif p["estado"] == "cumplido":
        cierre = "🏆 ¡Meta de la semana cumplida! Si puede, supérela: cada extra cuenta."
    elif p["estado"] in ("atrasado", "en_riesgo"):
        cierre = "Todavía vas atrás, pero cada registro suma."
    else:
        cierre = "¡Bien hecho! 💪"
    return {
        "respuesta": f"✅ {o['nombre']}{cuando}: +{_cantidad_texto(o, cantidad)}. Vas {p['texto'].rstrip('!')}. {cierre}",
        "accion": {"tipo": "botones", "botones": [[{"texto": "↩️ Deshacer", "data": f"obj:{o['id']}:deshacer"}]]},
    }