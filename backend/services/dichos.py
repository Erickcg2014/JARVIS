"""
backend/services/dichos.py — Dichos y frases del señor Erick

  «Jarvis, guarda este dicho: camarón que se duerme se lo lleva la corriente»
        → «Listo, señor. Registrado correctamente.»
  «guarda esta frase: …» · «anota este refrán …»
  «dime un dicho» · «una de mis frases»          → uno al azar (sin repetir hasta pasar por todos)
  «cuántos dichos tengo»                          → total
  «borra el último dicho»                         → elimina el último guardado
"""
import random
import re

from . import productividad_db as pdb
from .music_service import norm

GUARDAR = re.compile(
    r"^(?:(?:oye|hey)\s+)?(?:jarvis[,.\s]+)?(?:por favor\s+)?(?:guarda(?:r|me)?|anota|registra|apunta)\s+"
    r"(?:este|esta|el|la|un|una|otro|otra)?\s*(?:dicho|frase|refr[aá]n|proverbio)\s*(?:que dice)?\s*[:,.\-–]?\s*(?P<d>.+)$",
    re.I | re.S)


def init():
    pdb.ejecutar("CREATE TABLE IF NOT EXISTS dichos (id INTEGER PRIMARY KEY AUTOINCREMENT, texto TEXT NOT NULL, "
                 "usado INTEGER DEFAULT 0, creado TEXT)")


def _limpiar(d: str) -> str:
    d = d.strip().strip("\"'«»“”").strip()
    d = re.sub(r"\s+", " ", d)
    return d[:1].upper() + d[1:] if d else d


def guardar(texto: str) -> bool:
    """False si ya estaba."""
    clave = norm(texto)
    if any(norm(f["texto"]) == clave for f in pdb.filas("SELECT texto FROM dichos")):
        return False
    pdb.ejecutar("INSERT INTO dichos (texto, creado) VALUES (?, ?)",
                 (texto, pdb.ahora().isoformat(timespec="seconds")))
    return True


def uno() -> str | None:
    filas = pdb.filas("SELECT id, texto, usado FROM dichos")
    if not filas:
        return None
    menor = min(f["usado"] for f in filas)
    f = random.choice([f for f in filas if f["usado"] == menor])
    pdb.ejecutar("UPDATE dichos SET usado = usado + 1 WHERE id = ?", (f["id"],))
    return f["texto"]


async def manejar(texto: str, origen: str = "pc") -> dict | None:
    m = GUARDAR.match(texto.strip())
    if m:
        dicho = _limpiar(m.group("d"))
        if len(dicho) < 3:
            return {"respuesta": "¿Cuál es el dicho, señor?", "accion": None}
        if not guardar(dicho):
            return {"respuesta": "Ese ya lo tenía registrado, señor.", "accion": None}
        return {"respuesta": "Listo, señor. Registrado correctamente.", "accion": None}

    t = re.sub(r"^(?:oye |hey )?jarvis\s+", "", norm(texto)).strip()
    if re.fullmatch(r"(?:dime|cuentame|recuerdame|echame|suelta)(?: me)? (?:un|una|algun|alguna) "
                    r"(?:dicho|frase|refran)(?: de los mios| de las mias| mio| mia| de los que te he dicho| guardad[oa])?"
                    r"|(?:un|una) (?:dicho|frase|refran)(?: de los mios| de las mias)?|(?:una|uno) de mis (?:frases|dichos)", t):
        d = uno()
        return {"respuesta": d if d else "Aún no tengo dichos guardados, señor. Dígame «guarda este dicho: …».",
                "accion": None}
    if re.fullmatch(r"cuantos (?:dichos|frases|refranes) (?:tengo|hay|llevamos|has guardado)", t):
        n = (pdb.fila("SELECT COUNT(*) AS n FROM dichos") or {}).get("n", 0)
        return {"respuesta": f"Tiene {n} {'dicho guardado' if n == 1 else 'dichos guardados'}, señor.", "accion": None}
    if re.fullmatch(r"(?:borra|elimina|quita) (?:el )?ultimo (?:dicho|frase|refran)", t):
        f = pdb.fila("SELECT id, texto FROM dichos ORDER BY id DESC LIMIT 1")
        if not f:
            return {"respuesta": "No hay dichos guardados, señor.", "accion": None}
        pdb.ejecutar("DELETE FROM dichos WHERE id = ?", (f["id"],))
        return {"respuesta": f"Borrado, señor: «{f['texto']}».", "accion": None}
    return None