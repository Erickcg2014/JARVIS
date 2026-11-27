"""
backend/services/voz_service.py — Voz de Jarvis con Fish Audio

- Usa el modelo gratuito "s2.1-pro-free" con la voz "Jarvis (español latino)".
- Cada frase se guarda en backend/data/voz_cache/: la segunda vez sale del disco, al
  instante y sin gastar nada ("Sí, señor", la presentación, etc.).
- Si no hay clave o Fish falla (sin crédito, clave mala, caído, sin internet), imprime el
  error en la consola y devuelve None: la app usa la voz local del navegador. Tras un fallo,
  Fish se pausa unos minutos (1 a 60 según el error) para no hacer esperar cada respuesta.
- No hace falta el SDK de Fish: es una sola petición HTTP con httpx (ya instalado).

.env:
    FISH_API_KEY=...            (obligatoria para activar esta voz)
    FISH_VOICE_ID=21adf3cda02a4aa88dc593353cc9d715   (opcional, esta es la de Jarvis)
    FISH_MODEL=s2.1-pro-free    (opcional)
    FISH_VELOCIDAD=1.0          (opcional, 0.5 a 2.0)
"""
import asyncio
import hashlib
import os
import re
import time
from pathlib import Path

import httpx

from . import metricas

URL = "https://api.fish.audio/v1/tts"
VOZ_JARVIS = "21adf3cda02a4aa88dc593353cc9d715"
CACHE = Path(__file__).resolve().parents[1] / "data" / "voz_cache"
MAX_CARACTERES = 1500

# Frases que conviene tener listas desde que arranca (respuesta instantánea)
# (la app las pide tal cual, con las mismas etiquetas)
# Se generan una vez al arrancar y quedan en disco: suenan al instante
FRASES_FIJAS = [
    "Sí, señor.", "¿En qué le puedo ayudar, señor?", "Con gusto, señor.", "Entendido, señor.", "Listo, señor.",
    "Claro, señor.", "Enseguida, señor.", "Perfecto, señor.", "Así será, señor.", "De nada, señor.",
    "Buenos días, señor.", "Buenas tardes, señor.", "Buenas noches, señor.",
    "Listo, señor. Registrado correctamente.", "Entendido, señor. El horario queda como está.",
    "Perfecto, señor. Seguimos en privado.", "Con gusto, señor. Como hay visitas, se lo envié a su Telegram.",
    "Su PC está apagado o desconectado, señor.", "Señor, no alcancé a armar la respuesta. ¿Me lo repite, por favor?",
]

_bloqueos: dict[str, asyncio.Lock] = {}
_ultimo_error = ""
_pausa_hasta = 0.0          # tras un error, Fish se deja de usar un rato y habla la voz local


class ErrorVoz(Exception):
    """Fallo de Fish Audio con su explicación y cuántos minutos esperar antes de reintentar."""
    def __init__(self, mensaje: str, pausa_min: float):
        super().__init__(mensaje)
        self.pausa_min = pausa_min


def _latencia() -> str:
    """FISH_LATENCIA: 'low' (más rápido), 'balanced' o 'normal' (mejor calidad). Gratis en todos."""
    v = os.getenv("FISH_LATENCIA", "balanced").strip().lower()
    return v if v in ("low", "balanced", "normal") else "balanced"


def _modelo() -> str:
    return os.getenv("FISH_MODEL", "s2.1-pro-free")


def _clave() -> str:
    return os.getenv("FISH_API_KEY", "").strip()


def activa() -> bool:
    """Hay clave y Fish no está en pausa por un error reciente."""
    return bool(_clave()) and time.time() >= _pausa_hasta


def estado() -> dict:
    return {
        "activa": activa(),
        "proveedor": "fish" if activa() else "navegador",
        "modelo": _modelo(),
        "uso_24h": metricas.resumen_voz(24),
        "en_cache": len(list(CACHE.glob("*.mp3"))) if CACHE.exists() else 0,
        "ultimo_error": _ultimo_error,
        "pausada_hasta": time.strftime("%H:%M:%S", time.localtime(_pausa_hasta)) if _pausa_hasta > time.time() else None,
    }


def _explicar(r: httpx.Response) -> ErrorVoz:
    detalle = r.text[:200].replace("\n", " ")
    if r.status_code == 401:
        return ErrorVoz(f"clave inválida (401). Revisa FISH_API_KEY en .env. {detalle}", 60)
    if r.status_code == 402:
        return ErrorVoz(f"sin crédito o el modelo gratuito ya no está disponible (402). {detalle}", 60)
    if r.status_code == 403:
        return ErrorVoz(f"acceso denegado a esta voz o modelo (403). {detalle}", 60)
    if r.status_code == 404:
        return ErrorVoz(f"no existe la voz FISH_VOICE_ID (404). {detalle}", 60)
    if r.status_code == 429:
        return ErrorVoz(f"demasiadas peticiones (429). {detalle}", 1)
    if r.status_code >= 500:
        return ErrorVoz(f"Fish Audio no está disponible ({r.status_code}). {detalle}", 2)
    return ErrorVoz(f"HTTP {r.status_code}: {detalle}", 5)


