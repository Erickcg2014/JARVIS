"""
backend/services/music_service.py — Música de Jarvis (Fase 5)

• Catálogo en backend/data/musica.json (Mix de YouTube + tus playlists).
• Entiende frases como:
      "jarvis actívame"                      → Activación
      "pon música para estudiar"             → Enfoque medio
      "pon salsa"                            → Salsa
      "pon mi playlist gym en aleatorio"     → tu playlist mezclada
      "pon Vivir mi vida de mi playlist gym" → empieza en esa canción
      "pausa" / "siguiente canción"          → teclas multimedia del PC
• Lee tus playlists con yt-dlp (gratis, sin API key). Deben ser públicas u ocultas.
"""
import asyncio
import difflib
import json
import random
import re
import sys
import time
import unicodedata
import webbrowser
from pathlib import Path
from urllib.parse import urlparse, parse_qs

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
CATALOGO = DATA_DIR / "musica.json"
RADIOS = DATA_DIR / "radios.json"
RADIOS_CACHE = DATA_DIR / "radios_cache.json"

# Listas que se agregan solas a tu musica.json si no están (sin tocar tus playlists)
LISTAS_NUEVAS = [
    {"id": "relajacion", "nombre": "Relajación",
     "url": "https://www.youtube.com/watch?v=EcBhzv_ZQY0&list=RDEcBhzv_ZQY0&start_radio=1",
     "frases": ["relajacion", "relajarme", "musica relajante", "algo relajante", "para relajarme",
                "calmarme", "algo para calmarme", "relax"],
     "mensaje": "Algo tranquilo para relajarte. Respira hondo 🌿"},
]
CACHE = DATA_DIR / "playlists_cache.json"
CACHE_TTL = 12 * 3600          # vuelve a leer tus playlists cada 12 h
MAX_COLA = 50                  # YouTube acepta hasta ~50 videos en una cola temporal

# ── Vocabulario ────────────────────────────────────────────────────────────

PALABRAS_MUSICA = {
    "pon", "ponme", "pone", "poner", "reproduce", "reproducir", "reproduceme", "play",
    "musica", "cancion", "canciones", "playlist", "lista", "escuchar", "suena", "colocame",
}
PALABRAS_ALEATORIO = {"aleatorio", "aleatoria", "aleatoriamente", "azar", "shuffle",
                      "mezcla", "mezclada", "mezclado", "revuelto", "revuelta", "random"}
RELLENO = {
    "jarvis", "por", "favor", "porfa", "porfavor", "quiero", "me", "mi", "mis", "la", "el",
    "los", "las", "de", "del", "en", "con", "y", "a", "un", "una", "que", "algo", "modo",
    "empieza", "empezando", "comienza", "desde", "por", "ahora", "un", "poco", "al",
}
CONTROLES = {
    "pausa": ["pausa", "pausar", "pausala", "para la musica", "deten la musica", "detener la musica",
              "quita la musica", "silencio", "reanuda", "reanudar", "continua la musica",
              "sigue la musica", "play pausa"],
    "siguiente": ["siguiente cancion", "siguiente", "salta", "saltala", "otra cancion",
                  "cambia la cancion", "pasa la cancion", "next"],
    "anterior": ["cancion anterior", "anterior", "la de antes", "vuelve a la anterior", "atras"],
}


