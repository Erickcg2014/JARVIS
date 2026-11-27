"""
backend/services/grabador_reunion.py — Graba las pistas de una reunión en un PROCESO APARTE.

¿Por qué aparte? La librería de audio (soundcard) ocupa casi todo el tiempo de Python mientras
graba. Dentro del agente eso congelaba su conexión con el servidor: a los ~40 s el servidor lo
daba por desconectado y «terminó la reunión» llegaba con el PC «apagado». En su propio proceso,
la grabación no toca al agente.

Uso (lo lanza reunion_service.iniciar):  python grabador_reunion.py <config.json>
config.json = {"pistas": {"sistema": ruta, "micro": ruta}, "parar": ruta_archivo_señal,
               "errores": ruta_json, "max_segundos": 14400}
Se detiene cuando aparece el archivo «parar» (o al llegar al máximo) y deja los errores en «errores».
"""
import json
import sys
import threading
import time
from pathlib import Path

FS_CAPTURA = 48000
FS_SALIDA = 16000
BLOQUE = FS_CAPTURA // 2               # medio segundo


def _a_16k(x):
    import numpy as np
    if x.ndim > 1:
        x = x.mean(axis=1)
    n = len(x) - len(x) % 3
    return x[:n].reshape(-1, 3).mean(axis=1).astype(np.float32) if n else np.zeros(0, np.float32)


def _grabar(nombre: str, ruta: Path, parar: threading.Event, errores: list):
    try:
        import soundcard as sc
        import soundfile as sf
        try:
            import pythoncom                                   # Windows: COM por hilo
            pythoncom.CoInitialize()
        except Exception:
            pass
        if nombre == "sistema":
            micro = sc.get_microphone(id=str(sc.default_speaker().name), include_loopback=True)
        else:
            micro = sc.default_microphone()
        with sf.SoundFile(str(ruta), "w", samplerate=FS_SALIDA, channels=1, format="FLAC") as archivo, \
                micro.recorder(samplerate=FS_CAPTURA, blocksize=1024) as rec:
            while not parar.is_set():
                archivo.write(_a_16k(rec.record(numframes=BLOQUE)))
    except Exception as e:
        errores.append(f"{nombre}: {e}")


def main(ruta_cfg: str):
    cfg = json.loads(Path(ruta_cfg).read_text(encoding="utf-8"))
    senal = Path(cfg["parar"])
    salida_err = Path(cfg["errores"])
    parar = threading.Event()
    errores: list = []
    hilos = [threading.Thread(target=_grabar, args=(n, Path(r), parar, errores), daemon=True)
             for n, r in cfg["pistas"].items()]
    for h in hilos:
        h.start()
    inicio = time.time()
    avisado = False
    while not senal.exists() and time.time() - inicio < cfg.get("max_segundos", 4 * 3600):
        time.sleep(0.5)
        if errores and not avisado:                      # el agente lo revisa a los 5 s
            salida_err.write_text(json.dumps(errores, ensure_ascii=False), encoding="utf-8")
            avisado = True
        if not any(h.is_alive() for h in hilos):         # todas las pistas fallaron
            break
    parar.set()
    for h in hilos:
        h.join(10)
    salida_err.write_text(json.dumps(errores, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1])