# Etiquetas de Fish: [tono sereno], [pausa breve], [sighing]… (máx. 40 caracteres)
ETIQUETA = re.compile(r"\[[^\]\n]{1,40}\]")


# Solo las pausas sonaron bien en las pruebas; los tonos casi no cambiaban la voz.
PAUSA = re.compile(r"\[(?:pausa(?: breve| larga)?|pause|long pause)\]", re.IGNORECASE)


def modo_etiquetas() -> str:
    """FISH_ETIQUETAS: 'pausas' (por defecto) | 'todas' | '0' (ninguna)."""
    v = os.getenv("FISH_ETIQUETAS", "pausas").strip().lower()
    return {"1": "todas", "todas": "todas", "0": "0", "ninguna": "0"}.get(v, "pausas")


# "Señor, va atrasado" → "Señor, [pausa breve] va atrasado". Solo si después sigue texto
# (al final no hace falta) y si no hay ya una pausa. "señor Erick" no se toca.
_SENOR = re.compile(r"(\bseñor[,.!?;:]) (?!\[pausa)(?=\S)", re.IGNORECASE)


def _pausa_tras_senor(t: str) -> str:
    if modo_etiquetas() == "0" or os.getenv("FISH_PAUSA_SENOR", "1").strip() == "0":
        return t
    return _SENOR.sub(r"\1 [pausa breve] ", t)


def _filtrar_etiquetas(t: str) -> str:
    modo = modo_etiquetas()
    if modo == "todas":
        return t
    if modo == "0":
        return ETIQUETA.sub("", t)
    return ETIQUETA.sub(lambda m: m.group(0) if PAUSA.fullmatch(m.group(0)) else "", t)


def tiene_etiquetas(texto: str) -> bool:
    return bool(ETIQUETA.search(texto or ""))


def quitar_etiquetas(texto: str) -> str:
    """Para mostrar en el chat y Telegram: sin [etiquetas] ni espacios dobles."""
    t = ETIQUETA.sub("", texto or "")
    t = re.sub(r"[ \t]{2,}", " ", t)
    return re.sub(r" +([,.;:!?])", r"\1", t).strip()


def limpiar_para_voz(texto: str) -> str:
    """Quita emojis, markdown y enlaces (la voz no debe leer 'asterisco' ni 'cohete').
    De las [etiquetas] quedan las que permita FISH_ETIQUETAS (por defecto, solo las pausas)."""
    t = re.sub(r"https?://\S+", "", texto)
    t = _filtrar_etiquetas(t)
    t = _pausa_tras_senor(t)
    t = re.sub(r"[*_`#>~|]", "", t)
    t = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]", "", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r" +([,.;:!?])", r"\1", t)
    t = re.sub(r"\n{2,}", "\n", t)
    return t.strip()


def _archivo(texto: str) -> Path:
    llave = f"{os.getenv('FISH_VOICE_ID', VOZ_JARVIS)}|{os.getenv('FISH_VELOCIDAD', '1.0')}|{_latencia()}|{texto}"
    return CACHE / f"{hashlib.sha1(llave.encode('utf-8')).hexdigest()}.mp3"


async def sintetizar(texto: str) -> bytes | None:
    """MP3 con la voz de Jarvis, o None si no se pudo (la app usará la voz del navegador)."""
    global _ultimo_error
    texto = limpiar_para_voz(texto)[:MAX_CARACTERES]
    if not texto:
        return None
    ruta = _archivo(texto)
    if ruta.exists():                     # lo ya generado suena aunque Fish esté caído
        metricas.registrar_voz("cache", texto, _modelo())
        return ruta.read_bytes()
    if not activa():
        return None

    # Si llegan dos pedidos iguales a la vez (p. ej. "Sí, señor"), solo uno va a Fish
    candado = _bloqueos.setdefault(ruta.name, asyncio.Lock())
    async with candado:
        try:
            if ruta.exists():
                return ruta.read_bytes()
            if not activa():                  # otra petición acaba de fallar
                return None
            t0 = time.perf_counter()
            try:
                audio = await _pedir_a_fish(texto)
            except ErrorVoz as e:
                _registrar_fallo(texto, str(e), e.pausa_min)
                return None
            except (httpx.TimeoutException, httpx.ConnectError) as e:
                _registrar_fallo(texto, f"sin conexión con Fish Audio ({type(e).__name__})", 2)
                return None
            except Exception as e:
                _registrar_fallo(texto, f"error inesperado: {e!r}", 5)
                return None
            metricas.registrar_voz("fish", texto, _modelo(), (time.perf_counter() - t0) * 1000)
            CACHE.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(audio)
            _ultimo_error = ""
            return audio
        finally:
            _bloqueos.pop(ruta.name, None)


