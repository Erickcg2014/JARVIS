import { Injectable, signal } from '@angular/core';

export type VoiceState = 'idle' | 'listening' | 'speaking';

/** Resultado de escuchar: no habló dentro del tiempo de espera */
export const SILENCIO = '__silencio__';

@Injectable({ providedIn: 'root' })
export class VoiceService {
  state = signal<VoiceState>('idle');
  transcript = signal<string>('');
  /** 'fish' = voz de Jarvis (Fish Audio); 'navegador' = voz de respaldo */
  proveedor = signal<'fish' | 'navegador'>('navegador');

  private readonly api = `${location.protocol}//${location.hostname}:8000`;
  private recognition: any;
  private synth = window.speechSynthesis;
  private audio = new Audio();
  private cola: Promise<void> = Promise.resolve();
  private turno = 0; // sube al cancelar: lo encolado ya no suena
  private memoria = new Map<string, string>(); // frases cortas ya descargadas → URL del audio
  private escuchaActiva = false;

  constructor() {
    this.initRecognition();
    this.revisarVoz();
  }

  private initRecognition() {
    const SR =
      (window as any).SpeechRecognition ||
      (window as any).webkitSpeechRecognition;
    if (!SR) {
      console.warn('SpeechRecognition no soportado en este navegador');
      return;
    }
    this.recognition = new SR();
    this.recognition.lang = 'es-ES';
    this.recognition.continuous = false;
    this.recognition.interimResults = true; // para ver en vivo lo que va diciendo
    this.recognition.maxAlternatives = 1;
  }

  private async revisarVoz() {
    try {
      const r = await fetch(`${this.api}/voz/estado`);
      const e = await r.json();
      this.proveedor.set(e.activa ? 'fish' : 'navegador');
    } catch {
      this.proveedor.set('navegador');
    }
  }

  // ── Escuchar ─────────────────────────────────────────────

  /**
   * Escucha una frase. Con `esperaMaxMs`, si no empieza a hablar en ese tiempo devuelve SILENCIO.
   * Cuando el señor deja de hablar, espera `pausaFinMs` (2 s) por si continúa; si sigue hablando,
   * se suma a la misma frase. Así no se corta «Jarvis, pon… [pausa] …la música de estudio».
   */
  listen(esperaMaxMs?: number, pausaFinMs = 2000): Promise<string> {
    return new Promise<string>((resolve, reject) => {
      if (!this.recognition) {
        reject('Speech recognition no disponible');
        return;
      }
      this.state.set('listening');
      this.transcript.set('');
      let hablo = false;
      let terminado = false;
      let espera: any;
      let pausa: any;
      let texto = '';
      let escuchando = false;
      this.escuchaActiva = true;

      const fin = (valor: string) => {
        if (terminado) return;
        terminado = true;
        this.escuchaActiva = false;
        clearTimeout(espera);
        clearTimeout(pausa);
        try {
          this.recognition.abort();
        } catch {
          /* nada */
        }
        this.state.set('idle');
        resolve(valor);
      };
      const callado = () => (esperaMaxMs ? SILENCIO : '');
      const arrancar = (intento = 0) => {
        if (terminado) return;
        try {
          this.recognition.start();
          escuchando = true;
        } catch {
          // El micrófono aún lo tiene otro reconocimiento (el del wake word): reintenta
          if (intento < 8) setTimeout(() => arrancar(intento + 1), 150);
        }
      };

      if (esperaMaxMs) {
        espera = setTimeout(() => {
          if (!hablo) fin(SILENCIO);
        }, esperaMaxMs);
      }

      this.recognition.onspeechstart = () => {
        hablo = true;
        clearTimeout(espera);
        clearTimeout(pausa); // siguió hablando: no se envía todavía
      };
      this.recognition.onresult = (event: any) => {
        let interino = '';
        for (let i = event.resultIndex; i < event.results.length; i++) {
          const r = event.results[i];
          if (r.isFinal) texto = `${texto} ${r[0].transcript}`.trim();
          else interino += r[0].transcript;
        }
        hablo = true;
        clearTimeout(espera);
        this.transcript.set(`${texto} ${interino}`.trim());
      };
      this.recognition.onerror = (event: any) => {
        if (['no-speech', 'aborted', 'network'].includes(event.error)) return; // onend decide
        if (!terminado) {
          terminado = true;
          this.escuchaActiva = false;
          clearTimeout(espera);
          clearTimeout(pausa);
          this.state.set('idle');
          reject(event.error);
        }
      };
      this.recognition.onend = () => {
        escuchando = false;
        if (terminado) return;
        if (!texto) {
          if (!hablo && !esperaMaxMs) {
            fin('');
            return;
          }
          if (!hablo) {
            arrancar();
            return;
          } // aún dentro del tiempo de espera: sigue escuchando
        }
        // Terminó una frase: 2 s de margen por si continúa (se vuelve a escuchar en ese tiempo)
        clearTimeout(pausa);
        pausa = setTimeout(() => fin(texto || callado()), pausaFinMs);
        arrancar();
      };

      arrancar();
    }).then((t) => {
      if (t !== SILENCIO) this.transcript.set(t);
      return t;
    });
  }

  stopListening() {
    this.escuchaActiva = false;
    try {
      this.recognition?.abort();
    } catch {
      /* nada */
    }
    this.state.set('idle');
  }

  // ── Hablar ───────────────────────────────────────────────

