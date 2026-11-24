"""
backend/services/finanzas_service.py — Jarvis ⇄ Bot de finanzas (contrato v1)

El bot de finanzas (Vercel) es la ÚNICA fuente de verdad. Jarvis nunca toca Google Sheets:
consulta y registra por la API /api/jarvis/v1 con un token propio.

.env:
    FINANZAS_URL=https://finanzas-bot-zeta.vercel.app/api/jarvis/v1
    FINANZAS_TOKEN=...            (el mismo valor de JARVIS_TOKEN en Vercel)

Reglas del contrato:
  - timeout 25 s · caché 2 min de /resumen?ligero=1 · 24 h de /categorias
  - escrituras siempre con id_solicitud; reintento SOLO ante 423 (Retry-After) o error de red,
    con el MISMO id. Nunca se reintenta un 4xx.
  - modo prueba de Jarvis → encabezado X-Jarvis-Prueba: 1 (en POST = dry_run)
  - registrar: /interpretar → confirmación de Erick → /registrar (D3: confirmar siempre el 1.er mes)
  - deshacer: solo el último lote global (409 NO_ES_ULTIMO si después se registró otra cosa)
"""
import asyncio
import os
import time
import uuid

import httpx

from . import metricas
from . import productividad_db as pdb

TIMEOUT = 25.0
CACHE_RESUMEN = 120
CACHE_CATEGORIAS = 24 * 3600

_cache: dict[str, tuple[float, dict]] = {}


class ErrorFinanzas(Exception):
    def __init__(self, codigo: str, texto: str, http: int = 0, datos: dict | None = None):
        super().__init__(texto)
        self.codigo, self.texto, self.http, self.datos = codigo, texto, http, datos or {}


def configurado() -> bool:
    return bool(os.getenv("FINANZAS_URL", "").strip() and os.getenv("FINANZAS_TOKEN", "").strip())


def _base() -> str:
    return os.getenv("FINANZAS_URL", "").rstrip("/")


def _encabezados() -> dict:
    h = {"Authorization": f"Bearer {os.getenv('FINANZAS_TOKEN', '').strip()}"}
    if metricas.es_prueba():
        h["X-Jarvis-Prueba"] = "1"
    return h


async def _pedir(metodo: str, ruta: str, params: dict | None = None, cuerpo: dict | None = None,
                 reintentar: bool = True) -> dict:
    """Devuelve el sobre {ok, datos, texto, error}. Lanza ErrorFinanzas si ok = false."""
    if not configurado():
        raise ErrorFinanzas("SIN_CONFIGURAR", "La conexión con finanzas no está configurada "
                                              "(FINANZAS_URL y FINANZAS_TOKEN en el .env).")
    intentos = 2 if reintentar else 1
    for intento in range(intentos):
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT) as c:
                r = await c.request(metodo, f"{_base()}/{ruta.lstrip('/')}", params=params, json=cuerpo,
                                    headers=_encabezados())
        except (httpx.TimeoutException, httpx.ConnectError) as e:
            if intento + 1 < intentos:
                await asyncio.sleep(2)
                continue
            raise ErrorFinanzas("SIN_CONEXION", "El bot de finanzas no respondió. Intente en un momento.") from e
        # Métricas sin montos ni descripciones: solo ruta, código y tiempo
        print(f"💰 finanzas {metodo} /{ruta} → {r.status_code} · {(time.perf_counter() - t0) * 1000:.0f} ms "
              f"(API {r.headers.get('X-Tiempo-ms', '?')} ms)")
        if r.status_code == 423 and intento + 1 < intentos:
            await asyncio.sleep(float(r.headers.get("Retry-After", "2")))
            continue
        try:
            sobre = r.json()
        except ValueError:
            raise ErrorFinanzas("RESPUESTA_INVALIDA", f"Respuesta inesperada del bot de finanzas ({r.status_code}).",
                                r.status_code)
        if not sobre.get("ok"):
            err = sobre.get("error") or {}
            raise ErrorFinanzas(err.get("codigo", "ERROR"), sobre.get("texto") or err.get("mensaje", "Error"),
                                r.status_code, sobre.get("datos"))
        return sobre
    raise ErrorFinanzas("OCUPADO", "El bot de finanzas está ocupado. Intente de nuevo en unos segundos.")


