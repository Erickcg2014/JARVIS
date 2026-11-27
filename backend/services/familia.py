"""
backend/services/familia.py — Árbol genealógico del señor Erick

Solo se guardan las relaciones DIRECTAS que el señor dice:
    padre/madre de · pareja de · hermano/hermana de
Todo lo demás se DEDUCE recorriendo el árbol: abuelos, tíos, primos, sobrinos, cuñados, suegros, yernos…
y por qué lado (paterno o materno).

Frases que entiende (en personas_service):
  «Te presento a mi abuela Marleny, la mamá de Carlos»       → Marleny madre de Carlos ⇒ abuela paterna
  «El hermano de la señora Patricia, Jorge»                  → Jorge hermano de Patricia ⇒ tío materno
  «La mamá de mi mamá se llama Rosa» · «Rosa es la mamá de Patricia» ⇒ abuela materna (y suegra de Carlos)
  «Mi tío Jorge» (sin decir de quién) → pregunta «¿hermano de su papá o de su mamá?»
  «¿Quién es Marleny?» · «¿Quiénes son mis tíos?» · «¿Qué familia tengo por parte de mamá?»

El señor Erick es el nodo 0 (no está en la tabla personas).
"""
import json
import re
from collections import deque

from . import productividad_db as pdb
from .music_service import norm

YO = 0

# palabra → (tipo de relación de X con el ancla, género de X)
RELACION = {
    "mama": ("padre", "f"), "madre": ("padre", "f"), "mami": ("padre", "f"), "mamita": ("padre", "f"),
    "papa": ("padre", "m"), "padre": ("padre", "m"), "papi": ("padre", "m"), "papito": ("padre", "m"),
    "hijo": ("hijo", "m"), "hija": ("hijo", "f"),
    "hermano": ("hermano", "m"), "hermana": ("hermano", "f"),
    "esposo": ("pareja", "m"), "marido": ("pareja", "m"), "novio": ("pareja", "m"),
    "esposa": ("pareja", "f"), "mujer": ("pareja", "f"), "novia": ("pareja", "f"), "pareja": ("pareja", ""),
}
PAL_REL = "|".join(sorted(RELACION, key=len, reverse=True))

# Camino desde el origen (U = sube a un padre, D = baja a un hijo, H = hermano, P = pareja) → (masculino, femenino)
TERMINOS = {
    "U": ("padre", "madre"), "UU": ("abuelo", "abuela"), "UUU": ("bisabuelo", "bisabuela"),
    "H": ("hermano", "hermana"), "UH": ("tío", "tía"), "UUH": ("tío abuelo", "tía abuela"),
    "UHP": ("tío político", "tía política"), "UHD": ("primo", "prima"), "UHDD": ("sobrino segundo", "sobrina segunda"),
    "UUHD": ("tío segundo", "tía segunda"), "UHDP": ("pareja de su primo", "pareja de su prima"),
    "HD": ("sobrino", "sobrina"), "HDD": ("sobrino nieto", "sobrina nieta"), "HP": ("cuñado", "cuñada"),
    "D": ("hijo", "hija"), "DD": ("nieto", "nieta"), "DP": ("yerno", "nuera"),
    "P": ("pareja", "pareja"), "PU": ("suegro", "suegra"), "PH": ("cuñado", "cuñada"), "PD": ("hijastro", "hijastra"),
    "UP": ("padrastro", "madrastra"), "PUU": ("abuelo de su pareja", "abuela de su pareja"),
    "HPU": ("consuegro", "consuegra"), "PHP": ("concuñado", "concuñada"), "UHPU": ("pariente político", "pariente política"),
}
# Términos que llevan lado (paterno/materno) cuando se ven desde el señor Erick
CON_LADO_ADJ = {"UU", "UUU", "UH", "UUH"}                  # abuela paterna, tío materno
CON_LADO_FRASE = {"UHP", "UHD", "UHDD", "UUHD"}            # primo por parte de papá
MAYORES = {"U", "UU", "UUU", "UH", "UUH", "UHP", "PU", "UP", "UUHD", "PUU", "HPU", "UHPU"}

# Términos de Erick hacia alguien SIN ancla («mi tío Jorge»): qué preguntar
SIN_ANCLA = {
    "abuelo": ("UU", "m"), "abuela": ("UU", "f"), "tio": ("UH", "m"), "tia": ("UH", "f"),
    "bisabuelo": ("UUU", "m"), "bisabuela": ("UUU", "f"),
    "primo": ("UHD", "m"), "prima": ("UHD", "f"), "sobrino": ("HD", "m"), "sobrina": ("HD", "f"),
    "cunado": ("HP", "m"), "cunada": ("HP", "f"),
}
PAL_SIN_ANCLA = "|".join(sorted(SIN_ANCLA, key=len, reverse=True))


