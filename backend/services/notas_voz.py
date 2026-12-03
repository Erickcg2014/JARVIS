"""Notas de voz de Telegram (sin la palabra «acta») → cola → se transcriben en el PC (faster-whisper).

El servidor guarda el audio y lo pone en cola. Cuando el PC está en línea (al conectarse, al llegar una nota
nueva o cada 15 min), el agente la transcribe con el mismo proyecto Transcripciones de las actas.
  · Si la transcripción sale pronto (≤ 10 min desde que la mandó) se procesa como si la hubiera escrito.
  · Si salió tarde (el PC estaba apagado), se la muestro con botones: procesar como mensaje, a la bitácora de
    estudio, concepto pendiente o solo guardar. (No ejecuto órdenes viejas sin preguntar.)
"""
from __future__ import annotations

import asyncio
import base64
import re
from datetime import datetime, timedelta
from pathlib import Path

from . import productividad_db as pdb

DATA = Path(__file__).resolve().parents[1] / "data" / "notas_voz"
MAX_BYTES = 5 * 1024 * 1024           # ~10 min de nota de voz; lo más grande va por actas
FRESCA_MIN = 10
INTENTOS = 3

ESQUEMA = """
CREATE TABLE IF NOT EXISTS notas_voz (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    archivo TEXT NOT NULL,
    recibido TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'pendiente',     -- pendiente | transcribiendo | lista | procesada | error
    texto TEXT DEFAULT '',
    caption TEXT DEFAULT '',
    intentos INTEGER DEFAULT 0,
    error TEXT DEFAULT ''
);
"""

_lock = asyncio.Lock()


def init():
    with pdb.db() as con:
        con.executescript(ESQUEMA)
    # si el servidor se reinició a mitad de una transcripción, vuelve a la cola
    pdb.ejecutar("UPDATE notas_voz SET estado = 'pendiente' WHERE estado = 'transcribiendo'")


def _rol() -> str:
    from .seguridad import ROL
    return ROL


def puede_transcribir() -> bool:
    if _rol() == "servidor":
        from . import pc_puente
        return pc_puente.en_linea()
    return True                                    # local: el PC es el mismo servidor


def pendientes() -> list[dict]:
    init()
    return pdb.filas("SELECT * FROM notas_voz WHERE estado IN ('pendiente', 'transcribiendo') ORDER BY id")


def encolar(datos: bytes, nombre: str, caption: str = "") -> str:
    """Guarda el audio y lo pone en cola. Devuelve el mensaje para el señor."""
    init()
    if len(datos) > MAX_BYTES:
        return ("⚠️ La nota pasa de 5 MB. Si es una reunión, reenvíela con la palabra «acta» y le hago el acta.")
    DATA.mkdir(parents=True, exist_ok=True)
    ahora = pdb.ahora()
    seguro = re.sub(r"[^\w.\-]", "_", Path(nombre).name) or "nota.ogg"
    archivo = DATA / f"{ahora:%Y%m%d_%H%M%S}_{seguro}"
    archivo.write_bytes(datos)
    pdb.ejecutar("INSERT INTO notas_voz (archivo, recibido, caption) VALUES (?,?,?)",
                 (archivo.name, ahora.isoformat(timespec="seconds"), caption or ""))
    n = len(pendientes())
    if puede_transcribir():
        return "🎙️ Recibida. La transcribo en su PC y le respondo en un momento."
    return (f"🎙️ Recibida y en cola ({n} nota{'s' if n != 1 else ''}). Su PC está apagado: la transcribo "
            "apenas se encienda.")


# ── Lo que corre en el PC (en el servidor es un proxy al agente) ──────

async def transcribir(nombre: str, b64: str) -> str:
    """Transcribe una nota con el proyecto Transcripciones (faster-whisper). Corre en el PC."""
    from . import actas_service
    base = Path(actas_service.config()["transcripciones"])
    carpeta = base / "audios" / "notas_voz"
    carpeta.mkdir(parents=True, exist_ok=True)
    audio = carpeta / Path(nombre).name
    audio.write_bytes(base64.b64decode(b64))
    salida = await actas_service._transcribir(audio)
    plano = salida.with_name(f"{audio.stem}.txt")
    texto = (plano if plano.exists() else salida).read_text(encoding="utf-8", errors="replace")
    texto = re.sub(r"\[?\(?\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\s*(?:-->|–|-)?\s*(?:\d{1,2}:\d{2}(?::\d{2})?"
                   r"(?:[.,]\d+)?)?\)?\]?", " ", texto)
    return re.sub(r"\s+", " ", texto).strip()


async def _transcribir_donde_toca(nombre: str, b64: str) -> str:
    if _rol() != "servidor":
        return await transcribir(nombre, b64)
    from . import pc_puente                         # en el PC, por el agente (puede tardar: carga el modelo)
    return await pc_puente.llamar("fn", {"modulo": "notas_voz", "fn": "transcribir", "args": [nombre, b64],
                                         "kwargs": {}}, timeout=1800)


# ── Procesar la cola ──────────────────────────────────────

