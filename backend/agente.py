"""
backend/agente.py — Agente de Jarvis en el PC (Fase 10)

Se ejecuta en Windows al iniciar sesión (tarea programada «Jarvis Agente»):
    pythonw -m backend.agente

Abre una conexión SALIENTE y segura al servidor (no hay que abrir puertos en el PC) y ejecuta lo
que solo el computador puede hacer: abrir apps y proyectos, Claude Code, el filtro y los bloqueos,
la música en el PC, grabar reuniones y transcribir actas, y los documentos de GBA.
Si el servidor no responde, reintenta solo cada pocos segundos.

.env del PC (además de lo que ya tiene):
    JARVIS_ROL=agente
    JARVIS_SERVIDOR=wss://jarvis-erick.duckdns.org/api/agente
    AGENTE_TOKEN=<el mismo del servidor>
"""
import os

os.environ.setdefault("JARVIS_ROL", "agente")

import asyncio  # noqa: E402
import base64  # noqa: E402
import collections  # noqa: E402
import json  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
import traceback  # noqa: E402
from pathlib import Path  # noqa: E402

RAIZ = Path(__file__).resolve().parents[1]
LOG = RAIZ / "backend" / "data" / "agente.log"


def _log(texto: str):
    linea = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {texto}"
    try:
        print(linea, flush=True)
    except Exception:
        pass                                   # pythonw: no hay consola
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 2_000_000:
            LOG.replace(LOG.with_suffix(".log.1"))
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(linea + "\n")
    except Exception:
        pass


if sys.stdout is None:                         # pythonw (tarea oculta): no hay consola
    # UTF-8 obligatorio: con la codificación de Windows (cp1252) un print con emoji tumbaba el agente
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

from dotenv import load_dotenv  # noqa: E402

load_dotenv(RAIZ / ".env")
os.environ["JARVIS_ROL"] = "agente"

import websockets  # noqa: E402

from backend import main  # noqa: E402
from backend.services import metricas  # noqa: E402

SERVIDOR = os.getenv("JARVIS_SERVIDOR", "wss://jarvis-erick.duckdns.org/api/agente")
TOKEN = os.getenv("AGENTE_TOKEN", "")
MODULOS_FN = {"blocker", "music_service", "reunion_service", "pc_control", "notas_voz"}   # notas_voz: transcribir

_ws = None
_cola: collections.deque = collections.deque(maxlen=100)     # avisos mientras no hay conexión


# ════════════════════════════════════════════════════════════
#  Hacia el servidor
# ════════════════════════════════════════════════════════════

async def _enviar(msg: dict):
    texto = json.dumps(msg, ensure_ascii=False, default=str)
    if _ws is None:
        if msg.get("tipo") in ("notificar", "documento", "errores"):
            _cola.append(texto)
        return
    try:
        await _ws.send(texto)
    except Exception:
        if msg.get("tipo") in ("notificar", "documento", "errores"):
            _cola.append(texto)


async def _error_al_servidor(datos: dict):
    await _enviar({"tipo": "errores", **datos})


async def notificar(data: dict):
    await _enviar({"tipo": "notificar", "datos": data})


async def enviar_texto(mensaje: str, botones=None):
    await notificar({"tipo": "notificacion", "mensaje": mensaje, "botones": botones})


async def enviar_documento(ruta: str, caption: str = ""):
    p = Path(ruta)
    if not p.exists() or p.stat().st_size > 45_000_000:
        await enviar_texto(f"📎 No pude enviar {p.name} (no existe o pesa más de 45 MB). Está en: {p}")
        return
    await _enviar({"tipo": "documento", "nombre": p.name, "caption": caption,
                   "b64": base64.b64encode(p.read_bytes()).decode()})


def _estado() -> dict:
    from backend.services import blocker, reunion_service
    datos = {"grabando": reunion_service.grabando()}
    for clave, fn in (("es_admin", blocker.es_admin), ("youtube_bloqueado", blocker.youtube_bloqueado),
                      ("filtro", blocker.estado_filtro)):
        try:
            datos[clave] = fn()
        except Exception as e:
            _log(f"estado {clave}: {e!r}")
    return datos


async def reportar_estado():
    datos = await asyncio.to_thread(_estado)
    await _enviar({"tipo": "estado", "datos": datos})


# ════════════════════════════════════════════════════════════
#  Lo que pide el servidor
# ════════════════════════════════════════════════════════════