# ── Base de datos ─────────────────────────────────────────────

def init():
    pdb.ejecutar("""CREATE TABLE IF NOT EXISTS relaciones (
        id INTEGER PRIMARY KEY AUTOINCREMENT, a INTEGER NOT NULL, tipo TEXT NOT NULL, b INTEGER NOT NULL,
        UNIQUE(a, tipo, b))""")
    columnas = {c["name"] for c in pdb.filas("PRAGMA table_info(personas)")}
    if "genero" not in columnas:
        pdb.ejecutar("ALTER TABLE personas ADD COLUMN genero TEXT DEFAULT ''")
    if "parentesco_auto" not in columnas:
        pdb.ejecutar("ALTER TABLE personas ADD COLUMN parentesco_auto INTEGER DEFAULT 0")
    for p in pdb.filas("SELECT id, trato, genero FROM personas WHERE COALESCE(genero, '') = ''"):
        pdb.ejecutar("UPDATE personas SET genero = ? WHERE id = ?",
                     ("f" if p["trato"] in ("Señora", "Señorita") else "m", p["id"]))
    # La familia base: Carlos y Patricia (pareja) son padres de Erick y de Juan Pablo
    if not pdb.ajuste("familia_v1"):
        ids = {f["clave"]: f["id"] for f in pdb.filas("SELECT id, clave FROM personas WHERE clave IN "
                                                       "('papa', 'mama', 'hermano')")}
        if {"papa", "mama"} <= set(ids):
            for padre in (ids["papa"], ids["mama"]):
                _unir(padre, "padre", YO)
                if "hermano" in ids:
                    _unir(padre, "padre", ids["hermano"])
            _unir(ids["papa"], "pareja", ids["mama"])
            pdb.guardar_ajuste("familia_v1", True)


def _unir(a: int, tipo: str, b: int):
    """tipo: 'padre' (a es padre/madre de b) · 'pareja' · 'hermano' (simétricos)."""
    if a == b:
        return
    if tipo in ("pareja", "hermano") and a > b:
        a, b = b, a
    pdb.ejecutar("INSERT OR IGNORE INTO relaciones (a, tipo, b) VALUES (?, ?, ?)", (a, tipo, b))


def _personas() -> dict[int, dict]:
    res = {YO: {"id": YO, "nombre": "Erick", "trato": "Señor", "genero": "m"}}
    for p in pdb.filas("SELECT * FROM personas"):
        res[p["id"]] = dict(p)
    return res


def _aristas() -> list[dict]:
    return pdb.filas("SELECT a, tipo, b FROM relaciones")


def _vecinos(n: int, aristas: list[dict]) -> list[tuple[str, int]]:
    padres = [r["a"] for r in aristas if r["tipo"] == "padre" and r["b"] == n]
    hijos = [r["b"] for r in aristas if r["tipo"] == "padre" and r["a"] == n]
    parejas = [r["b"] if r["a"] == n else r["a"] for r in aristas if r["tipo"] == "pareja" and n in (r["a"], r["b"])]
    hermanos = {r["b"] if r["a"] == n else r["a"] for r in aristas if r["tipo"] == "hermano" and n in (r["a"], r["b"])}
    for p in padres:                                   # comparten padre o madre ⇒ hermanos
        hermanos |= {r["b"] for r in aristas if r["tipo"] == "padre" and r["a"] == p and r["b"] != n}
    for h in list(hermanos):                           # hermano de mi hermano ⇒ hermano
        hermanos |= {r["b"] if r["a"] == h else r["a"] for r in aristas
                     if r["tipo"] == "hermano" and h in (r["a"], r["b"])} - {n}
    return ([("U", x) for x in padres] + [("H", x) for x in hermanos] + [("P", x) for x in parejas] +
            [("D", x) for x in hijos])


def caminos(origen: int = YO, max_pasos: int = 4) -> dict[int, tuple[str, list[int]]]:
    """Camino más corto desde el origen a cada persona: {id: ("UH", [ids del camino])}."""
    aristas = _aristas()
    vistos = {origen: ("", [origen])}
    cola = deque([origen])
    while cola:
        n = cola.popleft()
        camino, nodos = vistos[n]
        if len(camino) >= max_pasos:
            continue
        for paso, x in _vecinos(n, aristas):
            if x not in vistos:
                vistos[x] = (camino + paso, nodos + [x])
                cola.append(x)
    vistos.pop(origen, None)
    return vistos