async def procesar_cola():
    """Transcribe lo pendiente si el PC está en línea. Se llama al conectar el PC, al llegar una nota y cada 15 min."""
    if _lock.locked():
        return
    async with _lock:
        for n in pendientes():
            if not puede_transcribir():
                return
            archivo = DATA / n["archivo"]
            if not archivo.exists():
                pdb.ejecutar("UPDATE notas_voz SET estado = 'error', error = 'audio no encontrado' WHERE id = ?",
                             (n["id"],))
                continue
            pdb.ejecutar("UPDATE notas_voz SET estado = 'transcribiendo', intentos = intentos + 1 WHERE id = ?",
                         (n["id"],))
            try:
                texto = await _transcribir_donde_toca(n["archivo"], base64.b64encode(archivo.read_bytes()).decode())
            except Exception as e:
                texto, err = None, repr(e)
            else:
                err = ""
            if not texto:
                if not puede_transcribir():          # se apagó el PC en medio: queda en cola
                    pdb.ejecutar("UPDATE notas_voz SET estado = 'pendiente', intentos = intentos - 1 WHERE id = ?",
                                 (n["id"],))
                    return
                fila = pdb.fila("SELECT intentos FROM notas_voz WHERE id = ?", (n["id"],))
                estado = "error" if fila["intentos"] >= INTENTOS else "pendiente"
                pdb.ejecutar("UPDATE notas_voz SET estado = ?, error = ? WHERE id = ?",
                             (estado, err or "transcripción vacía", n["id"]))
                if estado == "error":
                    await _avisar(f"⚠️ No pude transcribir la nota de voz de las {_h12(n['recibido'])}. "
                                  "Revise el proyecto Transcripciones en el PC.")
                continue
            pdb.ejecutar("UPDATE notas_voz SET estado = 'lista', texto = ?, error = '' WHERE id = ?", (texto, n["id"]))
            await _entregar(pdb.fila("SELECT * FROM notas_voz WHERE id = ?", (n["id"],)))


def _h12(iso: str) -> str:
    from .planificador import h12
    return h12(iso[11:16])


async def _avisar(texto: str, botones: list | None = None):
    from . import horario_service
    await horario_service._avisar(texto, botones or [], tipo="notificacion")


def botones(nid: int) -> list:
    return [[{"texto": "💬 Procesar como mensaje", "data": f"voz:msg:{nid}"},
             {"texto": "📓 A la bitácora", "data": f"voz:bit:{nid}"}],
            [{"texto": "❓ Concepto pendiente", "data": f"voz:con:{nid}"},
             {"texto": "🗂️ Solo guardar", "data": f"voz:ok:{nid}"}]]


async def _entregar(n: dict):
    recibido = datetime.fromisoformat(n["recibido"])
    fresca = pdb.ahora() - recibido <= timedelta(minutes=FRESCA_MIN)
    if fresca:
        try:
            from . import telegram_bot
            if await telegram_bot.procesar_texto_de_voz(n["texto"]):
                pdb.ejecutar("UPDATE notas_voz SET estado = 'procesada' WHERE id = ?", (n["id"],))
                return
        except Exception as e:
            print(f"⚠️ No pude procesar la nota de voz como mensaje: {e!r}")
    cuando = "hoy" if recibido.date() == pdb.hoy() else recibido.strftime("%d/%m")
    await _avisar(f"🎙️ Nota de voz de {cuando} a las {_h12(n['recibido'])} (transcrita ahora):\n«{n['texto']}»\n\n"
                  "¿Qué hago con ella?", botones(n["id"]))


def accion(nid: int, que: str) -> str:
    """bit | con | ok (la de «msg» la hace Telegram con el texto)."""
    init()
    n = pdb.fila("SELECT * FROM notas_voz WHERE id = ?", (nid,))
    if not n or not n.get("texto"):
        return "No encontré esa nota de voz."
    pdb.ejecutar("UPDATE notas_voz SET estado = 'procesada' WHERE id = ?", (nid,))
    if que == "bit":
        from . import estudio_avance
        return estudio_avance.nota(f"🎙️ {n['texto']}")
    if que == "con":
        from . import estudio_avance
        return estudio_avance.concepto(n["texto"])
    return "🗂️ Guardada. La encuentra con «mis notas de voz»."


def texto_lista(limite: int = 8) -> str:
    init()
    cola = pendientes()
    filas = pdb.filas("SELECT * FROM notas_voz WHERE estado IN ('lista', 'procesada') ORDER BY id DESC LIMIT ?",
                      (limite,))
    partes = []
    if cola:
        partes.append(f"⏳ En cola: {len(cola)} (se transcriben cuando el PC esté encendido).")
    for n in filas:
        partes.append(f"• {n['recibido'][8:10]}/{n['recibido'][5:7]} {_h12(n['recibido'])}: «{n['texto'][:160]}»")
    return "\n".join(["🎙️ Sus notas de voz:", *partes]) if partes else "No tiene notas de voz guardadas."


def manejar(texto: str) -> str | None:
    from .estudio_service import _norm
    t = re.sub(r"^(?:jarvis )+", "", _norm(texto))
    if re.fullmatch(r"(?:mis |las )?notas de voz(?: pendientes| guardadas)?|(?:que|cuantas) notas de voz tengo(?: en cola)?",
                    t):
        return texto_lista()
    if re.fullmatch(r"(?:transcribe|procesa) (?:las )?notas de voz(?: pendientes)?", t):
        if not pendientes():
            return "No hay notas de voz en cola, señor."
        if not puede_transcribir():
            return "Su PC está apagado; las transcribo apenas se encienda."
        asyncio.get_running_loop().create_task(procesar_cola())
        return f"🎙️ Transcribiendo {len(pendientes())} nota(s) en su PC…"
    return None