async def consultar(ruta: str, **params) -> dict:
    """GET con caché donde aplica. Devuelve el sobre completo."""
    params = {k: v for k, v in params.items() if v not in (None, "")}
    clave = f"{ruta}?{sorted(params.items())}"
    vida = CACHE_RESUMEN if ruta == "resumen" and params.get("ligero") else \
        CACHE_CATEGORIAS if ruta == "categorias" else 0
    if vida and clave in _cache and time.time() - _cache[clave][0] < vida:
        return _cache[clave][1]
    sobre = await _pedir("GET", ruta, params=params)
    if vida:
        _cache[clave] = (time.time(), sobre)
    return sobre


def _limpiar_cache():
    for k in [k for k in _cache if k.startswith("resumen")]:
        _cache.pop(k, None)


# ════════════════════════════════════════════════════════════
#  Escritura (siempre tras confirmación)
# ════════════════════════════════════════════════════════════

async def interpretar(movimientos: list[dict] | None = None, texto: str | None = None) -> dict:
    cuerpo = {"movimientos": movimientos} if movimientos else {"texto": texto}
    return await _pedir("POST", "interpretar", cuerpo=cuerpo, reintentar=False)


async def registrar(movimientos: list[dict] | None = None, texto: str | None = None,
                    notificar_telegram: bool = True) -> dict:
    cuerpo = {"movimientos": movimientos} if movimientos else {"texto": texto}
    cuerpo |= {"id_solicitud": str(uuid.uuid4()), "notificar_telegram": notificar_telegram}
    sobre = await _pedir("POST", "registrar", cuerpo=cuerpo)       # reintenta con el MISMO id
    _limpiar_cache()
    lote = (sobre.get("datos") or {}).get("id_lote")
    if lote:
        pdb.guardar_ajuste("finanzas_ultimo_lote", {"id_lote": lote, "texto": sobre.get("texto", ""),
                                                    "hora": pdb.ahora().isoformat(timespec="seconds")})
    return sobre


async def deshacer_ultimo() -> dict:
    ultimo = pdb.ajuste("finanzas_ultimo_lote")
    if not ultimo:
        raise ErrorFinanzas("SIN_LOTE", "No tengo registrado ningún movimiento hecho desde Jarvis.")
    sobre = await _pedir("POST", "deshacer", cuerpo={"id_lote": ultimo["id_lote"], "id_solicitud": str(uuid.uuid4())})
    _limpiar_cache()
    if not metricas.es_prueba():
        pdb.guardar_ajuste("finanzas_ultimo_lote", None)
    return sobre


# ════════════════════════════════════════════════════════════
#  Textos para el plan de la mañana, el cierre y el domingo
# ════════════════════════════════════════════════════════════

def pesos(n: int | float | None) -> str:
    if n is None:
        return "—"
    signo = "−" if n < 0 else ""
    return f"{signo}${abs(int(n)):,}".replace(",", ".")


async def linea_manana() -> str:
    """8:00 · Cuánto puede gastar hoy, cobros de hoy y alertas rojas."""
    if not configurado():
        return ""
    try:
        d = (await consultar("resumen"))["datos"]
    except ErrorFinanzas as e:
        return f"💰 Finanzas: {e.texto}"
    partes = [f"💰 Hoy puede gastar {pesos(d.get('hoy_puedes_gastar'))} (disponible {pesos(d.get('disponible'))})."]
    for c in d.get("cobros_hoy") or []:
        partes.append(f"  • Hoy se cobra {c['servicio']} {pesos(c['valor'])} ({c['cuenta']}).")
    rojas = [a["texto"] for a in d.get("alertas") or [] if isinstance(a, dict) and a.get("nivel") == "rojo"]
    for a in rojas[:3]:
        partes.append(f"  🔴 {a}")
    return "\n".join(partes)


