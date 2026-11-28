"""
backend/services/pc_puente.py — Puente servidor ⇄ agente del PC (Fase 10)

El agente (backend/agente.py, en el PC) abre un WebSocket SALIENTE a wss://<dominio>/api/agente con
AGENTE_TOKEN. Por ahí el servidor le pide al PC lo que solo el PC puede hacer:

  tipo "atajos"      → corre atajos del PC (pc, reunion, actas, gba) con el texto del usuario
  tipo "herramienta" → herramientas de Claude que tocan el PC (orden_pc, crear_documento, hacer_acta…)
  tipo "fn"          → primitivas del PC usadas por servicios del servidor (filtro/bloqueos, abrir música…)
  tipo "http"        → rutas de la app que viven en el PC (/reunion/…)

Y el agente le manda al servidor: respuestas, su estado (filtro, grabando…), avisos y documentos para
Telegram. Si el PC está apagado, lo del PC responde «Su PC está apagado» y lo demás sigue igual.
"""
import asyncio
import base64
import inspect
import json
import tempfile
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .seguridad import ROL, agente_valido

router = APIRouter(tags=["agente"])

APAGADO = "Su PC está apagado o desconectado, señor; eso lo hago cuando vuelva a estar en línea."

# Atajos y herramientas que se ejecutan en el PC
ATAJOS_PC = {"gba", "reunion", "agente", "pc", "actas"}
HERRAMIENTAS_PC = {"orden_pc", "configurar_jarvis", "crear_documento", "hacer_acta", "agente_programador"}


class PCDesconectado(Exception):
    pass


class ErrorRemoto(Exception):
    pass


_ws: WebSocket | None = None
_lock = asyncio.Lock()
_pendientes: dict[str, asyncio.Future] = {}
_loop: asyncio.AbstractEventLoop | None = None
estado: dict = {"conectado_desde": None}
_al_conectar: list = []
_notify = None


def en_linea() -> bool:
    return _ws is not None


def al_conectar(fn):
    """Corutina que se ejecuta cada vez que el agente se (re)conecta."""
    _al_conectar.append(fn)


def set_notify(fn):
    global _notify
    _notify = fn


async def llamar(tipo: str, datos: dict, timeout: float = 60) -> object:
    if _ws is None:
        raise PCDesconectado()
    id_ = uuid.uuid4().hex
    fut = asyncio.get_running_loop().create_future()
    _pendientes[id_] = fut
    try:
        async with _lock:
            await _ws.send_text(json.dumps({"id": id_, "tipo": tipo, **datos}, ensure_ascii=False, default=str))
        return await asyncio.wait_for(fut, timeout)
    finally:
        _pendientes.pop(id_, None)


