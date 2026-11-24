import { Injectable, signal, NgZone } from '@angular/core';

@Injectable({ providedIn: 'root' })
export class WakeWordService {
  /** El usuario activó el wake word (aunque esté en pausa momentánea) */
  isActive = signal(false);
  /** Se pone en true ~2 s cada vez que se escucha "Jarvis" */
  detected = signal(false);

  private recognition: any;
  private running = false;
  private paused = false;
  private onDetected?: () => void;

  constructor(private zone: NgZone) {}

  start(onDetected?: () => void) {
    if (onDetected) this.onDetected = onDetected;

    const SR =
      (window as any).SpeechRecognition ||
      (window as any).webkitSpeechRecognition;
    if (!SR) {
      console.warn('Wake word no disponible: SpeechRecognition no soportado');
      return;
    }

    this.recognition = new SR();
    this.recognition.lang = 'es-ES';
    this.recognition.continuous = true;
    this.recognition.interimResults = true;

    this.recognition.onresult = (event: any) => {
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const heard = event.results[i][0].transcript.toLowerCase();
        if (
          heard.includes('jarvis') ||
          heard.includes('yarvis') ||
          heard.includes('jarvi')
        ) {
          this.zone.run(() => {
            if (this.detected()) return; // evita disparos dobles
            this.detected.set(true);
            setTimeout(() => this.detected.set(false), 2000);
            this.onDetected?.();
          });
          break;
        }
      }
    };

    this.recognition.onend = () => {
      if (this.running && !this.paused) {
        setTimeout(() => {
          try {
            this.recognition?.start();
          } catch {
            /* ya iniciado */
          }
        }, 300);
      }
    };

    this.recognition.onerror = (event: any) => {
      if (
        event.error === 'not-allowed' ||
        event.error === 'service-not-allowed'
      ) {
        console.warn('Micrófono no permitido para wake word');
        this.stop();
      }
    };

    this.running = true;
    this.paused = false;
    this.isActive.set(true);
    try {
      this.recognition.start();
    } catch {
      /* ya iniciado */
    }
  }

  stop() {
    this.running = false;
    this.paused = false;
    this.isActive.set(false);
    this.recognition?.abort();
    this.recognition = null;
  }

  /** Suelta el micrófono un momento (mientras Jarvis escucha un comando) */
  pause() {
    if (!this.running || this.paused) return;
    this.paused = true;
    this.recognition?.abort();
  }

  /** Vuelve a escuchar el wake word después de un comando */
  resume() {
    if (!this.running || !this.paused) return;
    this.paused = false;
    setTimeout(() => {
      try {
        this.recognition?.start();
      } catch {
        /* ya iniciado */
      }
    }, 400);
  }
}
