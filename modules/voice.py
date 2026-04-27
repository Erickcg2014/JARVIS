"""
voice.py — TTS con edge-tts + pygame (sin reproductor externo)
Reproduce el audio directamente y notifica a la esfera via WebSocket.

Requiere: pip install edge-tts pygame
"""

import asyncio
import os
import tempfile
import threading


class VoiceEngine:
    def __init__(self, config: dict, ws_server=None, on_speaking=None, on_done=None):
        """
        config:
            'voice'   → ej: 'es-ES-AlvaroNeural'
            'rate'    → ej: '+0%', '+5%'
            'volume'  → ej: '+0%'
        ws_server:   instancia de JarvisWSServer (opcional)
        on_speaking: callback() llamado justo antes de reproducir
        on_done:     callback() llamado justo después de terminar
        """
        self.voice       = config.get("voice",  "es-ES-AlvaroNeural")
        self.rate        = config.get("rate",   "+0%")
        self.volume      = config.get("volume", "+0%")
        self.ws          = ws_server
        self.on_speaking = on_speaking
        self.on_done     = on_done
        self._lock       = threading.Lock()
        self._pygame_ok  = False
        self._init_pygame()

    #  Uso de pygame 
    def _init_pygame(self):
        try:
            import pygame
            pygame.mixer.pre_init(frequency=22050, size=-16, channels=1, buffer=512)
            pygame.mixer.init()
            self._pygame_ok = True
        except Exception as e:
            print(f"  [voz] pygame no disponible: {e}")
            print("        Instala con: pip install pygame")

    #  API pública 

    def speak(self, texto: str):
        """Sintetiza y reproduce. Bloquea hasta terminar."""
        print(f"  [voz] {texto}")
        with self._lock:
            if self.on_speaking:
                self.on_speaking()
            self._emit("speaking_start")
            try:
                asyncio.run(self._speak_async(texto))
            except RuntimeError:
                loop = asyncio.new_event_loop()
                t = threading.Thread(
                    target=lambda: loop.run_until_complete(
                        self._speak_async(texto)
                    ),
                    daemon=True,
                )
                t.start()
                t.join()
            finally:
                self._emit("speaking_end")
                self._emit("listening")
                import time as _t; _t.sleep(1.4)
                if self.on_done:
                    self.on_done()

    def speak_async(self, texto: str):
        """Reproduce en hilo separado (no bloquea)."""
        threading.Thread(target=self.speak, args=(texto,), daemon=True).start()

    #  Reproducción 

    async def _speak_async(self, texto: str):
        try:
            import edge_tts
        except ImportError:
            print("  [voz] edge-tts no instalado → pip install edge-tts")
            self._fallback_speak(texto)
            return

        tmp = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False)
        tmp_path = tmp.name
        tmp.close()

        try:
            communicate = edge_tts.Communicate(
                texto,
                voice=self.voice,
                rate=self.rate,
                volume=self.volume,
            )
            await communicate.save(tmp_path)
            self._play(tmp_path)
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    def _play(self, path: str):
        """Reproduce el .mp3 con pygame — sin abrir ninguna app externa."""
        if not self._pygame_ok:
            self._fallback_speak_from_file(path)
            return

        import pygame
        import time

        try:
            pygame.mixer.music.load(path)
            pygame.mixer.music.play()

            while pygame.mixer.music.get_busy():
                time.sleep(0.05)
        except Exception as e:
            print(f"  [voz] Error al reproducir con pygame: {e}")
            self._fallback_speak_from_file(path)

    #  Fallbacks
    def _fallback_speak(self, texto: str):
        try:
            import pyttsx3
            engine = pyttsx3.init()
            voces = engine.getProperty("voices")
            esp = [v for v in voces
                   if "es" in v.id.lower() or "spanish" in v.name.lower()]
            if esp:
                engine.setProperty("voice", esp[0].id)
            engine.setProperty("rate", 148)
            engine.say(texto)
            engine.runAndWait()
        except Exception as e:
            print(f"  [voz] pyttsx3 también falló: {e}")

    def _fallback_speak_from_file(self, path: str):
        import sys, subprocess
        if sys.platform == "win32":
            os.startfile(path)
            import time; time.sleep(3)
        else:
            subprocess.run(["ffplay", "-nodisp", "-autoexit", path],
                           capture_output=True)

    #  WebSocket helpers 
    
    def _emit(self, event: str, **kwargs):
        if self.ws:
            self.ws.emit(event, **kwargs)