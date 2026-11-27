"""
backend/services/errores.py — Registro de errores de Jarvis (para el agente programador)

Captura sola, sin tocar el resto del código:
  • Toda línea impresa con «❌» (ej. «❌ Claude 400: …»).
  • Todo «Traceback …» que llegue a la salida de errores (uvicorn, tareas, etc.).
Cada error se agrupa por «firma» (el texto sin números, ids ni horas) y se cuenta.

En el agente del PC los errores se reenvían al servidor: TODO queda en la base del servidor.
De noche (scheduler.revisar_errores) se le entregan al agente programador SOLO si hubo errores nuevos.

Estados: nuevo → enviado (el agente ya lo revisó) · silenciado (el señor descartó el arreglo: 7 días).
Si un error «enviado» vuelve a ocurrir 2 días después, cuenta como nuevo otra vez.
"""
import asyncio
import hashlib
import re
import sys
import threading
from datetime import datetime, timedelta

from . import productividad_db as pdb

_dentro = threading.local()          # evita bucles (registrar → print → registrar)
_lock = threading.Lock()
_remoto = None                       # agente del PC: función async que reenvía al servidor
_loop = None

# Ruido que no es un error del código de Jarvis
IGNORAR = [
    r"🧪",                                        # modo prueba
    r"Sin conexión con el servidor",              # reconexiones del agente (normales en cada despliegue)
    r"KeyboardInterrupt|CancelledError",
]


def init():
    pdb.ejecutar("""CREATE TABLE IF NOT EXISTS errores (
        firma TEXT PRIMARY KEY, origen TEXT, texto TEXT, detalle TEXT DEFAULT '',
        primera TEXT, ultima TEXT, veces INTEGER DEFAULT 1,
        estado TEXT DEFAULT 'nuevo', enviado TEXT DEFAULT '', hasta TEXT DEFAULT '')""")


def _firma(texto: str) -> str:
    t = texto.lower()
    t = re.sub(r"req_[a-z0-9]+|[0-9a-f]{8,}|\d+", "#", t)
    t = re.sub(r"\s+", " ", t).strip()[:200]
    return hashlib.sha1(t.encode("utf-8")).hexdigest()[:16]


def registrar(texto: str, detalle: str = "", origen: str | None = None):
    """Anota un error. Nunca lanza excepciones."""
    if getattr(_dentro, "si", False):
        return
    _dentro.si = True
    try:
        texto = (texto or "").strip()
        if not texto or any(re.search(p, texto + detalle) for p in IGNORAR):
            return
        try:
            from .metricas import es_prueba
            if es_prueba():
                return
        except Exception:
            pass
        from .seguridad import ROL
        origen = origen or ("pc" if ROL == "agente" else ROL)
        if _remoto and _loop:                                   # agente: lo guarda el servidor
            _loop.call_soon_threadsafe(lambda: _loop.create_task(
                _remoto({"op": "registrar", "texto": texto[:500], "detalle": detalle[-3000:], "origen": origen})))
            return
        guardar(texto, detalle, origen)
    except Exception:
        pass
    finally:
        _dentro.si = False


def guardar(texto: str, detalle: str, origen: str):
    firma = _firma(texto)
    ahora = datetime.now().isoformat(timespec="seconds")
    with _lock:
        f = pdb.fila("SELECT * FROM errores WHERE firma = ?", (firma,))
        if not f:
            pdb.ejecutar("INSERT INTO errores (firma, origen, texto, detalle, primera, ultima) VALUES (?,?,?,?,?,?)",
                         (firma, origen, texto[:500], detalle[-3000:], ahora, ahora))
            return
        estado = f["estado"]
        if estado == "silenciado" and (f["hasta"] or "") < ahora:
            estado = "nuevo"
        if estado == "enviado" and f["enviado"] and \
                datetime.fromisoformat(f["enviado"]) < datetime.now() - timedelta(days=2):
            estado = "nuevo"                                    # volvió a pasar después del arreglo
        pdb.ejecutar("UPDATE errores SET veces = veces + 1, ultima = ?, estado = ?, texto = ?, "
                     "detalle = CASE WHEN ? != '' THEN ? ELSE detalle END WHERE firma = ?",
                     (ahora, estado, texto[:500], detalle, detalle[-3000:], firma))


def pendientes() -> list[dict]:
    return pdb.filas("SELECT firma, origen, texto, detalle, veces, primera, ultima FROM errores "
                     "WHERE estado = 'nuevo' ORDER BY veces DESC, ultima DESC LIMIT 15")


def recientes(dias: int = 2) -> list[dict]:
    desde = (datetime.now() - timedelta(days=dias)).isoformat(timespec="seconds")
    return pdb.filas("SELECT * FROM errores WHERE ultima >= ? ORDER BY ultima DESC LIMIT 20", (desde,))


