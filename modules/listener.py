"""
listener.py — Detección de aplausos por RMS (compatible con Windows)
"""

import time
import threading
import numpy as np
import sounddevice as sd


class ClapListener:
    def __init__(self, config: dict, on_double_clap, on_clap=None):
        """
        config:
            'threshold'     → RMS mínimo para contar aplauso
            'cooldown'      → pausa mínima entre aplausos (segundos)
            'double_window' → ventana de tiempo para el segundo aplauso
        on_double_clap: callback cuando se detectan 2 aplausos
        on_clap:        callback opcional(count) para cada aplauso individual
        """
        self.threshold      = config.get("threshold",    0.15)
        self.cooldown       = config.get("cooldown",     0.10)
        self.double_window  = config.get("double_window", 2.0)
        self.on_double_clap = on_double_clap
        self.on_clap        = on_clap

        self.sample_rate = 44100
        self.block_size  = int(self.sample_rate * 0.05)  

        self._clap_times: list[float] = []
        self._triggered = False
        self._lock      = threading.Lock()
        self._stream    = None

    #  Callback de audio 

    def _audio_callback(self, indata, frames, time_info, status):
        if self._triggered:
            return

        rms = float(np.sqrt(np.mean(indata ** 2)))
        now = time.time()

        if rms >= self.threshold:
            with self._lock:
                if self._clap_times and (now - self._clap_times[-1]) < self.cooldown:
                    return

                self._clap_times.append(now)
                self._clap_times = [
                    t for t in self._clap_times if now - t <= self.double_window
                ]

                count = len(self._clap_times)
                print(f"  [mic] Aplauso {count}/2  (RMS={rms:.3f})")

                # Notifica cada aplauso individual a la esfera
                if self.on_clap:
                    threading.Thread(
                        target=self.on_clap, args=(count,), daemon=True
                    ).start()

                if count >= 2:
                    self._triggered = True
                    self._clap_times = []
                    threading.Thread(
                        target=self._fire_callback, daemon=True
                    ).start()

    def _fire_callback(self):
        try:
            self.on_double_clap()
        finally:
            self._triggered = False

    #  Control del stream

    def start(self):
        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            blocksize=self.block_size,
            channels=1,
            dtype="float32",
            callback=self._audio_callback,
        )
        self._stream.start()
        print(f"  [listener] Escuchando aplausos "
              f"(umbral={self.threshold}, ventana={self.double_window}s)…")

    def stop(self):
        if self._stream:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        print("  [listener] Stream de audio cerrado.")

    def reset(self):
        with self._lock:
            self._clap_times = []
            self._triggered  = False