def norm(texto: str) -> str:
    """minúsculas, sin tildes ni signos: 'Jarvis, ¡actívame!' → 'jarvis activame'"""
    t = unicodedata.normalize("NFD", texto.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"[^a-z0-9ñ\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _contiene(texto: str, frase: str) -> bool:
    return re.search(rf"(^| ){re.escape(frase)}( |$)", texto) is not None


# ── Catálogo ───────────────────────────────────────────────────────────────

def cargar_catalogo() -> dict:
    if not CATALOGO.exists():
        return {"listas": [], "mis_playlists": []}
    data = json.loads(CATALOGO.read_text(encoding="utf-8"))
    ids = {l["id"] for l in data.get("listas", [])}
    faltan = [l for l in LISTAS_NUEVAS if l["id"] not in ids]
    if faltan:
        data.setdefault("listas", []).extend(faltan)
        guardar_catalogo(data)
        print(f"🎵 Listas agregadas a musica.json: {', '.join(l['nombre'] for l in faltan)}")
    return data


def cargar_radios() -> dict:
    try:
        return json.loads(RADIOS.read_text(encoding="utf-8"))
    except Exception:
        return {"predeterminada": None, "frases_generales": [], "emisoras": []}


def guardar_catalogo(data: dict):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CATALOGO.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def todas_las_listas() -> list[dict]:
    data = cargar_catalogo()
    listas = [{**l, "tipo": "mix"} for l in data.get("listas", [])]
    listas += [{**l, "tipo": "playlist"} for l in data.get("mis_playlists", [])]
    radios = cargar_radios()
    listas += [{**r, "tipo": "radio"} for r in radios.get("emisoras", [])]
    pred = radios.get("predeterminada")
    if pred and radios.get("frases_generales"):
        # "pon la radio" → la emisora predeterminada
        listas.append({"id": "radio", "nombre": "Radio", "tipo": "radio_alias", "apunta_a": pred,
                       "frases": radios["frases_generales"]})
    return listas


def buscar_lista(id_lista: str) -> dict | None:
    return next((l for l in todas_las_listas() if l["id"] == id_lista), None)


def _ids_de_url(url: str) -> tuple[str | None, str | None]:
    q = parse_qs(urlparse(url).query)
    return (q.get("v", [None])[0], q.get("list", [None])[0])


def agregar_playlist(nombre: str, url: str, frases: list[str] | None = None) -> dict:
    _, list_id = _ids_de_url(url)
    if not list_id:
        raise ValueError("La URL no tiene una playlist (falta el parámetro list=).")
    if list_id.startswith("RD"):
        raise ValueError("Eso es un Mix automático de YouTube, no una playlist tuya.")
    data = cargar_catalogo()
    id_lista = re.sub(r"\s+", "_", norm(nombre)) or list_id
    data.setdefault("mis_playlists", [])
    data["mis_playlists"] = [p for p in data["mis_playlists"] if p["id"] != id_lista]
    nueva = {
        "id": id_lista,
        "nombre": nombre.strip(),
        "url": f"https://www.youtube.com/playlist?list={list_id}",
        "frases": sorted({norm(nombre), *[norm(f) for f in (frases or []) if f.strip()]}),
        "mensaje": f"Poniendo tu playlist {nombre.strip()} 🎶",
    }
    data["mis_playlists"].append(nueva)
    guardar_catalogo(data)
    return nueva


def quitar_playlist(id_lista: str) -> bool:
    data = cargar_catalogo()
    antes = len(data.get("mis_playlists", []))
    data["mis_playlists"] = [p for p in data.get("mis_playlists", []) if p["id"] != id_lista]
    guardar_catalogo(data)
    return len(data["mis_playlists"]) < antes


# ── Lectura de playlists con yt-dlp (con caché) ────────────────────────────

def _leer_cache() -> dict:
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _ytdlp_canciones(list_id: str) -> list[dict]:
    import yt_dlp  # pip install yt-dlp
    opts = {"extract_flat": True, "quiet": True, "no_warnings": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/playlist?list={list_id}", download=False)
    canciones = []
    for e in info.get("entries") or []:
        titulo = (e or {}).get("title") or ""
        if e and e.get("id") and titulo not in ("[Private video]", "[Deleted video]"):
            canciones.append({"id": e["id"], "titulo": titulo})
    return canciones


async def canciones_de(lista: dict, refrescar: bool = False) -> list[dict]:
    _, list_id = _ids_de_url(lista["url"])
    if not list_id or lista.get("tipo") == "mix":
        return []
    cache = _leer_cache()
    item = cache.get(list_id)
    if item and not refrescar and time.time() - item["ts"] < CACHE_TTL:
        return item["canciones"]
    try:
        canciones = await asyncio.to_thread(_ytdlp_canciones, list_id)
    except ImportError:
        print("⚠️ Falta yt-dlp: pip install yt-dlp")
        return item["canciones"] if item else []
    except Exception as e:
        print(f"⚠️ No pude leer la playlist {lista['nombre']}: {e}")
        return item["canciones"] if item else []
    cache[list_id] = {"ts": time.time(), "canciones": canciones}
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return canciones


def _mejor_cancion(canciones: list[dict], consulta: str) -> dict | None:
    q = norm(consulta)
    q_tokens = set(q.split())
    mejor, mejor_score = None, 0.0
    for c in canciones:
        t = norm(c["titulo"])
        tokens = set(t.split())
        cobertura = len(q_tokens & tokens) / max(len(q_tokens), 1)
        parecido = difflib.SequenceMatcher(None, q, t).ratio()
        score = max(cobertura, parecido) + (0.3 if q in t else 0)
        if score > mejor_score:
            mejor, mejor_score = c, score
    return mejor if mejor_score >= 0.5 else None


# ── Detección de intención ─────────────────────────────────────────────────

def detectar(texto: str) -> dict | None:
    """Devuelve la intención de música o None si el mensaje no es de música."""
    t = norm(texto)
    t = re.sub(r"^(oye |hey |ok )?jarvis ", "", t).strip()
    if not t:
        return None
    palabras = t.split()
    hay_palabra_musica = bool(set(palabras) & PALABRAS_MUSICA)
    corto = len(palabras) <= 5

    resto = " ".join(p for p in palabras if p not in RELLENO)

    # 1) Controles (pausa, siguiente, anterior)
    for accion, frases in CONTROLES.items():
        for f in frases:
            if " " in f:   # frases de varias palabras: basta con que aparezcan
                ok = _contiene(t, f) and (corto or "musica" in t or "cancion" in t)
            else:          # palabras sueltas ("pausa", "siguiente"): el mensaje debe ser solo eso
                ok = resto == f
            if ok:
                return {"tipo": "control", "accion": accion}

    # 2) ¿Qué lista pidió? (gana la frase más larga; "mi playlist" favorece las tuyas)
    pide_propia = "playlist" in palabras or "mi" in palabras
    lista, frase_usada, mejor = None, "", 0
    for l in todas_las_listas():
        for f in [*l.get("frases", []), norm(l["nombre"])]:
            f = norm(f)
            if not f or not _contiene(t, f):
                continue
            score = len(f) + (10 if pide_propia and l["tipo"] == "playlist" else 0)
            if score > mejor:
                lista, frase_usada, mejor = l, f, score

    aleatorio = bool(set(palabras) & PALABRAS_ALEATORIO)

    if lista:
        # Sin palabra de música solo cuenta si el mensaje ES la frase ("actívame", "salsa")
        if not hay_palabra_musica and resto != frase_usada:
            return None

        if lista["tipo"] == "radio_alias":
            lista = buscar_lista(lista["apunta_a"]) or lista

        # Canción específica dentro de una playlist propia
        cancion = None
        if lista["tipo"] == "playlist":
            quitar = set(frase_usada.split()) | PALABRAS_MUSICA | PALABRAS_ALEATORIO | RELLENO
            sobrante = [p for p in palabras if p not in quitar]
            if len(" ".join(sobrante)) >= 3:
                cancion = " ".join(sobrante)
        return {"tipo": "reproducir", "id": lista["id"], "aleatorio": aleatorio, "cancion": cancion}

    # 3) Pidió música sin decir cuál → menú
    if hay_palabra_musica and ("musica" in palabras or "playlist" in palabras) and corto:
        return {"tipo": "menu"}
    return None


# ── Acciones ───────────────────────────────────────────────────────────────

def _a_youtube_music(url: str) -> str:
    return url.replace("https://www.youtube.com/", "https://music.youtube.com/")


async def construir_reproduccion(lista: dict, aleatorio=False, cancion: str | None = None,
                                 yt_music: bool = False) -> dict:
    """Devuelve {url, nota} para abrir en YouTube (o YouTube Music si YouTube está bloqueado)."""
    if lista["tipo"] == "radio":
        url, nota = await url_radio(lista)
        if _fuera_de_horario(lista):
            nota += f" Ojo: en vivo es entre semana de {lista['horario']}; a esta hora verás lo que esté al aire o lo último."
        return {"url": url, "nota": nota}
    r = await _construir(lista, aleatorio, cancion, yt_music)
    if yt_music:
        r["url"] = _a_youtube_music(r["url"])
    return r


# ── Radio en vivo ──────────────────────────────────────────

def _leer_cache_radios() -> dict:
    try:
        return json.loads(RADIOS_CACHE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _buscar_en_vivo(busqueda: str, canal_contiene: str) -> dict | None:
    """Busca en YouTube la transmisión de la emisora → {video_id?, channel_id}."""
    import yt_dlp
    opts = {"extract_flat": True, "quiet": True, "no_warnings": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch8:{busqueda}", download=False)
    canal_contiene = canal_contiene.lower()
    for e in info.get("entries") or []:
        nombre = (e.get("channel") or e.get("uploader") or "").lower()
        if canal_contiene in nombre and e.get("channel_id"):
            en_vivo = e.get("live_status") == "is_live"
            return {"channel_id": e["channel_id"], "video_id": e["id"] if en_vivo else None}
    return None


async def url_radio(radio: dict) -> tuple[str, str]:
    """→ (url, nota). Usa el canal conocido; si no, lo busca una vez y lo guarda."""
    canal = radio.get("canal_id") or _leer_cache_radios().get(radio["id"])
    if canal:
        return f"https://www.youtube.com/channel/{canal}/live", ""
    try:
        r = await asyncio.wait_for(asyncio.to_thread(_buscar_en_vivo, radio["busqueda"], radio["canal_contiene"]), 15)
    except Exception as e:
        print(f"⚠️ No pude buscar la señal de {radio['nombre']}: {e}")
        r = None
    if r:
        cache = _leer_cache_radios()
        cache[radio["id"]] = r["channel_id"]
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        RADIOS_CACHE.write_text(json.dumps(cache, indent=2), encoding="utf-8")
        if r.get("video_id"):
            return f"https://www.youtube.com/watch?v={r['video_id']}", ""
        return f"https://www.youtube.com/channel/{r['channel_id']}/live", ""
    # Último recurso: búsqueda de YouTube filtrada por "En vivo"
    from urllib.parse import quote_plus
    return (f"https://www.youtube.com/results?search_query={quote_plus(radio['busqueda'])}&sp=EgJAAQ%253D%253D",
            " Te abrí la búsqueda de transmisiones en vivo; toca la primera.")


def _fuera_de_horario(radio: dict) -> bool:
    try:
        ini, fin = [int(x.split(":")[0]) for x in radio.get("horario", "").split(" a ")]
    except Exception:
        return False
    from datetime import datetime
    h = datetime.now().hour
    return not (ini <= h < fin) or datetime.now().weekday() >= 5


async def _construir(lista: dict, aleatorio: bool, cancion: str | None, yt_music: bool) -> dict:
    if lista["tipo"] == "mix":
        nota = " (los Mix de YouTube ya se reproducen como radio)" if (aleatorio or cancion) else ""
        return {"url": lista["url"], "nota": nota}

    _, list_id = _ids_de_url(lista["url"])
    canciones = await canciones_de(lista)

    if cancion:
        encontrada = _mejor_cancion(canciones, cancion) if canciones else None
        if encontrada:
            return {"url": f"https://www.youtube.com/watch?v={encontrada['id']}&list={list_id}",
                    "nota": f" Empezando con «{encontrada['titulo']}»."}
        aviso = (f" No encontré «{cancion}» en la playlist, la pongo desde el inicio."
                 if canciones else " No pude leer las canciones, la pongo desde el inicio.")
        primero = canciones[0]["id"] if canciones else None
        url = (f"https://www.youtube.com/watch?v={primero}&list={list_id}" if primero
               else f"https://www.youtube.com/watch?list={list_id}&index=1")
        return {"url": url, "nota": aviso}

    if aleatorio and canciones and yt_music:
        # YouTube Music no acepta colas armadas: empieza en una canción al azar de la playlist
        c = random.choice(canciones)
        return {"url": f"https://www.youtube.com/watch?v={c['id']}&list={list_id}",
                "nota": f" Empezando al azar con «{c['titulo']}» (activa 🔀 en YouTube Music para mezclar el resto)."}

    if aleatorio and canciones:
        mezcla = random.sample(canciones, k=min(len(canciones), MAX_COLA))
        ids = ",".join(c["id"] for c in mezcla)
        return {"url": f"https://www.youtube.com/watch_videos?video_ids={ids}",
                "nota": f" En aleatorio ({len(mezcla)} canciones)."}

    if aleatorio:
        return {"url": f"https://www.youtube.com/watch?list={list_id}&index=1",
                "nota": " No pude leer las canciones para mezclarlas; actívale el aleatorio en YouTube 🔀."}

    primero = canciones[0]["id"] if canciones else None
    url = (f"https://www.youtube.com/watch?v={primero}&list={list_id}" if primero
           else f"https://www.youtube.com/watch?list={list_id}&index=1")
    return {"url": url, "nota": ""}


def es_url_youtube(url: str) -> bool:
    host = urlparse(url).hostname or ""
    return host in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}


def _prueba() -> bool:
    try:
        from .metricas import es_prueba
        return es_prueba()
    except Exception:
        return False


def abrir_en_pc(url: str) -> bool:
    """Abre la URL en el navegador por defecto del PC donde corre el backend."""
    if not es_url_youtube(url):
        return False
    if _prueba():
        return True
    try:
        return webbrowser.open(url, new=2)
    except Exception as e:
        print(f"⚠️ No pude abrir el navegador: {e}")
        return False


_TECLAS = {"pausa": 0xB3, "siguiente": 0xB0, "anterior": 0xB1}


def tecla_multimedia(accion: str) -> bool:
    """Simula las teclas multimedia de Windows (YouTube en Chrome/Edge las obedece)."""
    if _prueba():
        return True
    if sys.platform != "win32" or accion not in _TECLAS:
        return False
    import ctypes
    vk = _TECLAS[accion]
    ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
    ctypes.windll.user32.keybd_event(vk, 0, 2, 0)   # KEYEVENTF_KEYUP
    return True


async def reproducir(id_lista: str, origen: str = "pc", aleatorio=False, cancion: str | None = None) -> dict:
    lista = buscar_lista(id_lista)
    if not lista:
        return {"respuesta": "No encontré esa lista de música.", "accion": None}
    try:
        from . import blocker
        yt_music = blocker.youtube_bloqueado()
    except Exception:
        yt_music = False
    if lista["tipo"] == "radio" and yt_music:
        return {"respuesta": "📻 La radio va por YouTube, que está bloqueado durante tu modo de enfoque. "
                             "Cuando termines te la pongo 💪", "accion": None}
    r = await construir_reproduccion(lista, aleatorio, cancion, yt_music)
    if yt_music:
        r["nota"] += " 🎧 Va por YouTube Music porque YouTube está bloqueado ahora."
    abierto = abrir_en_pc(r["url"]) if origen == "pc" else False
    mensaje = lista.get("mensaje") or f"Poniendo {lista['nombre']} 🎶"
    return {
        "respuesta": mensaje + r["nota"],
        "accion": {
            "tipo": "musica",
            "id": lista["id"],
            "nombre": lista["nombre"],
            "url": r["url"],
            "abierto_en_pc": abierto,
        },
    }


def menu() -> dict:
    listas = [l for l in todas_las_listas() if l["tipo"] != "radio_alias"]
    nombres = ", ".join(l["nombre"] for l in listas)
    return {
        "respuesta": f"¿Qué te pongo? Tengo: {nombres}.",
        "accion": {"tipo": "menu_musica",
                   "opciones": [{"id": l["id"], "nombre": l["nombre"]} for l in listas]},
    }


async def manejar(texto: str, origen: str = "pc") -> dict | None:
    """Punto de entrada desde el chat. None = no es un pedido de música."""
    intento = detectar(texto)
    if not intento:
        return None
    if intento["tipo"] == "menu":
        return menu()
    if intento["tipo"] == "control":
        ok = tecla_multimedia(intento["accion"])
        textos = {"pausa": "⏯️ Listo.", "siguiente": "⏭️ Siguiente canción.", "anterior": "⏮️ Canción anterior."}
        return {"respuesta": textos[intento["accion"]] if ok else
                "Solo puedo controlar la música en el PC con Windows.", "accion": None}
    return await reproducir(intento["id"], origen, intento["aleatorio"], intento["cancion"])