def marcar_enviados(firmas: list[str]):
    ahora = datetime.now().isoformat(timespec="seconds")
    for f in firmas:
        pdb.ejecutar("UPDATE errores SET estado = 'enviado', enviado = ? WHERE firma = ?", (ahora, f))


def silenciar(firmas: list[str], dias: int = 7):
    if _remoto and _loop:
        _loop.call_soon_threadsafe(lambda: _loop.create_task(_remoto({"op": "silenciar", "firmas": firmas,
                                                                       "dias": dias})))
        return
    hasta = (datetime.now() + timedelta(days=dias)).isoformat(timespec="seconds")
    for f in firmas:
        pdb.ejecutar("UPDATE errores SET estado = 'silenciado', hasta = ? WHERE firma = ?", (hasta, f))


def aplicar_remoto(msg: dict):
    """Servidor: lo que reenvía el agente del PC."""
    if msg.get("op") == "registrar":
        guardar(msg.get("texto", ""), msg.get("detalle", ""), msg.get("origen", "pc"))
    elif msg.get("op") == "silenciar":
        silenciar(msg.get("firmas") or [], int(msg.get("dias") or 7))


# ── Captura de la salida (print y tracebacks) ─────────────────

class _Espia:
    """Deja pasar todo lo que se escribe y anota los errores que reconoce."""

    def __init__(self, destino):
        self.destino = destino
        self.buffer = ""
        self.traza: list[str] | None = None

    def write(self, s):
        try:
            n = self.destino.write(s)
        except Exception:
            n = len(s)
        try:
            self.buffer += s
            while "\n" in self.buffer:
                linea, self.buffer = self.buffer.split("\n", 1)
                self._linea(linea)
        except Exception:
            pass
        return n

    def _linea(self, linea: str):
        if linea.startswith("Traceback (most recent call last)"):
            self.traza = [linea]
            return
        if self.traza is not None:
            self.traza.append(linea)
            if linea and not linea.startswith((" ", "\t")) and len(self.traza) > 2:
                registrar(linea.strip(), "\n".join(self.traza[-40:]))
                self.traza = None
            elif len(self.traza) > 200:
                self.traza = None
            return
        if "❌" in linea:
            registrar(linea.strip())

    def flush(self):
        try:
            self.destino.flush()
        except Exception:
            pass

    def __getattr__(self, nombre):
        return getattr(self.destino, nombre)


def instalar_captura(remoto=None):
    """Llamar una vez al arrancar. remoto: en el agente, función async que manda el error al servidor."""
    global _remoto, _loop
    _remoto = remoto
    try:
        _loop = asyncio.get_running_loop()
    except RuntimeError:
        _loop = None
    if not remoto:
        init()
    if not isinstance(sys.stdout, _Espia) and sys.stdout is not None:
        sys.stdout = _Espia(sys.stdout)
    if not isinstance(sys.stderr, _Espia) and sys.stderr is not None:
        sys.stderr = _Espia(sys.stderr)
    # logging (uvicorn) guarda la referencia vieja de stderr: se cambia en sus manejadores
    import logging
    for nombre in ("", "uvicorn", "uvicorn.error", "apscheduler"):
        for h in logging.getLogger(nombre).handlers:
            if isinstance(h, logging.StreamHandler) and getattr(h, "stream", None) is not None \
                    and not isinstance(h.stream, _Espia):
                h.stream = _Espia(h.stream)


# ── Atajos (servidor) ─────────────────────────────────────────

async def manejar(texto: str, origen: str = "pc") -> dict | None:
    from .music_service import norm
    t = norm(texto)
    t = re.sub(r"^(?:oye |hey )?jarvis,? ", "", t)
    if re.fullmatch(r"(?:que|cuales) errores (?:hubo|ha habido|tuviste|hay)(?: hoy)?", t):
        filas = recientes(1)
        if not filas:
            return {"respuesta": "Hoy no he tenido errores, señor. 👌", "accion": None}
        lineas = [f"• {f['texto'][:110]} ({f['veces']}×, {f['estado']})" for f in filas[:8]]
        return {"respuesta": "Errores de hoy:\n" + "\n".join(lineas) +
                "\n\nSi quiere, diga «revisa los errores» y el agente programador prepara los arreglos.",
                "accion": None}
    if re.fullmatch(r"(?:revisa|arregla|corrige) (?:los )?errores(?: ahora| de hoy)?", t):
        from . import scheduler
        texto_r = await scheduler.revisar_errores(forzar=True)
        return {"respuesta": texto_r or "No hay errores nuevos por revisar, señor.", "accion": None}
    return None
