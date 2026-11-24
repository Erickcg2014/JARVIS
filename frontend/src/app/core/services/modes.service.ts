import { Injectable, signal, computed, OnDestroy } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';

export interface ModeState {
  activo: boolean;
  id?: string;
  nombre?: string;
  icono?: string;
  fase?: 'enfoque' | 'descanso' | 'descanso_largo' | 'bloque';
  fase_n?: number | null;
  fase_de?: number | null;
  restante_fase_seg?: number;
  restante_total_seg?: number;
  esperando_confirmacion?: boolean;
}

@Injectable({ providedIn: 'root' })
export class ModesService implements OnDestroy {
  private readonly api = `${location.protocol}//${location.hostname}:8000`;

  state = signal<ModeState>({ activo: false });
  /** Segundos restantes de la fase, actualizados cada segundo en el navegador */
  remaining = signal(0);

  faseLabel = computed(() => {
    const s = this.state();
    switch (s.fase) {
      case 'enfoque':
        return s.fase_n ? `Enfoque ${s.fase_n}/${s.fase_de}` : 'Enfoque';
      case 'descanso':
        return 'Descanso';
      case 'descanso_largo':
        return 'Descanso largo';
      default:
        return '';
    }
  });

  clock = computed(() => {
    const t = Math.max(0, this.remaining());
    const h = Math.floor(t / 3600);
    const m = Math.floor((t % 3600) / 60);
    const s = t % 60;
    const mm = String(m).padStart(2, '0');
    const ss = String(s).padStart(2, '0');
    return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
  });

  private pollTimer: any;
  private tickTimer: any;

  constructor(private http: HttpClient) {
    this.refresh();
    this.pollTimer = setInterval(() => this.refresh(), 10000);
    this.tickTimer = setInterval(() => {
      if (!this.state().activo) return;
      this.remaining.update((r) => r - 1);
      if (this.remaining() <= 0) this.refresh(); // cambió de fase
    }, 1000);
  }

  ngOnDestroy() {
    clearInterval(this.pollTimer);
    clearInterval(this.tickTimer);
  }

  async refresh() {
    try {
      const s = await firstValueFrom(
        this.http.get<ModeState>(`${this.api}/modes/estado`),
      );
      this.state.set(s);
      this.remaining.set(s.restante_fase_seg ?? 0);
    } catch {
      /* backend apagado: se reintenta en el siguiente ciclo */
    }
  }

  /** Primer clic: Jarvis pide confirmación (modos con bloqueo). Devuelve su mensaje. */
  async requestStop(): Promise<string> {
    const r = await firstValueFrom(
      this.http.post<{ respuesta: string }>(`${this.api}/modes/stop`, {
        confirmar: false,
      }),
    );
    await this.refresh();
    return r.respuesta;
  }

  async confirmStop(): Promise<string> {
    const r = await firstValueFrom(
      this.http.post<{ respuesta: string }>(`${this.api}/modes/stop`, {
        confirmar: true,
      }),
    );
    await this.refresh();
    return r.respuesta;
  }
}