  /** Encola el texto y resuelve cuando termina de decirlo */
  speak(text: string): Promise<void> {
    const turno = this.turno;
    this.cola = this.cola.then(() =>
      turno === this.turno ? this.decir(text, turno) : undefined,
    );
    return this.cola;
  }

  /**
   * Pide TODOS los trozos de la voz a la vez y espera solo el PRIMERO (el más corto): así el mensaje y la
   * voz salen juntos y rápido. Los demás terminan de llegar mientras suena el primero, sin pausas.
   * Si el primero tarda más de `limiteMs`, devuelve igual (habla cuando llegue).
   */
  async preparar(text: string, limiteMs = 6000): Promise<() => Promise<void>> {
    const turno = this.turno;
    const trozos = await this.plan(text);
    if (!trozos.length) return async () => {};
    if (this.proveedor() !== 'fish') {
      return () =>
        this.encolar(async () => {
          for (const t of trozos) {
            if (turno !== this.turno) return;
            await this.decirNavegador(t);
          }
        });
    }
    const descargas = trozos.map((t) => this.descargar(t));
    await Promise.race([
      descargas[0],
      new Promise((r) => setTimeout(r, limiteMs)),
    ]);
    return () =>
      this.encolar(async () => {
        for (let i = 0; i < trozos.length; i++) {
          const url = await descargas[i];
          if (turno !== this.turno) return;
          if (url) await this.reproducir(url);
          else await this.decirNavegador(trozos[i]);
        }
      });
  }

  private encolar(fn: () => Promise<void>): Promise<void> {
    const turno = this.turno;
    this.cola = this.cola.then(async () => {
      if (turno !== this.turno) return;
      this.state.set('speaking');
      try {
        await fn();
      } finally {
        if (turno === this.turno) this.state.set('idle');
      }
    });
    return this.cola;
  }

  private async decir(text: string, turno: number) {
    this.state.set('speaking');
    try {
      const trozos = await this.plan(text);
      if (!trozos.length) return;
      if (this.proveedor() === 'fish') {
        // Todos los trozos se piden a la vez: cuando termina uno, el siguiente ya está listo
        const descargas = trozos.map((t) => this.descargar(t));
        for (let i = 0; i < trozos.length; i++) {
          const url = await descargas[i];
          if (turno !== this.turno) return;
          if (url) await this.reproducir(url);
          else await this.decirNavegador(trozos[i]); // ese trozo falló: voz de respaldo
        }
      } else {
        for (const t of trozos) {
          if (turno !== this.turno) return;
          await this.decirNavegador(t);
        }
      }
    } finally {
      if (turno === this.turno) this.state.set('idle');
    }
  }

  /** El backend limpia el texto (emojis, enlaces) y lo divide igual que su caché */
  private async plan(text: string): Promise<string[]> {
    try {
      const r = await fetch(`${this.api}/voz/plan`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ texto: text }),
      });
      const p = await r.json();
      this.proveedor.set(p.activa ? 'fish' : 'navegador');
      return p.trozos ?? [];
    } catch {
      this.proveedor.set('navegador');
      const limpio = this.limpiar(text);
      return limpio ? [limpio] : [];
    }
  }

  private async descargar(texto: string): Promise<string | null> {
    const guardado = this.memoria.get(texto);
    if (guardado) return guardado;
    try {
      const r = await fetch(`${this.api}/voz/tts`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ texto }),
      });
      if (r.status !== 200) return null;
      const url = URL.createObjectURL(await r.blob());
      if (texto.length < 80) this.memoria.set(texto, url);
      return url;
    } catch {
      return null;
    }
  }

  private reproducir(url: string): Promise<void> {
    return new Promise((resolve) => {
      const listo = () => {
        this.audio.onended = this.audio.onerror = this.audio.onpause = null;
        resolve();
      };
      this.audio.onended = listo;
      this.audio.onerror = listo;
      this.audio.onpause = listo; // stopSpeaking() pausa el audio
      this.audio.src = url;
      this.audio.play().catch(listo);
    });
  }

  private decirNavegador(text: string): Promise<void> {
    return new Promise((resolve) => {
      const u = new SpeechSynthesisUtterance(this.limpiar(text));
      u.lang = 'es-ES';
      const voces = this.synth.getVoices();
      const voz =
        voces.find((v) => v.lang.startsWith('es') && v.localService) ||
        voces.find((v) => v.lang.startsWith('es'));
      if (voz) u.voice = voz;
      u.onend = () => resolve();
      u.onerror = () => resolve();
      this.synth.speak(u);
    });
  }

  private limpiar(t: string): string {
    return t
      .replace(/\[[^\]\n]{1,40}\]/g, '') // [etiquetas] de tono: solo las entiende Fish
      .replace(/https?:\/\/\S+/g, '')
      .replace(/[*_`#>~|[\]]/g, '')
      .replace(/[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{FE0F}\u{200D}]/gu, '')
      .trim();
  }

  /** Interrumpe lo que esté diciendo y vacía la cola */
  stopSpeaking() {
    this.turno++;
    this.synth.cancel();
    this.audio.pause();
    this.cola = Promise.resolve();
    this.state.set('idle');
  }

  get isSupported(): boolean {
    return !!(
      ((window as any).SpeechRecognition ||
        (window as any).webkitSpeechRecognition) &&
      window.speechSynthesis
    );
  }
}
