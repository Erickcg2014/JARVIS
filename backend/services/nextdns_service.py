"""
backend/services/nextdns_service.py — Bloqueos del CELULAR con NextDNS (corre en el servidor)

El celular usa NextDNS como «DNS privado» (MotoG15-<perfil>.dns.nextdns.io). Jarvis maneja la lista negra
del perfil por la API para bloquear lo que distrae según el momento:

  • Modo de enfoque (estudio, trabajo, ajedrez…) y bloqueo por procrastinación → DISTRACCIONES
  • SOS → DISTRACCIONES + BUSCADORES (no se puede buscar nada), 3 horas, no se puede desbloquear
  • Noche (10:00 p. m. – 6:00 a. m.) → DISTRACCIONES + BUSCADORES, no se puede desbloquear
  • Límite diario (2 h por red social, estimado con los registros) → esa red hasta medianoche
  • «Jarvis, bloquea el celular (por 2 horas)» → DISTRACCIONES

NUNCA se bloquea: WhatsApp, llamadas/SMS (no usan DNS), Spotify, Gmail, Maps, Jarvis (van a la lista blanca).

Además vigila:
  • Distracción en el celular durante un bloque de estudio/trabajo (registros) → aviso; a la 2.ª, bloqueo.
  • Si el celular deja de usar NextDNS (quitaron el DNS privado) → aviso por Telegram.
  • Consumo del plan gratuito (300.000 consultas/mes) → aviso al 80 %.

.env:  NEXTDNS_API_KEY=…   NEXTDNS_PERFIL=f35166   NEXTDNS_DISPOSITIVO=MotoG15 (opcional)
"""
import asyncio
import os
import re
from datetime import datetime, timedelta

import httpx

from . import productividad_db as pdb
from .music_service import norm

API = "https://api.nextdns.io"
CUPO_MES = 300_000

DOMINIOS = {
    "youtube": ["youtube.com", "youtu.be", "ytimg.com", "googlevideo.com", "youtubei.googleapis.com",
                "youtube.googleapis.com", "youtube-nocookie.com", "music.youtube.com"],   # YouTube Music también
    "tiktok": ["tiktok.com", "tiktokv.com", "tiktokcdn.com", "tiktokcdn-us.com", "byteoversea.com",
               "ibytedtos.com", "musical.ly", "tiktokw.us"],
    "instagram": ["instagram.com", "cdninstagram.com", "ig.me"],
    "facebook": ["facebook.com", "fb.com", "fbcdn.net", "fb.watch"],
    "netflix": ["netflix.com", "nflxvideo.net", "nflximg.net", "nflxext.com", "nflxso.net"],
    "ajedrez": ["chess.com", "chesscomfiles.com", "lichess.org", "lichess1.org", "chess24.com"],
    "buscadores": ["www.google.com", "www.google.com.co", "google.com.co", "images.google.com", "bing.com",
                   "duckduckgo.com", "search.yahoo.com", "yandex.com", "ecosia.org", "search.brave.com",
                   "startpage.com", "you.com", "perplexity.ai"],
}
NOMBRES = {"youtube": "YouTube", "tiktok": "TikTok", "instagram": "Instagram", "facebook": "Facebook",
           "netflix": "Netflix", "ajedrez": "ajedrez (Chess.com/Lichess)", "buscadores": "buscadores"}
DISTRACCIONES = ["youtube", "tiktok", "instagram", "facebook", "netflix", "ajedrez"]
ESTRICTO = DISTRACCIONES + ["buscadores"]
REDES_CON_LIMITE = {"instagram": 120, "facebook": 120, "tiktok": 120}          # minutos al día
# Lista blanca: gana sobre la lista negra (WhatsApp nunca se cae por un bloqueo)
PROTEGIDOS = ["whatsapp.com", "whatsapp.net", "wa.me", "spotify.com", "scdn.co", "spotifycdn.com",
              "jarvis-erick.duckdns.org"]
NOCHE = (22, 6)                       # 10:00 p. m. → 6:00 a. m.
INAMOVIBLES = {"sos", "noche", "limite", "modo", "procrastinacion"}   # solo «manual» se quita con la voz