@router.websocket("/agente")
async def conexion_agente(ws: WebSocket):
    global _ws
    token = (ws.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    if ROL != "servidor" or not agente_valido(token):
        await ws.close(code=4401)
        return
    await ws.accept()
    if _ws is not None:                     # un agente nuevo reemplaza al anterior
        try:
            await _ws.close()
        except Exception:
            pass
    _ws = ws
    estado["conectado_desde"] = time.strftime("%Y-%m-%d %H:%M")
    print("🖥️ Agente del PC conectado")
    for fn in _al_conectar:
        asyncio.create_task(_seguro(fn()))
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            asyncio.create_task(_recibir(msg))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        if _ws is ws:
            _ws = None
            estado["conectado_desde"] = None
            for fut in list(_pendientes.values()):
                if not fut.done():
                    fut.set_exception(PCDesconectado())
            print("🖥️ Agente del PC desconectado")


async def _seguro(coro):
    try:
        await coro
    except Exception as e:
        print(f"⚠️ Al conectar el agente: {e!r}")


async def _recibir(msg: dict):
    tipo = msg.get("tipo")
    if tipo == "respuesta":
        fut = _pendientes.get(msg.get("id"))
        if fut and not fut.done():
            if msg.get("ok"):
                fut.set_result(msg.get("datos"))
            else:
                fut.set_exception(ErrorRemoto(msg.get("error", "error en el PC")))
    elif tipo == "estado":
        estado.update(msg.get("datos") or {})
    elif tipo == "errores":
        from . import errores
        errores.aplicar_remoto(msg)
    elif tipo == "notificar" and _notify:
        await _notify(msg["datos"])
    elif tipo == "documento":
        from . import telegram_bot
        carpeta = Path(tempfile.mkdtemp(prefix="jarvis_doc_"))
        ruta = carpeta / Path(msg["nombre"]).name
        ruta.write_bytes(base64.b64decode(msg["b64"]))
        try:
            await telegram_bot.send_document_to_owner(str(ruta), msg.get("caption") or ruta.name)
        finally:
            ruta.unlink(missing_ok=True)
            carpeta.rmdir()


# ════════════════════════════════════════════════════════════
#  Lo que usa el servidor
# ════════════════════════════════════════════════════════════

async def atajos(nombres: list[str], texto: str, origen: str, prueba: bool) -> dict | None:
    """Prueba los atajos del PC en orden. None si ninguno aplica (o si el PC está apagado)."""
    if not en_linea():
        return None
    try:
        return await llamar("atajos", {"nombres": nombres, "texto": texto, "origen": origen, "prueba": prueba},
                            timeout=300)
    except PCDesconectado:
        return None
    except (ErrorRemoto, asyncio.TimeoutError) as e:
        return {"respuesta": f"⚠️ El PC tuvo un problema con eso: {e}", "accion": None}


async def herramienta(nombre: str, args: dict, ctx: dict, prueba: bool) -> dict:
    if not en_linea():
        return {"error": APAGADO}
    try:
        r = await llamar("herramienta", {"nombre": nombre, "args": args,
                                         "ctx": {"origen": ctx.get("origen", "pc")}, "prueba": prueba}, timeout=600)
    except PCDesconectado:
        return {"error": APAGADO}
    except (ErrorRemoto, asyncio.TimeoutError) as e:
        return {"error": f"El PC no pudo hacerlo: {e}"}
    if r.get("accion"):
        ctx["accion"] = r["accion"]
    return r.get("resultado") or {}


async def http(metodo: str, ruta: str, query: str, cuerpo: bytes, prueba: bool) -> tuple[int, object]:
    if not en_linea():
        return 503, {"detail": APAGADO}
    try:
        r = await llamar("http", {"metodo": metodo, "ruta": ruta, "query": query,
                                  "cuerpo": cuerpo.decode("utf-8", "replace"), "prueba": prueba}, timeout=120)
        return r["status"], r["cuerpo"]
    except PCDesconectado:
        return 503, {"detail": APAGADO}
    except (ErrorRemoto, asyncio.TimeoutError) as e:
        return 502, {"detail": f"El PC no respondió: {e}"}


# ── Primitivas del PC usadas por servicios del servidor (proxies) ──

# Lecturas que se contestan con el último estado reportado por el agente (no bloquean)
LECTURAS = {("blocker", "es_admin"): ("es_admin", True),
            ("blocker", "youtube_bloqueado"): ("youtube_bloqueado", False),
            ("blocker", "estado_filtro"): ("filtro", {"activo": None, "metodo": "dns", "dominios": 0,
                                                      "admin": True, "pc": "apagado"}),
            ("reunion_service", "grabando"): ("grabando", False)}
# Valor si el PC está apagado
POR_DEFECTO = {"bloquear_grupos": {"ok": False, "sitios": 0, "procesos": []}, "cerrar_procesos": [], "pedir_desactivar_filtro": {"estado": "en_espera",
               "minutos": "?"}, "cancelar_desactivar_filtro": False, "aplicar_filtro_adulto": {"activo": False},
               "reactivar_filtro": {"activo": False}, "abrir_en_pc": False, "tecla_multimedia": False,
               "ventana_activa": ""}
PROXIES = {
    "blocker": ["es_admin", "bloquear_grupos", "desbloquear_enfoque", "bloquear_seccion", "quitar_seccion",
                "youtube_bloqueado", "cerrar_procesos", "aplicar_filtro_adulto", "estado_filtro",
                "pedir_desactivar_filtro", "cancelar_desactivar_filtro", "reactivar_filtro"],
    "music_service": ["abrir_en_pc", "tecla_multimedia"],
    "reunion_service": ["grabando"],
    "pc_control": ["ventana_activa"],
}


def _proxy(modulo: str, nombre: str, original):
    defecto = POR_DEFECTO.get(nombre)
    lectura = LECTURAS.get((modulo, nombre))

    if inspect.iscoroutinefunction(original):
        async def proxy_async(*args, **kwargs):
            try:
                return await llamar("fn", {"modulo": modulo, "fn": nombre, "args": args, "kwargs": kwargs},
                                    timeout=120)
            except (PCDesconectado, ErrorRemoto, asyncio.TimeoutError) as e:
                print(f"🖥️ {modulo}.{nombre} no se ejecutó en el PC: {e!r}")
                return defecto
        return proxy_async

    def proxy(*args, **kwargs):
        if lectura and not args and not kwargs:
            clave, valor = lectura
            return estado.get(clave, valor) if en_linea() else valor
        try:
            asyncio.get_running_loop()
            en_bucle = True
        except RuntimeError:
            en_bucle = False
        datos = {"modulo": modulo, "fn": nombre, "args": args, "kwargs": kwargs}
        if en_bucle:
            # Llamada síncrona dentro del bucle: se envía sin esperar (no se puede bloquear el servidor)
            if en_linea():
                asyncio.ensure_future(_seguro(llamar("fn", datos)))
                return True
            return defecto
        # Desde un hilo (asyncio.to_thread): se espera la respuesta real
        if not en_linea() or _loop is None:
            return defecto
        try:
            return asyncio.run_coroutine_threadsafe(llamar("fn", datos, timeout=120), _loop).result(130)
        except Exception as e:
            print(f"🖥️ {modulo}.{nombre} no se ejecutó en el PC: {e!r}")
            return defecto
    return proxy


def instalar_proxies():
    """Solo en el servidor: las primitivas del PC pasan a ejecutarse en el agente."""
    import importlib
    global _loop
    _loop = asyncio.get_running_loop()
    for modulo, nombres in PROXIES.items():
        m = importlib.import_module(f".{modulo}", __package__)
        for n in nombres:
            original = getattr(m, n)
            if not getattr(original, "_es_proxy", False):
                p = _proxy(modulo, n, original)
                p._es_proxy = True
                setattr(m, n, p)
    print("🖥️ Primitivas del PC conectadas al agente")
