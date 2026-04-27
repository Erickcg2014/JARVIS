"""
jarvis.py — Punto de entrada principal  (Fase 1 + esfera + voz activa)
"""

import json
import os
import sys
import time
import webbrowser
import subprocess

from modules.config import cfg, nombre_completo, tratamiento, nombre
from modules.listener import ClapListener
from modules.voice import VoiceEngine
from modules.speech_listener import SpeechListener
from ui.ws_server import JarvisWSServer

BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
CONFIG_DIR = os.path.join(BASE_DIR, "config")
UI_DIR     = os.path.join(BASE_DIR, "ui")


def cargar_json(ruta, defecto):
    if os.path.exists(ruta):
        with open(ruta, "r", encoding="utf-8") as f:
            return json.load(f)
    return defecto


settings = cfg  

voz_cfg = cargar_json(os.path.join(CONFIG_DIR, "voz.json"), {
    "voice":  "es-ES-AlvaroNeural",
    "rate":   "+0%",
    "volume": "+0%",
})

ws  = JarvisWSServer(port=8765)
voz = VoiceEngine(voz_cfg, ws_server=ws)


def on_command(comando):
    print(f"  [jarvis] Comando externo: {comando}")
    if any(w in comando for w in ["agenda", "calendario", "reunion", "recordatorio"]):
        voz.speak(f"La integración con el calendario estará lista pronto, {nombre_completo}.")
    elif any(w in comando for w in ["proyecto", "codigo", "programar", "visual"]):
        voz.speak("Abriendo el entorno de desarrollo, senor.")
        abrir_vscode()
    elif any(w in comando for w in ["musica", "youtube", "cancion"]):
        voz.speak("Abriendo YouTube, senor.")
        abrir_youtube()
    else:
        voz.speak(f"Entendido, {nombre_completo}. Esa función estará disponible muy pronto.")


def secuencia_bienvenida():
    print("\n  [jarvis] Iniciando secuencia de bienvenida...\n")
    mensaje = f"Bienvenido a casa, {nombre}. Preparando todo para su disposicion."
    ws.emit("status", text=mensaje)
    voz.speak(mensaje)
    abrir_youtube()
    abrir_vscode()
    abrir_terminales()
    print("\n  [jarvis] Listo. Escuchando de nuevo en 8 s...\n")
    time.sleep(8)


def abrir_terminales():
    """
    Ejecuta terminales.bat y posiciona las 3 ventanas CMD:
      - Izquierda : mitad izquierda completa
      - Derecha 1 : cuarto superior derecho
      - Derecha 2 : cuarto inferior derecho
    Mueve terminales.bat a la raiz de jarvis-windows/
    """
    bat_path = os.path.join(BASE_DIR, "terminales.bat")
    if not os.path.isfile(bat_path):
        print(f"  [jarvis] terminales.bat no encontrado en: {bat_path}")
        return

    print("  [jarvis] Ejecutando terminales.bat...")
    subprocess.Popen(bat_path, shell=True)
    time.sleep(2.5)

    ps = (
        'Add-Type @"\n'
        'using System;\n'
        'using System.Runtime.InteropServices;\n'
        'public class Win32 {\n'
        '    [DllImport("user32.dll")] public static extern bool MoveWindow(IntPtr h,int x,int y,int w,int h2,bool r);\n'
        '    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h,int n);\n'
        '}\n'
        '"@\n'
        'Add-Type -AssemblyName System.Windows.Forms\n'
        '$sw=$([System.Windows.Forms.Screen]::PrimaryScreen.Bounds.Width)\n'
        '$sh=$([System.Windows.Forms.Screen]::PrimaryScreen.Bounds.Height)\n'
        '$mid=[int]($sw/2); $hh=[int]($sh/2)\n'
        '$c=Get-Process -Name "cmd" -EA SilentlyContinue | Where-Object {$_.MainWindowHandle -ne 0} | Sort StartTime -Desc | Select -First 3\n'
        'if($c.Count -ge 1){[Win32]::ShowWindow($c[0].MainWindowHandle,9);[Win32]::MoveWindow($c[0].MainWindowHandle,0,0,$mid,$sh,$true)}\n'
        'if($c.Count -ge 2){[Win32]::ShowWindow($c[1].MainWindowHandle,9);[Win32]::MoveWindow($c[1].MainWindowHandle,$mid,0,$mid,$hh,$true)}\n'
        'if($c.Count -ge 3){[Win32]::ShowWindow($c[2].MainWindowHandle,9);[Win32]::MoveWindow($c[2].MainWindowHandle,$mid,$hh,$mid,$hh,$true)}\n'
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
        capture_output=True,
    )
    print("  [jarvis] Terminales posicionadas.")


def abrir_youtube():
    url = settings.get("youtube_url", "https://www.youtube.com")
    print("  [jarvis] Abriendo YouTube...")
    webbrowser.open(url)
    time.sleep(1.5)


def abrir_vscode():
    proyecto = settings.get(
        "nuevo_proyecto",
        os.path.join(os.path.expanduser("~"), "Desktop", "nuevo_proyecto"),
    )
    os.makedirs(proyecto, exist_ok=True)
    print(f"  [jarvis] Abriendo VS Code en: {proyecto}")
    try:
        subprocess.Popen(["code", proyecto])
        return
    except FileNotFoundError:
        pass
    candidatos = [
        os.path.join(os.environ.get("LOCALAPPDATA",""), "Programs","Microsoft VS Code","Code.exe"),
        r"C:\Program Files\Microsoft VS Code\Code.exe",
        r"C:\Program Files (x86)\Microsoft VS Code\Code.exe",
    ]
    for ruta in candidatos:
        if os.path.isfile(ruta):
            subprocess.Popen([ruta, proyecto])
            return
    print("  [jarvis] VS Code no encontrado.")


def on_clap(count):
    ws.emit("clap", count=count)


def main():
    print("=" * 55)
    print("  Jarvis  (aplausos + voz activa + esfera + terminales)")
    print(f"  Umbral: {settings['threshold']}  |  Ventana: {settings['double_window']} s")
    print("=" * 55)

    ws.start()

    sphere_path = os.path.join(UI_DIR, "sphere.html")
    sphere_url  = "file:///" + sphere_path.replace("\\", "/")
    webbrowser.open(sphere_url)
    time.sleep(1.5)

    clap_listener = ClapListener(
        config={
            "threshold":     settings["threshold"],
            "cooldown":      settings["cooldown"],
            "double_window": settings["double_window"],
        },
        on_double_clap=secuencia_bienvenida,
        on_clap=on_clap,
    )
    clap_listener.start()

    speech = SpeechListener(voz=voz, ws_server=ws, on_command=on_command)
    voz.on_speaking = speech.mute
    voz.on_done     = speech.unmute
    speech.start()

    print("  [jarvis] Todo activo. Di 'Jarvis' para empezar.\n")
    ws.emit("status", text="En espera...")

    try:
        while True:
            time.sleep(0.2)
    except KeyboardInterrupt:
        print(f"\n\n  Hasta luego, {nombre_completo}.")
        clap_listener.stop()
        speech.stop()
        ws.stop()
        sys.exit(0)


if __name__ == "__main__":
    main()