_notify = None
_ultimo_aplicado: set[str] | None = None
_ultima_conciliacion = datetime.min
_strikes: dict[int, int] = {}


def set_notify(fn):
    global _notify
    _notify = fn


async def _avisar(mensaje: str):
    if _notify:
        await _notify({"tipo": "privado", "mensaje": mensaje, "botones": []})


def activo() -> bool:
    return bool(os.getenv("NEXTDNS_API_KEY") and os.getenv("NEXTDNS_PERFIL"))


def _dispositivo() -> str:
    return os.getenv("NEXTDNS_DISPOSITIVO", "MotoG15")


# ── API ───────────────────────────────────────────────────────

async def _api(metodo: str, ruta: str, **kw) -> dict:
    perfil = os.getenv("NEXTDNS_PERFIL", "")
    cabeceras = {"X-Api-Key": os.getenv("NEXTDNS_API_KEY", ""), "Accept": "application/json",
                 # Sin un User-Agent propio, Cloudflare a veces rechaza clientes de Python (error 1010)
                 "User-Agent": "Jarvis/2.0 (asistente personal)"}
    async with httpx.AsyncClient(base_url=f"{API}/profiles/{perfil}", timeout=20, headers=cabeceras) as c:
        r = await c.request(metodo, ruta, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"NextDNS {metodo} {ruta} → {r.status_code}: {r.text[:200]}")
    return r.json() if r.content else {}


async def _lista(nombre: str) -> dict[str, bool]:
    datos = (await _api("GET", f"/{nombre}")).get("data") or []
    return {d["id"]: bool(d.get("active", True)) for d in datos}


async def _poner(nombre: str, dominio: str, activo_: bool, actual: dict[str, bool]):
    if dominio not in actual:
        if activo_:
            await _api("POST", f"/{nombre}", json={"id": dominio, "active": True})
    elif actual[dominio] != activo_:
        await _api("PATCH", f"/{nombre}/{dominio}", json={"active": activo_})


# ── Qué debe estar bloqueado ahora ────────────────────────────

def _motivos() -> dict:
    """{motivo: {"grupos": [...], "hasta": iso}} vigentes (los vencidos se limpian)."""
    ahora = pdb.ahora()
    m = pdb.ajuste("nextdns_motivos") or {}
    vigentes = {k: v for k, v in m.items() if datetime.fromisoformat(v["hasta"]) > ahora}
    if vigentes != m:
        pdb.guardar_ajuste("nextdns_motivos", vigentes)
    return vigentes


def es_noche(ahora: datetime | None = None) -> bool:
    h = (ahora or pdb.ahora()).hour
    return h >= NOCHE[0] or h < NOCHE[1]


def _limites_hoy() -> list[str]:
    hoy = pdb.hoy().isoformat()
    return [g for g, f in (pdb.ajuste("nextdns_limites") or {}).items() if f == hoy]


def grupos_deseados() -> dict[str, list[str]]:
    """Grupo → motivos que lo bloquean ahora."""
    res: dict[str, list[str]] = {}
    for motivo, v in _motivos().items():
        for g in v["grupos"]:
            res.setdefault(g, []).append(motivo)
    if es_noche():
        for g in ESTRICTO:
            res.setdefault(g, []).append("noche")
    for g in _limites_hoy():
        res.setdefault(g, []).append("limite")
    return res


async def sincronizar(forzar: bool = False):
    """Deja la lista negra de NextDNS igual a lo que toca ahora (solo toca los dominios que maneja Jarvis)."""
    global _ultimo_aplicado, _ultima_conciliacion
    if not activo():
        return
    deseados = {d for g in grupos_deseados() for d in DOMINIOS[g]}
    ahora = datetime.now()
    if not forzar and deseados == _ultimo_aplicado and ahora - _ultima_conciliacion < timedelta(minutes=30):
        return
    negra = await _lista("denylist")
    for g, dominios in DOMINIOS.items():
        for d in dominios:
            await _poner("denylist", d, d in deseados, negra)
    blanca = await _lista("allowlist")
    for d in PROTEGIDOS:
        await _poner("allowlist", d, True, blanca)
    _ultimo_aplicado, _ultima_conciliacion = deseados, ahora


