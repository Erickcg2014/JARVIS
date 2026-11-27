"""
backend/services/reunion_service.py — «Jarvis, reunión»: grabar reuniones sin eco y hacer el acta

Graba DOS pistas a la vez, cada una en su archivo:
  • Sistema (loopback de los parlantes/audífonos): lo que dicen los demás en la llamada.
  • Micrófono: su voz.
Al terminar las mezcla en un solo audio (16 kHz, FLAC, ideal para Whisper), lo deja en
Transcripciones/audios y arranca el agente de actas.

¿Por qué no hay eco? Grabar la pantalla con micrófono mezcla en vivo la salida de la llamada con
el micrófono. Aquí cada fuente va por separado y se mezcla después, con el micrófono un poco más
bajo. Con AUDÍFONOS el resultado es limpio. Con parlantes, el micrófono también capta la llamada: se
nota un leve eco, aunque la transcripción sale bien igual.

Mientras graba, Jarvis no habla por los parlantes (los avisos se van solo a Telegram), para que su
voz no quede en la grabación.

Requiere (venv de Jarvis):  pip install soundcard soundfile numpy
"""
import asyncio
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import metricas

FS_CAPTURA = 48000
FS_SALIDA = 16000                      # Whisper trabaja a 16 kHz
BLOQUE = FS_CAPTURA // 2               # medio segundo
MAX_HORAS = 4
GANANCIA_MIC = 0.85

_estado: dict = {}
_notify = None


def set_notify(fn):
    global _notify
    _notify = fn


async def _avisar(mensaje: str):
    if _notify:
        await _notify({"tipo": "privado", "mensaje": mensaje, "botones": []})


def grabando() -> bool:
    return bool(_estado.get("activa"))


def _a_16k(x):
    """48 kHz → 16 kHz: promedio de cada 3 muestras (filtro paso bajo sencillo) y mono."""
    import numpy as np
    if x.ndim > 1:
        x = x.mean(axis=1)
    n = len(x) - len(x) % 3
    return x[:n].reshape(-1, 3).mean(axis=1).astype(np.float32) if n else np.zeros(0, np.float32)


def _mezclar(pistas: list[Path], destino: Path, ganancias: list[float]):
    """Mezcla por bloques (bajo consumo de memoria) y normaliza al final si hace falta."""
    import numpy as np
    import soundfile as sf
    lectores = [sf.SoundFile(str(p)) for p in pistas if p.exists() and p.stat().st_size > 0]
    if not lectores:
        raise RuntimeError("No se grabó audio.")
    pico = 0.0
    tmp = destino.with_suffix(".tmp.flac")
    with sf.SoundFile(str(tmp), "w", samplerate=FS_SALIDA, channels=1, format="FLAC", subtype="PCM_24") as out:
        while True:
            bloques = [l.read(FS_SALIDA * 10, dtype="float32") for l in lectores]
            largo = max(len(b) for b in bloques)
            if largo == 0:
                break
            mezcla = np.zeros(largo, np.float32)
            for b, g in zip(bloques, ganancias):
                mezcla[:len(b)] += b * g
            pico = max(pico, float(np.abs(mezcla).max()))
            out.write(mezcla)
    for l in lectores:
        l.close()
    factor = 0.95 / pico if pico > 0.95 else (min(4.0, 0.7 / pico) if 0 < pico < 0.2 else 1.0)
    with sf.SoundFile(str(tmp)) as ent, sf.SoundFile(str(destino), "w", samplerate=FS_SALIDA, channels=1,
                                                      format="FLAC") as sal:
        while True:
            b = ent.read(FS_SALIDA * 10, dtype="float32")
            if not len(b):
                break
            sal.write(np.clip(b * factor, -1, 1))
    tmp.unlink(missing_ok=True)


