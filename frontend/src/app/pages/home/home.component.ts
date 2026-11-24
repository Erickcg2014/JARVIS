import {
  Component,
  OnInit,
  OnDestroy,
  signal,
  computed,
  effect,
  ElementRef,
  ViewChild,
  HostListener,
  untracked,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import {
  JarvisService,
  JarvisAction,
} from '../../core/services/jarvis.service';
import { VoiceService, SILENCIO } from '../../core/services/voice.service';
import { WakeWordService } from '../../core/services/wake-word.service';
import { ModesService } from '../../core/services/modes.service';
import {
  SphereComponent,
  SphereState,
} from '../../shared/components/sphere/sphere.component';

/** Tras cada respuesta, Jarvis sigue escuchando este tiempo (conversación continua). */
const SEGUIR_ESCUCHANDO_MS = 8000;

type Mode = 'voice' | 'chat';

@Component({
  selector: 'app-home',
  standalone: true,
  imports: [CommonModule, FormsModule, SphereComponent],
  templateUrl: './home.component.html',
  styleUrls: ['./home.component.scss'],
})
export class HomeComponent implements OnInit, OnDestroy {
  @ViewChild('chatScroll') chatRef?: ElementRef<HTMLDivElement>;
  @ViewChild('chatInput') inputRef?: ElementRef<HTMLInputElement>;

  mode = signal<Mode>('voice');
  input = signal('');
  sphereState = signal<SphereState>('idle');
  now = signal(new Date());
  viewport = signal({ w: window.innerWidth, h: window.innerHeight });

  /** Tamaño de la esfera según el modo y la pantalla */
  sphereSize = computed(() => {
    const { w, h } = this.viewport();
    if (this.mode() === 'chat') return w < 768 ? 84 : 110;
    const byH = (h - 380) / 1.32; // deja espacio para cabecera, subtítulos y botones
    const byW = (w - 120) * 0.45;
    return Math.round(Math.max(180, Math.min(320, byH, byW)));
  });

  /** Última respuesta de Jarvis, para mostrarla como subtítulo en modo voz */
  lastReply = computed(() => {
    const msgs = this.jarvis.messages();
    for (let i = msgs.length - 1; i >= 0; i--) {
      if (msgs[i].role === 'jarvis') return msgs[i].content;
    }
    return '';
  });

  /** Texto de voz (con etiquetas de tono) de la última respuesta, si lo hay */
  lastVoice = computed(() => {
    const msgs = this.jarvis.messages();
    const last = msgs[msgs.length - 1];
    return last?.role === 'jarvis' ? (last.voz ?? '') : '';
  });

  /** Acción de la última respuesta (tarjeta de música o menú) para el modo voz */
  lastAction = computed<JarvisAction | null>(() => {
    const msgs = this.jarvis.messages();
    const last = msgs[msgs.length - 1];
    return last?.role === 'jarvis' ? (last.accion ?? null) : null;
  });

  stateLabel = computed(
    () =>
      ({
        idle: 'En espera',
        listening: 'Escuchando…',
        thinking: 'Procesando…',
        speaking: 'Respondiendo…',
      })[this.sphereState()],
  );

  private clockTimer: any;
  private sesion = 0;

  constructor(
    public jarvis: JarvisService,
    public voice: VoiceService,
    public wakeWord: WakeWordService,
    private modes: ModesService,
  ) {
    // Wake word: al detectar "Jarvis" responde "Sí, señor" y escucha
    effect(() => {
      if (this.wakeWord.detected()) {
        untracked(() => {
          if (this.sphereState() === 'idle') this.atenderWakeWord();
        });
      }
    });
  }

  ngOnInit() {
    this.clockTimer = setInterval(() => this.now.set(new Date()), 1000);
  }

  ngOnDestroy() {
    clearInterval(this.clockTimer);
    this.voice.stopSpeaking();
  }

  @HostListener('window:resize')
  onResize() {
    this.viewport.set({ w: window.innerWidth, h: window.innerHeight });
  }

  // ── Saludo y reloj ────────────────────────────────────────

  get greeting(): string {
    const h = this.now().getHours();
    if (h < 12) return 'Buenos días';
    if (h < 18) return 'Buenas tardes';
    return 'Buenas noches';
  }

  // ── Botones principales ───────────────────────────────────

  /** Botón "Hablar": abre la esfera y escucha */
  async talk() {
    this.mode.set('voice');

    // Si ya está activo, el botón sirve para cancelar
    if (this.sphereState() !== 'idle') {
      this.cancel();
      return;
    }

    this.sphereState.set('listening');
    try {
      this.wakeWord.pause(); // libera el micrófono para el comando
      const sesion = ++this.sesion;
      const text = await this.voice.listen();
      if (text.trim() && text !== SILENCIO) {
        await this.conversar(text, () => sesion === this.sesion);
      } else {
        this.sphereState.set('idle');
      }
    } catch {
      this.sphereState.set('idle');
    } finally {
      this.wakeWord.resume();
    }
  }

  /**
   * "Jarvis" → "Sí, señor." y escucha. Si en 2 s no dice nada:
   * "¿En qué le puedo ayudar, señor?" y escucha otra vez (6 s). Si sigue en silencio, vuelve a esperar.
   */
  async atenderWakeWord() {
    const sesion = ++this.sesion;
    const vigente = () => sesion === this.sesion;
    this.mode.set('voice');
    this.wakeWord.pause();
    try {
      this.sphereState.set('speaking');
      await this.voice.speak('Sí, señor.');
      if (!vigente()) return;

      this.sphereState.set('listening');
      let texto = await this.voice.listen(2000);
      if (!vigente()) return;

      if (texto === SILENCIO) {
        this.sphereState.set('speaking');
        await this.voice.speak('¿En qué le puedo ayudar, señor?');
        if (!vigente()) return;
        this.sphereState.set('listening');
        texto = await this.voice.listen(6000);
        if (!vigente()) return;
      }

      if (texto !== SILENCIO && texto.trim()) {
        await this.conversar(texto, vigente);
      } else {
        this.sphereState.set('idle');
      }
    } catch {
      if (vigente()) this.sphereState.set('idle');
    } finally {
      if (vigente()) this.wakeWord.resume();
    }
  }

  /**
   * Conversación continua: después de cada respuesta escucha 8 s más, sin volver a decir "Jarvis".
   * Termina con silencio o con «Gracias, Jarvis» / «Eso es todo» (el backend responde
   * «Con gusto, señor.» o «Entendido, señor.» con la acción fin_conversacion).
   */
  private async conversar(primero: string, vigente: () => boolean) {
    let texto = primero;
    for (let turno = 0; turno < 30; turno++) {
      await this.send(texto, true);
      if (!vigente() || this.lastAction()?.tipo === 'fin_conversacion') break;

      this.sphereState.set('listening');
      const siguiente = await this.voice.listen(SEGUIR_ESCUCHANDO_MS);
      if (!vigente()) return;
      if (siguiente === SILENCIO || !siguiente.trim()) break;
      texto = siguiente;
    }
    if (vigente()) this.sphereState.set('idle');
  }

  /** Botón "Escribir": abre el chat */
  write() {
    this.mode.set('chat');
    this.scrollToBottom();
    setTimeout(() => this.inputRef?.nativeElement.focus(), 350);
  }

  cancel() {
    this.sesion++; // corta el diálogo del wake word si estaba en curso
    this.wakeWord.resume();
    this.voice.stopListening();
    this.voice.stopSpeaking();
    this.sphereState.set('idle');
  }

  // ── Envío ────────────────────────────────────────────────

  async send(text?: string, spoken = false) {
    const msg = (text ?? this.input()).trim();
    if (!msg || this.jarvis.loading()) return;

    this.input.set('');
    this.sphereState.set('thinking');
    this.scrollToBottom();

    await this.jarvis.send(msg);
    this.scrollToBottom();
    this.modes.refresh(); // por si el mensaje inició o terminó un modo

    const reply = this.lastReply();
    // En modo voz responde hablando; en el chat solo si la pregunta llegó por voz
    if (reply && (this.mode() === 'voice' || spoken)) {
      this.sphereState.set('speaking');
      await this.voice.speak(this.lastVoice() || reply); // con [pausa breve] si la trae
    }
    this.sphereState.set('idle');
  }

  // ── Música ───────────────────────────────────────────────

  async playOption(id: string) {
    this.sphereState.set('thinking');
    const reply = await this.jarvis.playMusic(id);
    this.scrollToBottom();
    if (reply && this.mode() === 'voice') {
      this.sphereState.set('speaking');
      await this.voice.speak(reply.content);
    }
    this.sphereState.set('idle');
  }

  // ── Modos ────────────────────────────────────────────────

  confirmStop() {
    this.send('sí, terminar');
  }

  keepMode() {
    this.jarvis.addLocal('¡Eso es! Seguimos 💪');
    this.scrollToBottom();
  }

  musicControl(accion: 'pausa' | 'siguiente' | 'anterior') {
    this.jarvis.musicControl(accion);
  }

  onEnter(e: KeyboardEvent) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      this.send();
    }
  }

  private scrollToBottom() {
    setTimeout(() => {
      const el = this.chatRef?.nativeElement;
      if (el) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
    }, 60);
  }
}