async def aplicar(motivo: str, grupos: list[str], minutos: int) -> str:
    """Bloquea esos grupos en el celular por `minutos` (si ya había un bloqueo del mismo motivo, se amplía)."""
    if not activo():
        return ""
    m = pdb.ajuste("nextdns_motivos") or {}
    hasta = pdb.ahora() + timedelta(minutes=max(1, int(minutos)))
    previo = m.get(motivo)
    if previo and datetime.fromisoformat(previo["hasta"]) > hasta:
        hasta = datetime.fromisoformat(previo["hasta"])
    m[motivo] = {"grupos": sorted(set(grupos) | set(previo["grupos"] if previo else [])),
                 "hasta": hasta.isoformat(timespec="seconds")}
    pdb.guardar_ajuste("nextdns_motivos", m)
    try:
        await sincronizar(forzar=True)
    except Exception as e:
        print(f"❌ NextDNS: no pude bloquear el celular ({e})")
        return "⚠️ No pude bloquear el celular (NextDNS no respondió)."
    return "📱 Celular bloqueado también."


async def quitar(motivo: str):
    if not activo():
        return
    m = pdb.ajuste("nextdns_motivos") or {}
    if m.pop(motivo, None) is not None:
        pdb.guardar_ajuste("nextdns_motivos", m)
        try:
            await sincronizar(forzar=True)
        except Exception as e:
            print(f"❌ NextDNS: no pude desbloquear el celular ({e})")


# ── Registros: detección, límites, vigilante del DNS ──────────

async def _registros(desde_min: int, limite: int = 1000) -> list[dict]:
    datos = (await _api("GET", "/logs", params={"from": f"-{desde_min}m", "limit": limite})).get("data") or []
    disp = norm(_dispositivo())
    return [r for r in datos if norm(((r.get("device") or {}).get("name") or "")) == disp] if disp else datos


def _grupo_de(dominio: str) -> str | None:
    dominio = (dominio or "").lower()
    for g in DISTRACCIONES:
        if any(dominio == d or dominio.endswith("." + d) for d in DOMINIOS[g]):
            return g
    return None


def _minutos_por_grupo(registros: list[dict], min_consultas: int = 3) -> dict[str, set[str]]:
    """Minutos (HH:MM) con uso real de cada app: al menos 3 consultas en ese minuto (filtra el ruido de fondo)."""
    cuenta: dict[tuple[str, str], int] = {}
    for r in registros:
        if r.get("status") == "blocked":
            continue
        g = _grupo_de(r.get("domain", ""))
        if g:
            minuto = (r.get("timestamp") or "")[:16]
            cuenta[(g, minuto)] = cuenta.get((g, minuto), 0) + 1
    res: dict[str, set[str]] = {}
    for (g, minuto), n in cuenta.items():
        if n >= min_consultas:
            res.setdefault(g, set()).add(minuto)
    return res


async def _contar_uso(registros: list[dict]):
    """Suma minutos de uso por red social hoy; si pasa del límite, la bloquea hasta medianoche."""
    hoy = pdb.hoy().isoformat()
    uso = pdb.ajuste("nextdns_uso") or {}
    if uso.get("fecha") != hoy:
        uso = {"fecha": hoy, "minutos": {}}
    for g, minutos in _minutos_por_grupo(registros).items():
        previos = set(uso["minutos"].get(g, []))
        uso["minutos"][g] = sorted(previos | minutos)
    pdb.guardar_ajuste("nextdns_uso", uso)
    limites = pdb.ajuste("nextdns_limites") or {}
    for g, tope in REDES_CON_LIMITE.items():
        if len(uso["minutos"].get(g, [])) >= tope and limites.get(g) != hoy:
            limites[g] = hoy
            pdb.guardar_ajuste("nextdns_limites", limites)
            await sincronizar(forzar=True)
            await _avisar(f"⏱️ Señor, hoy ya lleva unas {tope // 60} h en {NOMBRES[g]} desde el celular. "
                          "Queda bloqueado hasta mañana.")