def iniciar(titulo: str | None = None, solo_sistema: bool = False) -> str:
    if grabando():
        return f"🔴 Ya estoy grabando «{_estado['titulo']}» desde las {_estado['inicio']:%H:%M}."
    try:
        import soundcard as sc
        import soundfile  # noqa: F401
    except ImportError:
        return "⚠️ Faltan librerías para grabar: pip install soundcard soundfile numpy"
    from . import actas_service
    carpeta = Path(actas_service.config()["transcripciones"]) / "audios"
    carpeta.mkdir(parents=True, exist_ok=True)
    ahora = datetime.now()
    titulo = (titulo or "Reunión").strip()
    base = f"{ahora:%Y-%m-%d_%H%M}_{re.sub(r'[^A-Za-z0-9áéíóúñÁÉÍÓÚÑ_-]+', '_', titulo)[:40]}"
    tmpdir = carpeta / ".grabando"
    tmpdir.mkdir(exist_ok=True)
    pistas = {"sistema": tmpdir / f"{base}_sistema.flac"}
    if not solo_sistema:
        pistas["micro"] = tmpdir / f"{base}_micro.flac"
    senal = tmpdir / f"{base}.parar"
    errores = tmpdir / f"{base}_errores.json"
    cfg = tmpdir / f"{base}.json"
    for f in (senal, errores):
        f.unlink(missing_ok=True)
    cfg.write_text(json.dumps({"pistas": {n: str(r) for n, r in pistas.items()}, "parar": str(senal),
                               "errores": str(errores), "max_segundos": MAX_HORAS * 3600 + 120},
                              ensure_ascii=False), encoding="utf-8")
    # Proceso aparte: la captura de audio no congela al agente (ni su conexión con el servidor)
    with open(tmpdir / f"{base}.log", "wb") as log:
        proc = subprocess.Popen([sys.executable, str(Path(__file__).with_name("grabador_reunion.py")), str(cfg)],
                                cwd=str(tmpdir), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _estado.clear()
    _estado.update(activa=True, titulo=titulo, inicio=ahora, base=base, carpeta=carpeta, pistas=pistas,
                   proc=proc, senal=senal, errores_json=errores, cfg=cfg)
    asyncio.get_running_loop().create_task(_vigilar())
    microfono = "" if solo_sistema else f" y su micrófono ({sc.default_microphone().name})"
    return (f"🔴 Grabando «{titulo}»: audio de la llamada{microfono}. Mientras grabo no hablo por los "
            "parlantes. Cuando termine diga «Jarvis, terminó la reunión».")


async def _vigilar():
    """Corta a las 4 h y avisa si una pista falla al arrancar."""
    await asyncio.sleep(5)
    err = _leer_errores()
    if err:
        await _avisar("⚠️ Problema al grabar: " + "; ".join(err))
    elif grabando() and _estado["proc"].poll() is not None:
        await _avisar("⚠️ La grabación se cerró sola al arrancar. Revise el micrófono / los parlantes.")
    while grabando():
        if (datetime.now() - _estado["inicio"]).total_seconds() > MAX_HORAS * 3600:
            await _avisar(f"⏹️ La grabación llegó a {MAX_HORAS} h y la detuve.")
            await detener()
            return
        await asyncio.sleep(30)


def _leer_errores() -> list:
    ruta = _estado.get("errores_json")
    try:
        return json.loads(ruta.read_text(encoding="utf-8")) if ruta and ruta.exists() else []
    except Exception:
        return []


async def detener(hacer_acta: bool = True) -> str:
    if not grabando():
        return "No estoy grabando ninguna reunión."
    e = dict(_estado)
    e["senal"].write_text("parar", encoding="utf-8")
    try:
        await asyncio.to_thread(e["proc"].wait, 20)
    except subprocess.TimeoutExpired:
        e["proc"].kill()
    e["errores"] = _leer_errores()
    _estado.clear()
    for f in (e["senal"], e["cfg"], e["errores_json"]):
        f.unlink(missing_ok=True)
    minutos = int((datetime.now() - e["inicio"]).total_seconds() / 60)
    destino = e["carpeta"] / f"{e['base']}.flac"
    orden = ["sistema", "micro"]
    try:
        await asyncio.to_thread(_mezclar, [e["pistas"][n] for n in orden if n in e["pistas"]], destino,
                                [1.0, GANANCIA_MIC][:len(e["pistas"])])
    except Exception as err:
        return f"⚠️ No pude guardar la grabación: {err}. Las pistas quedaron en {e['carpeta'] / '.grabando'}."
    for p in e["pistas"].values():
        p.unlink(missing_ok=True)
    texto = f"⏹️ Reunión «{e['titulo']}» guardada ({minutos} min): {destino.name}."
    if e.get("errores"):
        texto += " ⚠️ " + "; ".join(e["errores"])
    if hacer_acta and minutos >= 1:
        from . import actas_service
        texto += "\n" + actas_service.iniciar(destino, e["titulo"] if e["titulo"] != "Reunión" else None)
    return texto


def estado() -> str:
    if not grabando():
        return "No estoy grabando."
    minutos = int((datetime.now() - _estado["inicio"]).total_seconds() / 60)
    return f"🔴 Grabando «{_estado['titulo']}» hace {minutos} min."


# ════════════════════════════════════════════════════════════
#  Atajos
# ════════════════════════════════════════════════════════════

async def manejar(texto: str, origen: str = "pc") -> dict | None:
    from .music_service import norm
    t = re.sub(r"[¿?¡!.,;]+", " ", norm(texto)).strip()
    t = re.sub(r"^(?:oye |hey )?jarvis\s+", "", t)
    t = re.sub(r"\s+", " ", t)
    if re.fullmatch(r"(?:estoy grabando|estas grabando|sigues grabando|estado de la grabacion)", t):
        return {"respuesta": estado(), "accion": None}
    if re.fullmatch(r"(?:ya\s+)?(?:termino|termine|terminamos|termina|terminar|se acabo|acabo|acabamos|finaliza|"
                    r"finalizo|finalizar|deten|detente|para|parar|detener|corta|fin de)\s+"
                    r"(?:con\s+|de\s+)?(?:la\s+|el\s+)?(?:reunion|grabacion|grabar)(?:\s+sin\s+acta)?"
                    r"(?:\s+(?:gracias|por favor|jarvis))*", t):
        if not grabando():
            return None              # no hay grabación: «terminé la reunión» lo atiende el horario
        if metricas.es_prueba():
            return {"respuesta": "🧪 Detendría la grabación.", "accion": None}
        return {"respuesta": await detener(hacer_acta="sin acta" not in t), "accion": None}
    m = re.fullmatch(r"(?:reunion|graba(?:r)?(?:\s+la)?\s+reunion|empieza(?:\s+a\s+grabar)?(?:\s+la)?\s+reunion|"
                     r"inicia(?:\s+la)?\s+(?:grabacion|reunion)|vamos a (?:entrar a|empezar) (?:la |una )?reunion|"
                     r"modo reunion)(?:\s+(?:de|del|sobre|con)\s+(?P<t>.+))?(?P<solo>\s+sin\s+microfono)?", t)
    if m:
        if metricas.es_prueba():
            return {"respuesta": "🧪 Empezaría a grabar la reunión.", "accion": None}
        titulo = m.group("t")
        if titulo:
            orig = re.search(r"(?:de|del|sobre|con)\s+(.+?)(?:\s+sin\s+micr[oó]fono)?[.!?]*$", texto, re.I)
            titulo = orig.group(1) if orig else titulo
        return {"respuesta": iniciar(titulo, solo_sistema=bool(m.group("solo"))), "accion": None}
    return None