def adelantar(texto: str, cuantos: int = 2):
    """Encarga YA a Fish los primeros trozos de una respuesta (mientras el navegador la recibe).
    Cuando el navegador pida /voz/tts de ese trozo, lo espera con el mismo candado o ya está en disco."""
    if not texto or not activa():
        return
    for trozo in partir(texto)[:cuantos]:
        if not _archivo(limpiar_para_voz(trozo)[:MAX_CARACTERES]).exists():
            asyncio.get_running_loop().create_task(sintetizar(trozo))


def en_cache(trozos: list[str]) -> bool:
    return bool(trozos) and all(_archivo(t).exists() for t in trozos)


async def _pedir_a_fish(texto: str) -> bytes:
    async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5)) as cliente:
        r = await cliente.post(
            URL,
            headers={
                "Authorization": f"Bearer {_clave()}",
                "model": _modelo(),
            },
            json={
                "text": texto,
                "reference_id": os.getenv("FISH_VOICE_ID", VOZ_JARVIS),
                "format": "mp3",
                "latency": _latencia(),
                "prosody": {"speed": float(os.getenv("FISH_VELOCIDAD", "1.0"))},
            },
        )
    if r.status_code != 200:
        raise _explicar(r)
    if not r.content or not r.headers.get("content-type", "").startswith("audio"):
        raise ErrorVoz(f"respuesta sin audio ({r.headers.get('content-type')}): {r.text[:150]}", 5)
    return r.content


def _registrar_fallo(texto: str, mensaje: str, pausa_min: float):
    """Imprime el error y deja la voz local unos minutos, para no esperar a Fish en cada frase."""
    global _ultimo_error, _pausa_hasta
    _ultimo_error = mensaje
    _pausa_hasta = time.time() + pausa_min * 60
    print(f"⚠️ Voz Fish: {mensaje} → uso la voz local por {pausa_min:g} min")
    metricas.registrar_voz("fallo", texto, _modelo(), error=mensaje)


async def precalentar():
    """Genera al arrancar las frases fijas y la presentación (solo la primera vez; luego ya están en disco)."""
    if not activa():
        return
    from .identidad import PRESENTACION_VOZ
    for frase in [*FRASES_FIJAS, *partir(PRESENTACION_VOZ)]:
        if not await sintetizar(frase):
            print("🎙️ Voz de Jarvis: Fish no respondió, usaré la voz local por ahora")
            return
    print("🎙️ Voz de Jarvis lista (Fish Audio)")


def partir(texto: str, maximo: int = 260, primero: int = 70, segundo: int = 140) -> list[str]:
    """Divide en trozos por frases, de tamaño creciente (≈110 → 150 → 260 caracteres).
    El primero suena pronto y dura lo suficiente para que, mientras suena, la app genere el
    segundo; el segundo es corto por lo mismo. Así no queda una pausa larga tras las primeras
    palabras (antes el primero podía ser solo «Señor, la grabación se detuvo,» y el segundo
    un bloque de 260 que tardaba varios segundos en generarse)."""
    texto = limpiar_para_voz(texto)
    frases = [f.strip() for f in re.split(r"(?<=[.!?:;])\s+|\n+", texto) if f.strip()]
    piezas = []
    for f in frases:                              # frases muy largas: se parten en comas
        while len(f) > maximo:
            corte = f.rfind(", ", 60, maximo)
            if corte < 0:
                corte = f.rfind(" ", 60, maximo)
            if corte < 0:
                break
            piezas.append(f[:corte + 1].strip())
            f = f[corte + 1:].strip()
        if f:
            piezas.append(f)
    # El primer trozo debe ser corto: si la primera frase es larga, se corta en una coma temprana
    if piezas and len(piezas[0]) > primero + 30:
        corte = piezas[0].find(", ", 20, primero + 30)
        if corte > 0:
            piezas[0:1] = [piezas[0][:corte + 1].strip(), piezas[0][corte + 1:].strip()]
    trozos, actual = [], ""
    for pieza in piezas:
        limite = primero if not trozos else segundo if len(trozos) == 1 else maximo
        if actual and len(actual) + len(pieza) + 1 > limite:
            trozos.append(actual)
            actual = pieza
        else:
            actual = f"{actual} {pieza}".strip()
    if actual:
        trozos.append(actual)
    return trozos