async def linea_noche() -> str:
    """21:00 · Lo gastado hoy, días sin registrar y estado del bot (M8)."""
    if not configurado():
        return ""
    try:
        salud = (await consultar("salud"))["datos"]
        d = (await consultar("resumen", ligero=1))["datos"]
    except ErrorFinanzas as e:
        return f"💰 ⚠️ Finanzas no responde: {e.texto}"
    hoy = d.get("hoy") or {}
    partes = []
    if hoy.get("registros"):
        partes.append(f"💰 Hoy gastó {pesos(hoy.get('gastado_total'))} "
                      f"(día a día {pesos(hoy.get('gastado_dia_a_dia'))}) en {hoy['registros']} registro(s). "
                      f"Mañana puede gastar ~{pesos(d.get('hoy_puedes_gastar'))}.")
    elif d.get("dias_sin_registrar", 0) >= 1:
        partes.append(f"💰 Lleva {d['dias_sin_registrar']} día(s) sin registrar gastos. Si compró algo, "
                      "dígamelo («almuerzo 18 mil, gustos, nequi»).")
    if salud.get("cola"):
        partes.append(f"⚠️ Hay {salud['cola']} registro(s) de finanzas en cola: se guardan con el próximo.")
    cuadre = salud.get("ultimo_cuadre")
    if cuadre and (pdb.hoy() - __import__("datetime").date.fromisoformat(cuadre)).days > 10:
        partes.append(f"⚠️ El último /cuadrar fue el {cuadre}: conviene cuadrar las cuentas.")
    return "\n".join(partes)


async def seccion_semana(lunes) -> tuple[str, dict]:
    """Domingo · Texto para el resumen semanal + datos (para el análisis con IA)."""
    if not configurado():
        return "", {}
    try:
        s = await consultar("semana", desde=lunes.isoformat())
    except ErrorFinanzas as e:
        return f"💰 Finanzas: {e.texto}", {}
    d = s["datos"]
    lineas = ["💰 Finanzas de la semana: " + s.get("texto", "")]
    for m in d.get("metas") or []:
        if isinstance(m, dict):
            lineas.append(f"  {'✅' if m.get('cumple') else '❌'} {m['nombre']}: {pesos(m.get('actual'))} de "
                          f"{pesos(m.get('meta'))} ({m.get('pct')}%)" if m.get("clave") != "dias_con_registro" else
                          f"  {'✅' if m.get('cumple') else '❌'} {m['nombre']}: {m.get('actual')} de {m.get('meta')}")
    resumen_ia = {k: d.get(k) for k in ("gastado", "ingresado", "ahorrado", "dia_a_dia", "top3", "semana_anterior", "metas")}
    return "\n".join(lineas), resumen_ia


# ════════════════════════════════════════════════════════════
#  Fechas de pago → calendario «Jarvis» (D4)
# ════════════════════════════════════════════════════════════

async def sincronizar_calendario_pagos(dias: int = 45) -> int:
    """Crea/actualiza en Google Calendar las fechas de pago (ids estables: no duplica). Devuelve cuántas."""
    if not configurado():
        return 0
    from datetime import datetime as dt
    from . import gcal
    eventos = (await consultar("calendario", dias=dias))["datos"].get("eventos", [])
    mapa = pdb.ajuste("finanzas_eventos_gcal") or {}

    def _hacer():
        n = 0
        for e in eventos:
            if not isinstance(e, dict):
                continue
            inicio = dt.fromisoformat(e["fecha"] + "T09:00:00").replace(tzinfo=pdb.TZ)
            monto = f" · {pesos(e['monto'])}" if e.get("monto") else ""
            limite = f"\nLímite: {e['limite']}" if e.get("limite") and e["limite"] != e["fecha"] else ""
            mapa[e["id"]] = gcal.guardar_evento_simple(
                mapa.get(e["id"]), f"💳 {e['titulo']}{monto}", inicio, 15,
                f"{e.get('descripcion', '')}{limite}\n(Desde el bot de finanzas)", "finanzas", (0, 24 * 60))
            n += 1
        return n
    n = await asyncio.to_thread(_hacer)
    pdb.guardar_ajuste("finanzas_eventos_gcal", mapa)
    return n