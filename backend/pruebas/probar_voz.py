"""
backend/pruebas/probar_voz.py — Prueba la voz de Jarvis sin abrir la app

Uso (desde la raíz del proyecto, con el venv activo):
    python backend/pruebas/probar_voz.py
    python backend/pruebas/probar_voz.py "[tono sereno] Buenos días, señor. [pausa breve] Todo está listo."

    # Misma frase con los 3 modos de latencia de Fish (mide cuánto tarda cada uno):
    python backend/pruebas/probar_voz.py --latencias "Señor, va atrasado con DataCamp. Le propongo empezar ya."

    # Misma frase CON y SIN etiquetas, para comparar:
    python backend/pruebas/probar_voz.py --comparar "[tono preocupado y profesional] Señor, va atrasado. [pausa breve] Le propongo empezar ya."

Guarda los audios en backend/data/ y los abre.
"""
import asyncio
import os
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(RAIZ / ".env")

from backend.services import metricas, voz_service as voz  # noqa: E402

metricas.init()       # para que la prueba también quede en /metricas
DATOS = RAIZ / "backend" / "data"


async def generar(texto: str, archivo: str) -> bool:
    print(f"🎙️ «{texto}»")
    audio = await voz.sintetizar(texto)
    if not audio:
        print(f"   ❌ No se generó: {voz.estado()['ultimo_error']}")
        return False
    salida = DATOS / archivo
    salida.write_bytes(audio)
    print(f"   ✅ {salida.name} ({len(audio) // 1024} KB)")
    if sys.platform == "win32":
        os.startfile(salida)
    return True


async def main():
    args = sys.argv[1:]
    comparar = "--comparar" in args
    latencias = "--latencias" in args
    args = [a for a in args if a not in ("--comparar", "--latencias")]
    texto = " ".join(args) or "[tono sereno y servicial] Sí, señor. [pausa breve] Todos los sistemas están en línea."

    if not os.getenv("FISH_API_KEY"):
        print("❌ No encontré FISH_API_KEY en el archivo .env de la raíz del proyecto.")
        return
    print(f"Modelo: {os.getenv('FISH_MODEL', 's2.1-pro-free')}\n")

    if latencias:
        for modo in ("low", "balanced", "normal"):
            os.environ["FISH_LATENCIA"] = modo
            guardado = voz._archivo(voz.limpiar_para_voz(texto))
            guardado.unlink(missing_ok=True)          # que mida a Fish de verdad, no al disco
            t0 = time.perf_counter()
            ok = await generar(texto, f"prueba_voz_{modo}.mp3")
            print(f"   ⏱️ {modo}: {(time.perf_counter() - t0) * 1000:.0f} ms\n")
            if ok and sys.platform == "win32":
                await asyncio.sleep(6)                # que no suenen encima
        print("Elige el más rápido que suene bien y ponlo en el .env, p. ej.: FISH_LATENCIA=low")
    elif comparar:
        if not voz.tiene_etiquetas(texto):
            print("⚠️ La frase no tiene [etiquetas]; las dos versiones saldrán iguales.")
        if await generar(texto, "prueba_voz_CON_etiquetas.mp3"):
            await asyncio.sleep(6 if sys.platform == "win32" else 0)   # que no suenen encima
            await generar(voz.quitar_etiquetas(texto), "prueba_voz_SIN_etiquetas.mp3")
        print("\nSi en la versión CON escuchas palabras como «tono» o «pausa», la API no entiende las "
              "etiquetas: pon FISH_ETIQUETAS=0 en el .env.")
    else:
        await generar(texto, "prueba_voz.mp3")


asyncio.run(main())