def _genero(p: dict) -> str:
    return p.get("genero") or ("f" if p.get("trato") in ("Señora", "Señorita") else "m")


def termino(camino: str, nodos: list[int], personas: dict, desde_erick: bool = True) -> str:
    """«UU» + nodos → «abuela paterna»."""
    destino = personas.get(nodos[-1], {})
    par = TERMINOS.get(camino)
    if not par:
        return "familiar"
    t = par[1] if _genero(destino) == "f" else par[0]
    if desde_erick and len(nodos) > 1 and camino[:1] == "U" and (camino in CON_LADO_ADJ or camino in CON_LADO_FRASE):
        paterno = _genero(personas.get(nodos[1], {})) == "m"
        if camino in CON_LADO_ADJ:
            fem = _genero(destino) == "f"
            t += " " + ("paterna" if paterno and fem else "paterno" if paterno else "materna" if fem else "materno")
        else:
            t += " por parte de " + ("papá" if paterno else "mamá")
    return t


def parentesco_con_erick(pid: int) -> str | None:
    c = caminos().get(pid)
    return termino(c[0], c[1], _personas()) if c else None


def parentesco_entre(desde: int, hacia: int) -> str | None:
    c = caminos(desde).get(hacia)
    return termino(c[0], c[1], _personas(), desde_erick=(desde == YO)) if c else None


def lado(pid: int) -> str | None:
    """'paterno' / 'materno' / None."""
    c = caminos().get(pid)
    if not c or c[0][:1] != "U" or len(c[1]) < 2:
        return None
    return "paterno" if _genero(_personas().get(c[1][1], {})) == "m" else "materno"


def _quien(p: dict) -> str:
    """«Señora Patricia» (para empezar una frase)."""
    return f"{p.get('trato') or ''} {p['nombre']}".strip() if p["id"] != YO else "Señor Erick"


def _el(p: dict) -> str:
    """«la señora Patricia» · «el señor Carlos» · «el joven Juan Pablo» · «Laura» (dentro de una frase)."""
    if p.get("id") == YO:
        return "el señor Erick"
    trato = (p.get("trato") or "").lower()
    if not trato:
        return p["nombre"]
    return f"{'la' if _genero(p) == 'f' else 'el'} {trato} {p['nombre']}"


def _de(p: dict) -> str:
    """«de la señora Patricia» · «del señor Carlos»."""
    el = _el(p)
    return "del " + el[3:] if el.startswith("el ") else "de " + el


def describir(pid: int) -> str:
    """«abuela paterna del señor Erick; madre del señor Carlos; suegra de la señora Patricia»."""
    personas = _personas()
    partes = []
    t = parentesco_con_erick(pid)
    if t:
        partes.append(f"{t} del señor Erick")
    p = personas.get(pid, {})
    aristas = _aristas()
    for paso, x in _vecinos(pid, aristas):
        if x == YO or x not in personas:
            continue
        rel = termino(paso, [pid, x], personas, desde_erick=False)
        # «Marleny → U Carlos» se lee «madre de Carlos»: es la relación inversa
        inversa = {"U": "D", "D": "U", "H": "H", "P": "P"}[paso]
        palabra = TERMINOS[inversa][1 if _genero(p) == "f" else 0]
        partes.append(f"{palabra} {_de(personas[x])}")
    return "; ".join(dict.fromkeys(partes))


def recalcular_parentescos():
    """Actualiza el texto «parentesco» de las personas que creó el árbol (no toca los de la familia base)."""
    personas = _personas()
    cam = caminos()
    for pid, p in personas.items():
        if pid == YO or not p.get("parentesco_auto") or pid not in cam:
            continue
        t = termino(cam[pid][0], cam[pid][1], personas)
        pdb.ejecutar("UPDATE personas SET parentesco = ? WHERE id = ?", (f"{t[:1].upper()}{t[1:]} del señor Erick", pid))


# ── Crear y unir ──────────────────────────────────────────────

def _capitalizar(n: str) -> str:
    return " ".join(w[:1].upper() + w[1:] for w in n.split())


def crear_persona(nombre: str, genero: str, alias_extra: list[str] | None = None) -> dict:
    nombre = _capitalizar(nombre.strip())
    alias = [norm(nombre), *[norm(a) for a in (alias_extra or [])]]
    pdb.ejecutar("INSERT INTO personas (nombre, trato, parentesco, especialidad, alias, guiones, saludos, creado, genero, "
                 "parentesco_auto) VALUES (?, ?, 'Familiar del señor Erick', '', ?, '{}', 0, ?, ?, 1)",
                 (nombre, "Señora" if genero == "f" else "Señor", json.dumps(alias, ensure_ascii=False),
                  pdb.ahora().isoformat(timespec="seconds"), genero or "m"))
    return dict(pdb.fila("SELECT * FROM personas WHERE id = (SELECT MAX(id) FROM personas)"))


