"""
backend/externos/transcribir_uno.py — Puente entre Jarvis y tu proyecto Transcripciones

Lo ejecuta Jarvis con el python del venv de Transcripciones:
    <Transcripciones>/venv/Scripts/python.exe transcribir_uno.py <carpeta Transcripciones> <audio>

Usa las funciones de main_faster.py (sin modificarlo) para transcribir UN audio, con la misma
configuración (large-v3, GPU con respaldo a CPU). Deja .txt, .srt y _minutos.txt en salida/.
"""
import os
import sys
from pathlib import Path

carpeta, audio = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(carpeta))
os.chdir(carpeta)

import main_faster as m  # noqa: E402  (agrega las DLL de NVIDIA al importarse)

m.SALIDA_DIR.mkdir(parents=True, exist_ok=True)
print(f"Audio: {audio}", flush=True)

dispositivo = "cuda"
try:
    modelo = m.load_model(dispositivo)
except Exception as e:
    print(f"[AVISO] GPU no disponible ({e}). Uso CPU.", flush=True)
    dispositivo = "cpu"
    modelo = m.load_model(dispositivo)

try:
    m.transcribe_audio(modelo, audio)
except Exception as e:
    if dispositivo != "cuda":
        raise
    print(f"[AVISO] Falló la GPU ({e}). Reintento con CPU.", flush=True)
    m.transcribe_audio(m.load_model("cpu"), audio)

print(f"LISTO {m.SALIDA_DIR / (audio.stem + '_minutos.txt')}", flush=True)