import {
  Component,
  OnInit,
  OnDestroy,
  signal,
  HostListener,
  inject,
} from '@angular/core';
import { NavigationEnd, Router, RouterOutlet } from '@angular/router';
import { SwUpdate } from '@angular/service-worker';
import { filter } from 'rxjs';
import { CommonModule } from '@angular/common';
import { SidebarComponent } from './layout/sidebar/sidebar.component';
import { WebSocketService, WsMessage } from './core/services/websocket.service';
import { NotificationService } from './core/services/notification.service';
import { VoiceService } from './core/services/voice.service';
import { WakeWordService } from './core/services/wake-word.service';
import { initStars } from './core/utils/stars';
import { ModesService } from './core/services/modes.service';

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [RouterOutlet, CommonModule, SidebarComponent],
  templateUrl: './app.component.html',
  styleUrls: ['./app.component.scss'],
})
export class AppComponent implements OnInit, OnDestroy {
  toast = signal<string | null>(null);
  wakeActive = signal(false);
  sidebarOpen = signal(false); // colapsado por defecto
  /** En /login solo se muestra la pantalla de entrada (sin menú ni barra de estado) */
  enLogin = signal(location.pathname.startsWith('/login'));

  private router = inject(Router);
  private sw = inject(SwUpdate, { optional: true });

  private toastTimer: any;
  private wsUnsub?: () => void;
  private starsCleanup?: () => void;

  constructor(
    private ws: WebSocketService,
    private notify: NotificationService,
    public voice: VoiceService,
    public wakeWord: WakeWordService,
    public modes: ModesService,
  ) {}

  async ngOnInit() {
    this.router.events
      .pipe(filter((e) => e instanceof NavigationEnd))
      .subscribe((e) =>
        this.enLogin.set(
          (e as NavigationEnd).urlAfterRedirects.startsWith('/login'),
        ),
      );
    this.vigilarActualizaciones();
    await this.notify.requestPermission();

    this.ws.connect();
    this.wsUnsub = this.ws.onMessage((msg: WsMessage) => {
      if (msg.tipo === 'verificacion') {
        // La lista completa va a Telegram y a la pantalla Semana; aquí solo un aviso corto
        const corto =
          'Señor, es hora de verificar su día. Lo tiene en la pantalla Semana o en Telegram.';
        this.showToast('✅ ' + corto);
        this.notify.show('Jarvis', corto);
        this.voice.speak(corto);
        return;
      }
      if (
        [
          'notificacion',
          'recordatorio',
          'habito',
          'modo',
          'bloque',
          'checkin',
          'lectura',
        ].includes(msg.tipo)
      ) {
        this.showToast(msg.mensaje);
        this.notify.show('Jarvis', msg.mensaje);
        this.voice.speak(msg.mensaje);
        this.modes.refresh(); // cambio de fase, fin del modo, etc.
      }
    });

    // Estrellas de fondo
    setTimeout(() => {
      this.starsCleanup = initStars() ?? undefined;
    }, 100);
  }

  /**
   * Cada despliegue nuevo se aplica solo: la app revisa al abrir y cada 15 min; cuando la versión
   * nueva está descargada, recarga (sin interrumpir si Jarvis está hablando o escuchando).
   */
  private vigilarActualizaciones() {
    if (!this.sw?.isEnabled) return;
    this.sw.versionUpdates
      .pipe(filter((e) => e.type === 'VERSION_READY'))
      .subscribe(() => {
        const recargar = () => {
          if (this.voice.state() === 'idle') location.reload();
          else setTimeout(recargar, 5000);
        };
        recargar();
      });
    this.sw.checkForUpdate().catch(() => {});
    setInterval(
      () => this.sw?.checkForUpdate().catch(() => {}),
      15 * 60 * 1000,
    );
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible')
        this.sw?.checkForUpdate().catch(() => {});
    });
  }

  ngOnDestroy() {
    this.ws.disconnect();
    this.wsUnsub?.();
    this.wakeWord.stop();
    this.starsCleanup?.();
  }

  // Escucha el evento que emite el sidebar al colapsar/expandir
  onSidebarToggle(open: boolean) {
    this.sidebarOpen.set(open);
  }

  toggleWakeWord() {
    if (this.wakeWord.isActive()) {
      this.wakeWord.stop();
      this.wakeActive.set(false);
    } else {
      this.wakeWord.start(() => {
        this.showToast('¡Wake word detectado!');
      });
      this.wakeActive.set(true);
      this.showToast('Escuchando wake word "Jarvis"…');
    }
  }

  // ── Modo activo ──────────────────────────────────────────
  async stopMode() {
    this.showToast(await this.modes.requestStop());
  }

  async confirmStopMode() {
    this.showToast(await this.modes.confirmStop());
  }

  keepMode() {
    this.modes.state.update((s) => ({ ...s, esperando_confirmacion: false }));
    this.showToast('¡Eso es! Seguimos 💪');
  }

  showToast(msg: string) {
    this.toast.set(msg);
    clearTimeout(this.toastTimer);
    this.toastTimer = setTimeout(() => this.toast.set(null), 5000);
  }

  get wsConnected() {
    return this.ws.connected();
  }
}