def _bloque_de_enfoque() -> dict | None:
    """El bloque de estudio/trabajo que va ahora (si lo hay y no está hecho)."""
    from .horario_service import bloques_de, BLOQUEABLES
    ahora = pdb.ahora()
    m = ahora.hour * 60 + ahora.minute
    for b in bloques_de(ahora.date()):
        if b.get("clave") in BLOQUEABLES and b["estado"] not in ("hecho", "omitido", "reemplazado"):
            h, mm = map(int, b["hora"].split(":")[:2])
            if h * 60 + mm <= m < h * 60 + mm + int(b["duracion"]):
                return b
    return None


async def _detectar(registros: list[dict]):
    """Distracción en el celular en pleno bloque de estudio/trabajo: aviso; a la segunda, bloqueo."""
    b = _bloque_de_enfoque()
    if not b:
        return
    usados = [g for g, minutos in _minutos_por_grupo(registros).items() if len(minutos) >= 2]
    if not usados:
        return
    n = _strikes.get(b["id"], 0) + 1
    _strikes[b["id"]] = n
    apps = ", ".join(NOMBRES[g] for g in usados)
    if n == 1:
        await _avisar(f"👀 Señor, está en {apps} desde el celular y ahora toca {b['titulo'].lower()}. "
                      "Suéltelo; si sigue, lo bloqueo.")
    elif n == 2:
        h, mm = map(int, b["hora"].split(":")[:2])
        ahora = pdb.ahora()
        restante = max(15, h * 60 + mm + int(b["duracion"]) - (ahora.hour * 60 + ahora.minute))
        await aplicar("procrastinacion", DISTRACCIONES, restante)
        await _avisar(f"🔒 Segunda vez con {apps} en el celular. Lo bloqueé hasta que termine "
                      f"{b['titulo'].lower()}.")


async def _vigilar_dns(registros_hora: list[dict]):
    """Si el celular lleva más de 1 hora sin consultar NextDNS (de día), alguien quitó el DNS privado."""
    ahora = pdb.ahora()
    if not (7 <= ahora.hour < 22):
        return
    if registros_hora:
        pdb.guardar_ajuste("nextdns_ultimo_contacto", ahora.isoformat(timespec="minutes"))
        return
    ultimo_aviso = pdb.ajuste("nextdns_aviso_dns")
    if ultimo_aviso and ahora - datetime.fromisoformat(ultimo_aviso) < timedelta(hours=3):
        return
    pdb.guardar_ajuste("nextdns_aviso_dns", ahora.isoformat(timespec="minutes"))
    await _avisar("⚠️ Señor, el celular lleva más de 1 hora sin usar el filtro NextDNS. Si quitó el DNS privado, "
                  "vuelva a ponerlo: Ajustes → Red e Internet → DNS privado → "
                  f"{_dispositivo()}-{os.getenv('NEXTDNS_PERFIL', '')}.dns.nextdns.io")


async def consumo_mes() -> int | None:
    inicio = pdb.hoy().replace(day=1).isoformat()
    try:
        datos = (await _api("GET", "/analytics/status", params={"from": inicio})).get("data") or []
        return sum(int(d.get("queries", 0)) for d in datos)
    except Exception:
        return None


async def _revisar_cupo():
    hoy = pdb.hoy().isoformat()
    if pdb.ajuste("nextdns_cupo_revisado") == hoy:
        return
    pdb.guardar_ajuste("nextdns_cupo_revisado", hoy)
    usado = await consumo_mes()
    if usado and usado >= CUPO_MES * 0.8 and pdb.ajuste("nextdns_cupo_aviso") != hoy[:7]:
        pdb.guardar_ajuste("nextdns_cupo_aviso", hoy[:7])
        await _avisar(f"📊 NextDNS: este mes van {usado:,} de {CUPO_MES:,} consultas gratis. Si se acaban, el "
                      "celular queda sin filtro hasta el 1.º (el plan Pro cuesta US$1,99/mes).".replace(",", "."))


async def vigilar():
    """Cada minuto: aplica lo que toca. Cada 3 min: registros (detección y límites). Cada día: cupo."""
    if not activo():
        return
    print("📱 NextDNS: bloqueos del celular activos")
    vuelta = 0
    while True:
        try:
            await sincronizar()
            if vuelta % 3 == 0:
                registros = await _registros(4)
                await _contar_uso(registros)
                await _detectar(registros)
            if vuelta % 15 == 0:
                await _vigilar_dns(await _registros(60, limite=50))
                await _revisar_cupo()
        except Exception as e:
            print(f"❌ NextDNS: {e}")
        vuelta += 1
        await asyncio.sleep(60)


