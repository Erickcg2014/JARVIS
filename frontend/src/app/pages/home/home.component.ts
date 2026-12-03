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
import { AhoraCardComponent } from '../../shared/components/ahora-card/ahora-card.component';

/** Tras cada respuesta, Jarvis sigue escuchando este tiempo (conversación continua). */
const SEGUIR_ESCUCHANDO_MS = 8000;

type Mode = 'voice' | 'chat';

interface BloqueVisible {
  hora: string;
  titulo: string;
  emoji?: string;
  ahora: boolean;
}

/** Accesos rápidos de la pantalla de inicio (lo que más se pide). */
const ATAJOS = [
  { icono: '▤', texto: 'Plan de hoy', mensaje: '¿Qué tengo hoy?' },
  {
    icono: '◆',
    texto: '¿Cómo voy?',
    mensaje: '¿Cómo voy con mis objetivos esta semana?',
  },
  { icono: '✦', texto: 'Lectura de hoy', mensaje: 'Lectura de hoy' },
  { icono: '📚', texto: 'Modo estudio', mensaje: 'Modo estudio' },
  { icono: '♫', texto: 'Música', mensaje: 'Pon música' },
  { icono: '💬', texto: 'Un dicho', mensaje: 'Dime un dicho' },
];

@Component({
  selector: 'app-home',
  standalone: true,
  imports: [CommonModule, FormsModule, SphereComponent, AhoraCardComponent],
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

  /** Con conversación en pantalla, la esfera se hace pequeña y deja espacio al texto */
  compacto = computed(
    () =>
      this.jarvis.messages().length > 0 ||
      this.mode() === 'chat' ||
      (this.sphereState() === 'listening' && !!this.voice.transcript()),
  );

  /** Tamaño de la esfera según la pantalla */
  sphereSize = computed(() => {
    const { w, h } = this.viewport();
    if (this.compacto()) return w < 768 ? 74 : 104;
    const byH = (h - (w < 768 ? 430 : 520)) / 1.32; // deja espacio para cabecera, atajos y barra
    const byW = (w - 80) * 0.5;
    return Math.round(Math.max(140, Math.min(280, byH, byW)));
  });

  atajos = ATAJOS;
  bloque = signal<BloqueVisible | null>(null);
  pc = signal<boolean | null>(null); // null = Jarvis corre en el PC (sin servidor)
  vozRespuestas = signal(localStorage.getItem('jarvis_voz_texto') === '1');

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
  private contextoTimer: any;
  private sesion = 0;

  constructor(
    public jarvis: JarvisService,
    public voice: VoiceService,
    public wakeWord: WakeWordService,
    public modes: ModesService,
  ) {
    // Wake word: al detectar "Jarvis" responde "Sí, señor" y escucha
    effect(() => {
      if (this.wakeWord.detected()) {
        untracked(() => {
          if (this.sphereState() === 'idle')
            this.atenderWakeWord(this.wakeWord.comando());
        });
      }
    });
  }

  ngOnInit() {
    this.clockTimer = setInterval(() => this.now.set(new Date()), 1000);
    this.cargarContexto();
    this.contextoTimer = setInterval(() => this.cargarContexto(), 60_000);
  }

  ngOnDestroy() {
    clearInterval(this.clockTimer);
    clearInterval(this.contextoTimer);
    this.voice.stopSpeaking();
  }

  @HostListener('window:resize')
  onResize() {
    this.viewport.set({ w: window.innerWidth, h: window.innerHeight });
  }

  // ── Contexto: bloque actual/próximo y estado del PC ──────

  async cargarContexto() {
    try {
      const r = await fetch(`${this.jarvis.api}/plan/hoy`);
      if (r.ok) {
        const d = await r.json();
        const ahora = new Date();
        const min = ahora.getHours() * 60 + ahora.getMinutes();
        const aMin = (h: string) => {
          const [a, b] = (h || '0:0').split(':').map(Number);
          return a * 60 + b;
        };
        const pendientes = (d.bloques || []).filter(
          (b: any) =>
            !['hecho', 'omitido', 'reemplazado'].includes(b.estado) &&
            !['lista', 'hueco'].includes(b.tipo) &&
            !['revision', 'verificacion', 'plan_semanal', 'despertar'].includes(
              b.clave,
            ),
        );
        const actual = pendientes.find(
          (b: any) =>
            aMin(b.hora) <= min && min < aMin(b.hora) + (b.duracion || 30),
        );
        const proximo = pendientes.find((b: any) => aMin(b.hora) > min);
        const b = actual || proximo;
        this.bloque.set(
          b
            ? {
                hora: this.h12(b.hora),
                titulo: b.titulo,
                emoji: b.emoji,
                ahora: !!actual,
              }
            : null,
        );
      }
    } catch {
      /* sin horario: no se muestra */
    }
    try {
      const r = await fetch(`${this.jarvis.api}/salud`);
      if (r.ok) {
        const d = await r.json();
        this.pc.set(d.rol === 'servidor' ? !!d.pc : null);
      }
    } catch {
      /* nada */
    }
  }

  /** «13:30» → «1:30 p. m.» */
  h12(hhmm: string): string {
    const [h, m] = (hhmm || '0:0').split(':').map(Number);
    if (h === 12 && m === 0) return '12:00 m.';
    return `${h % 12 || 12}:${String(m).padStart(2, '0')} ${h < 12 ? 'a. m.' : 'p. m.'}`;
  }

  // ── Formato de las respuestas (negritas, listas, saltos de línea) ──

  formato(texto: string): string {
    const esc = (texto || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
    const lineas = esc.split('\n');
    let html = '',
      enLista = false;
    for (const l of lineas) {
      const item = l.match(/^\s*(?:[-•*]|\d+[.)])\s+(.*)$/);
      if (item) {
        if (!enLista) {
          html += '<ul>';
          enLista = true;
        }
        html += `<li>${item[1]}</li>`;
      } else {
        if (enLista) {
          html += '</ul>';
          enLista = false;
        }
        html += l.trim() ? `<p>${l}</p>` : '';
      }
    }
    if (enLista) html += '</ul>';
    return html.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
  }

  // ── Atajos y ajustes ─────────────────────────────────────

  usarAtajo(mensaje: string) {
    this.send(mensaje);
  }

  alternarVoz() {
    this.vozRespuestas.update((v) => !v);
    localStorage.setItem('jarvis_voz_texto', this.vozRespuestas() ? '1' : '0');
  }

  limpiar() {
    this.cancel();
    this.jarvis.clear();
    this.mode.set('voice');
  }

  // ── Saludo y reloj ────────────────────────────────────────

  /** «miércoles 25 de noviembre» (sin depender del idioma registrado en Angular) */
  fecha = computed(() =>
    this.now().toLocaleDateString('es-CO', {
      weekday: 'long',
      day: 'numeric',
      month: 'long',
    }),
  );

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
      await this.wakeWord.pause(); // libera el micrófono (espera a que el navegador lo suelte)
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
   * Wake word «Jarvis»:
   *  · «Jarvis, preséntate» (todo seguido) → atiende la orden de una vez, sin decir nada antes.
   *  · Solo «Jarvis» → escucha en silencio 2 s. Si no dice nada: «Sí, señor.» y escucha otra vez (6 s).
   */
  async atenderWakeWord(comando = '') {
    const sesion = ++this.sesion;
    const vigente = () => sesion === this.sesion;
    this.mode.set('voice');
    await this.wakeWord.pause(); // si el otro reconocimiento arranca antes, Chrome lo ignora
    if (!vigente()) return;
    try {
      let texto = comando;
      if (!texto) {
        this.sphereState.set('listening');
        texto = await this.voice.listen(2000);
        if (!vigente()) return;

        if (texto === SILENCIO || !texto.trim()) {
          this.sphereState.set('speaking');
          await this.voice.speak('Sí, señor.');
          if (!vigente()) return;
          this.sphereState.set('listening');
          texto = await this.voice.listen(6000);
          if (!vigente()) return;
        }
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

    // Habla si la pregunta llegó por voz, o si el señor activó la lectura de lo escrito (🔊).
    // La voz se prepara COMPLETA antes de mostrar el mensaje: texto y voz salen juntos, sin pausas.
    const hablar = spoken || this.vozRespuestas();
    let reproducir: (() => Promise<void>) | null = null;
    await this.jarvis.send(
      msg,
      hablar
        ? async (r) => {
            if (r.content)
              reproducir = await this.voice.preparar(r.voz || r.content);
          }
        : undefined,
    );
    this.scrollToBottom();
    this.modes.refresh(); // por si el mensaje inició o terminó un modo
    this.cargarContexto(); // el mensaje pudo cambiar el horario o el modo

    if (reproducir) {
      this.sphereState.set('speaking');
      await (reproducir as () => Promise<void>)();
    }
    this.sphereState.set('idle');
  }

  // ── Música ───────────────────────────────────────────────

  async playOption(id: string) {
    this.sphereState.set('thinking');
    const reply = await this.jarvis.playMusic(id);
    this.scrollToBottom();
    if (reply && this.vozRespuestas()) {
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