async def _atajos(m: dict):
    from backend.routers.chat import ATAJOS
    por_nombre = dict(ATAJOS)
    for nombre in m["nombres"]:
        fn = por_nombre.get(nombre)
        if fn:
            r = await fn(m["texto"], m.get("origen", "pc"))
            if r:
                return {**r, "_atajo": nombre}
    return None


async def _herramienta(m: dict):
    from backend.services.herramientas import ejecutar
    ctx = {"origen": m.get("ctx", {}).get("origen", "pc"), "accion": None}
    res = await ejecutar(m["nombre"], m.get("args") or {}, ctx)
    return {"resultado": res, "accion": ctx.get("accion")}


async def _fn(m: dict):
    if m["modulo"] not in MODULOS_FN:
        raise PermissionError(f"módulo no permitido: {m['modulo']}")
    import importlib
    mod = importlib.import_module(f"backend.services.{m['modulo']}")
    fn = getattr(mod, m["fn"])
    if m["fn"].startswith("_"):
        raise PermissionError("función privada")
    if asyncio.iscoroutinefunction(fn):
        return await fn(*m.get("args", []), **m.get("kwargs", {}))
    return await asyncio.to_thread(fn, *m.get("args", []), **m.get("kwargs", {}))


async def _http(m: dict):
    import httpx
    transporte = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transporte, base_url="http://agente") as c:
        r = await c.request(m["metodo"], m["ruta"] + (("?" + m["query"]) if m.get("query") else ""),
                            content=m.get("cuerpo") or None,
                            headers={"content-type": "application/json",
                                     **({"x-jarvis-prueba": "1"} if m.get("prueba") else {})}, timeout=110)
    try:
        cuerpo = r.json()
    except Exception:
        cuerpo = r.text
    return {"status": r.status_code, "cuerpo": cuerpo}


ATENDER = {"atajos": _atajos, "herramienta": _herramienta, "fn": _fn, "http": _http}


async def _atender(m: dict):
    token = metricas.activar_prueba(bool(m.get("prueba")))
    try:
        datos = await ATENDER[m["tipo"]](m)
        await _enviar({"tipo": "respuesta", "id": m["id"], "ok": True, "datos": datos})
    except Exception as e:
        _log(f"❌ {m.get('tipo')} {m.get('fn') or m.get('nombre') or ''}: {e!r}\n{traceback.format_exc()}")
        await _enviar({"tipo": "respuesta", "id": m["id"], "ok": False, "error": str(e) or repr(e)})
    finally:
        metricas._prueba.reset(token)
    if m["tipo"] in ("fn", "atajos", "herramienta"):
        await reportar_estado()


# ════════════════════════════════════════════════════════════
#  Conexión
# ════════════════════════════════════════════════════════════

async def _cada(segundos: int, fn):
    while True:
        await asyncio.sleep(segundos)
        try:
            await fn()
        except Exception as e:
            _log(f"⚠️ {fn.__name__}: {e!r}")


async def conectar():
    global _ws
    espera = 2
    while True:
        try:
            cabecera = {"Authorization": f"Bearer {TOKEN}"}
            try:                                    # websockets ≥ 14
                conexion = websockets.connect(SERVIDOR, additional_headers=cabecera, ping_interval=20,
                                              ping_timeout=20, max_size=60_000_000)
            except TypeError:                       # versiones anteriores
                conexion = websockets.connect(SERVIDOR, extra_headers=cabecera, ping_interval=20,
                                              ping_timeout=20, max_size=60_000_000)
            async with conexion as ws:
                _ws, espera = ws, 2
                _log(f"🔗 Conectado a {SERVIDOR}")
                while _cola:
                    await ws.send(_cola.popleft())
                await reportar_estado()
                async for crudo in ws:
                    asyncio.create_task(_atender(json.loads(crudo)))
        except Exception as e:
            _log(f"⚠️ Sin conexión con el servidor ({e!r}). Reintento en {espera} s")
        finally:
            _ws = None
        await asyncio.sleep(espera)
        espera = min(espera * 2, 60)


async def principal():
    if not TOKEN:
        _log("❌ Falta AGENTE_TOKEN en el .env del PC")
        return
    from backend.services import errores
    errores.instalar_captura(remoto=_error_al_servidor)   # los errores del PC se guardan en el servidor
    await main.iniciar_agente(notificar, enviar_texto, enviar_documento)
    asyncio.create_task(_cada(30, reportar_estado))
    await conectar()


if __name__ == "__main__":
    _log("🖥️ Agente de Jarvis iniciando…")
    try:
        asyncio.run(principal())
    except KeyboardInterrupt:
        pass
    except BaseException:
        _log("💥 El agente se cerró por un error:\n" + traceback.format_exc())
        raise