# ── Atajos ────────────────────────────────────────────────────

def _hasta_texto(iso: str) -> str:
    from .planificador import h12
    return h12(iso[11:16])


def estado_texto() -> str:
    if not activo():
        return "📱 El filtro del celular (NextDNS) no está configurado en el servidor."
    deseados = grupos_deseados()
    lineas = ["📱 Celular:"]
    if deseados:
        motivos = _motivos()
        for g, ms in sorted(deseados.items()):
            hasta = ("6:00 a. m." if "noche" in ms else "medianoche" if "limite" in ms
                     else _hasta_texto(max(motivos[x]["hasta"] for x in ms if x in motivos)))
            lineas.append(f"  🔒 {NOMBRES[g]} — {', '.join(ms)} (hasta {hasta})")
    else:
        lineas.append("  🔓 Sin bloqueos ahora (contenido para adultos: siempre bloqueado).")
    uso = pdb.ajuste("nextdns_uso") or {}
    if uso.get("fecha") == pdb.hoy().isoformat() and uso.get("minutos"):
        lineas.append("⏱️ Uso hoy (aprox.): " + ", ".join(
            f"{NOMBRES[g]} {len(m)} min" + (f"/{REDES_CON_LIMITE[g]}" if g in REDES_CON_LIMITE else "")
            for g, m in uso["minutos"].items()))
    contacto = pdb.ajuste("nextdns_ultimo_contacto")
    if contacto:
        lineas.append(f"📡 Último contacto del celular con el filtro: {_hasta_texto(contacto)}")
    return "\n".join(lineas)


async def manejar(texto: str, origen: str = "pc") -> dict | None:
    t = norm(texto)
    t = re.sub(r"^(?:oye |hey )?jarvis,? ", "", t)
    if re.fullmatch(r"(?:como (?:esta|va) el celular|estado del celular|(?:que )?bloqueos (?:tiene |hay en )?(?:el|del) "
                    r"celular|celular)", t):
        return {"respuesta": estado_texto(), "accion": None}
    m = re.fullmatch(r"bloquea(?:me)? el celular(?: (?:por|durante) (?P<n>\d+|una|media|dos) (?P<u>horas?|minutos?|min))?", t)
    if m:
        n = {"una": 1, "media": 0.5, "dos": 2}.get(m.group("n") or "", None)
        n = n if n is not None else int(m.group("n") or 60)
        minutos = int(n * 60) if (m.group("u") or "").startswith("hora") else int(n if m.group("n") else 60)
        r = await aplicar("manual", DISTRACCIONES, minutos)
        from .planificador import h12
        fin = h12((pdb.ahora() + timedelta(minutes=minutos)).strftime("%H:%M"))
        return {"respuesta": (f"🔒 Listo, señor: celular sin distracciones hasta las {fin} "
                              f"(WhatsApp, llamadas y Spotify siguen funcionando). " + r).strip(), "accion": None}
    if re.fullmatch(r"(?:desbloquea|libera|quita el bloqueo (?:de|del)) (?:el )?celular", t):
        await quitar("manual")
        deseados = grupos_deseados()
        duros = sorted({x for ms in deseados.values() for x in ms if x in INAMOVIBLES})
        if duros:
            textos = {"sos": "el SOS", "noche": "el horario de noche (hasta las 6:00 a. m.)", "limite": "el límite diario",
                      "modo": "el modo de enfoque (se levanta cuando termine)",
                      "procrastinacion": "el bloqueo por procrastinación (hasta que termine el bloque)"}
            lista = " y ".join(textos[d] for d in duros)
            return {"respuesta": f"No, señor. {lista[:1].upper()}{lista[1:]} no se puede levantar: ese bloqueo es "
                                 "justo para los momentos de tentación.",
                    "accion": None}
        return {"respuesta": "🔓 Listo, celular desbloqueado.", "accion": None}
    return None