def _trato_por_camino(camino: str, genero: str) -> str:
    if camino in MAYORES:
        return "Señora" if genero == "f" else "Señor"
    return "Señorita" if genero == "f" else "Joven"


def conflicto(x: int, tipo: str, ancla: int, genero: str) -> str | None:
    """Evita guardar algo imposible: tres padres, o dos mamás."""
    if tipo == "padre":
        padres = [r["a"] for r in _aristas() if r["tipo"] == "padre" and r["b"] == ancla and r["a"] != x]
        personas = _personas()
        if len(padres) >= 2:
            return "ya tiene papá y mamá registrados"
        if any(_genero(personas.get(p, {})) == genero for p in padres if genero):
            otro = personas[padres[0]]["nombre"]
            return f"ya tiene registrad{'a' if genero == 'f' else 'o'} {'mamá' if genero == 'f' else 'papá'}: {otro}"
    return None


def unir(x: int, tipo: str, ancla: int):
    """tipo según la palabra: 'padre' (x es padre/madre del ancla), 'hijo', 'hermano', 'pareja'."""
    if tipo == "padre":
        _unir(x, "padre", ancla)
    elif tipo == "hijo":
        _unir(ancla, "padre", x)
    else:
        _unir(x, tipo, ancla)
    recalcular_parentescos()


def ajustar_trato(pid: int):
    c = caminos().get(pid)
    p = _personas().get(pid)
    if c and p and p.get("parentesco_auto"):
        trato = _trato_por_camino(c[0], _genero(p))
        alias = json.loads(p.get("alias") or "[]")
        t = norm(termino(c[0], c[1], _personas()).split(" ")[0])
        for extra in (f"{t} {norm(p['nombre'])}", f"mi {t} {norm(p['nombre'])}"):
            if extra not in alias:
                alias.append(extra)
        pdb.ejecutar("UPDATE personas SET trato = ?, alias = ? WHERE id = ?", (trato, json.dumps(alias), pid))


# ── Textos ────────────────────────────────────────────────────

def presentacion(pid: int, ancla: int | None = None, palabra: str = "") -> str:
    """Saludo de la primera vez a un familiar: muestra que Jarvis entendió quién es."""
    personas = _personas()
    p = personas[pid]
    t = parentesco_con_erick(pid)
    quien = _quien(p)
    fem = _genero(p) == "f"
    partes = [f"{quien}, qué gusto conocerl{'a' if fem else 'o'}."]
    if ancla is not None and ancla != YO and palabra:
        a = personas.get(ancla, {})
        partes.append(f"Usted es {'la' if fem else 'el'} {palabra} {_de(a)}"
                      + (f", así que es {'la' if fem else 'el'} {t} del señor Erick." if t else "."))
    elif t:
        partes.append(f"Así que usted es {'la' if fem else 'el'} {t} del señor Erick.")
    # Alguien conocido en común (yerno, suegra, nietos…)
    extra = []
    for otro, (cam, nodos) in caminos(pid, 2).items():
        if otro in (YO, ancla) or otro not in personas or cam not in ("DP", "PU", "DD", "HP", "PH"):
            continue
        rel = termino(cam, nodos, personas, False)
        extra.append(f"a su {rel}, {_el(personas[otro])}")
    if extra:
        partes.append("Ya conozco " + ", y ".join(extra[:2]) + ".")
    partes.append("Bienvenida a casa; estoy a sus órdenes." if fem else "Bienvenido a casa; estoy a sus órdenes.")
    return " ".join(partes).replace("  ", " ").replace("el el", "el").replace("la la", "la")


def listar(tipo: str, lado_pedido: str | None = None) -> str:
    """«¿Quiénes son mis tíos?» · «¿Qué familia tengo por parte de mamá?»."""
    personas = _personas()
    filas = []
    for pid, (cam, nodos) in caminos().items():
        if pid not in personas:
            continue
        t = termino(cam, nodos, personas)
        if tipo != "todo" and not norm(t).startswith(tipo):
            continue
        if lado_pedido and lado(pid) != lado_pedido:
            continue
        filas.append(f"• {personas[pid]['nombre']}: {t}")
    return "\n".join(sorted(filas))
