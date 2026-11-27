import { Injectable, signal, NgZone } from '@angular/core';

@Injectable({ providedIn: 'root' })
export class WakeWordService {
  /** El usuario activó el wake word (aunque esté en pausa momentánea) */
  isActive = signal(false);
  /** Se pone en true ~2 s cada vez que se escucha "Jarvis" */
  detected = signal(false);
  /** Lo que se dijo en la MISMA frase después de "Jarvis" («Jarvis, preséntate» → «preséntate»). Vacío si solo dijo "Jarvis". */
  comando = signal('');

  private pendiente: { indice: number; timer: any; texto: string } | null =
    null;

  private recognition: any;
  private running = false;
  private paused = false;
  private onDetected?: () => void;
  private alTerminar: (() => void) | null = null;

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
        const heard: string = event.results[i][0].transcript;
        const m = heard.match(
          /\b(?:jarvis|yarvis|jarvi|yarvi)\b[\s,.:!¡¿?]*(.*)$/i,
        );
        if (!m) continue;
        if (this.detected()) return; // ya se disparó
        // Se espera a que termine la frase para no cortar «Jarvis, preséntate»
        if (!this.pendiente) {
          this.pendiente = {
            indice: i,
            texto: m[1],
            timer: setTimeout(() => this.disparar(), 2000),
          };
        } else {
          this.pendiente.texto = m[1];
        }
        if (event.results[i].isFinal) this.disparar();
        break;
      }
    };

    this.recognition.onend = () => {
      const avisar = this.alTerminar;
      this.alTerminar = null;
      avisar?.(); // pause() espera este momento para soltar el micrófono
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

  private disparar() {
    if (!this.pendiente) return;
    clearTimeout(this.pendiente.timer);
    const texto = this.pendiente.texto.trim();
    this.pendiente = null;
    this.zone.run(() => {
      if (this.detected()) return; // evita disparos dobles
      this.comando.set(texto.length >= 2 ? texto : '');
      this.detected.set(true);
      setTimeout(() => this.detected.set(false), 2000);
      this.onDetected?.();
    });
  }

  stop() {
    this.running = false;
    this.paused = false;
    this.isActive.set(false);
    this.recognition?.abort();
    this.recognition = null;
  }

  /**
   * Suelta el micrófono un momento (mientras Jarvis escucha un comando). Resuelve cuando el navegador
   * ya lo soltó: si el otro reconocimiento arranca antes, Chrome lo ignora y «Jarvis» solo no funcionaba.
   */
  pause(): Promise<void> {
    if (!this.running || this.paused) return Promise.resolve();
    this.paused = true;
    if (this.pendiente) clearTimeout(this.pendiente.timer);
    this.pendiente = null;
    return new Promise((resolve) => {
      const listo = () => {
        clearTimeout(t);
        resolve();
      };
      const t = setTimeout(() => {
        this.alTerminar = null;
        resolve();
      }, 800);
      this.alTerminar = listo;
      try {
        this.recognition?.abort();
      } catch {
        listo();
      }
    });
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
