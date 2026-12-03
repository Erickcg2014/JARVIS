import { Component, OnDestroy, OnInit, computed, input, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { Ahora, EstudioService } from '../../../core/services/estudio.service';

/**
 * Tarjeta «Ahora» (Fase ESTUDIO, etapa 7): la franja en curso (estudio o trabajo), el microbloque actual con su
 * cuenta regresiva, lo que sigue y los botones «Terminé» / «Avancé hasta…» (o el nivel A/B/C en trabajo).
 * Se refresca cada 30 s y al terminar cada paso; la cuenta regresiva corre cada segundo en el navegador.
 */
@Component({
  selector: 'app-ahora-card',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './ahora-card.component.html',
  styleUrls: ['./ahora-card.component.scss'],
})
export class AhoraCardComponent implements OnInit, OnDestroy {
  /** Versión corta (en la pantalla principal): sin instrucciones largas ni lista de pasos */
  compacta = input(false);

  datos = signal<Ahora | null>(null);
  restante = signal(0);
  mensaje = signal('');
  pidiendoAvance = signal(false);
  textoAvance = '';
  ocupado = signal(false);

  private reloj?: ReturnType<typeof setInterval>;
  private refresco?: ReturnType<typeof setInterval>;

  constructor(private est: EstudioService) {}

  franja = computed(() => this.datos()?.franja ?? null);
  guia = computed(() => this.datos()?.guia ?? null);
  esEstudio = computed(() => this.franja()?.franja_tipo === 'estudio');
  esCierre = computed(() => this.franja()?.clave === 'cierre_estudio');
  esDescanso = computed(() => this.franja()?.franja_tipo === 'descanso');
  enCurso = computed(() => !!this.datos()?.en_curso);
  paso = computed(() => {
    const g = this.guia();
    return g && g.actual !== null && g.actual !== undefined ? g.pasos[g.actual] : null;
  });
  siguientes = computed(() => {
    const g = this.guia();
    if (!g || g.actual === null || g.actual === undefined) return g?.pasos ?? [];
    return g.pasos.slice(g.actual + 1);
  });
  progresoPaso = computed(() => {
    const p = this.paso();
    if (!p) return 0;
    const total = p.min * 60;
    return Math.max(0, Math.min(100, 100 - (this.restante() / total) * 100));
  });
  cuenta = computed(() => {
    const s = Math.max(0, this.restante());
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  });
  rango = computed(() => {
    const f = this.franja();
    return f ? `${this.h12(f.hora)} – ${this.h12(this.sumar(f.hora, f.duracion))}` : '';
  });
  /** Lo que se estudia en la franja (sin las líneas de enlaces) */
  items = computed(() => this.datos()?.items ?? []);
  enlaces = computed(() => (this.franja()?.descripcion || '').split('\n').map(l => l.trim()).filter(l => l.startsWith('http')));

  ngOnInit() {
    this.cargar();
    this.refresco = setInterval(() => this.cargar(), 30_000);
    this.reloj = setInterval(() => {
      if (!this.enCurso() || !this.paso()) return;
      const r = this.restante() - 1;
      this.restante.set(r);
      if (r <= 0) this.cargar();
    }, 1000);
  }

  ngOnDestroy() {
    clearInterval(this.reloj);
    clearInterval(this.refresco);
  }

  async cargar() {
    try {
      const d = await this.est.ahora();
      this.datos.set(d);
      this.restante.set(d.guia?.segundos_restantes ?? 0);
    } catch {
      /* sin conexión: se conserva lo último */
    }
  }

  private async hacer(fn: () => Promise<{ texto: string }>) {
    if (this.ocupado()) return;
    this.ocupado.set(true);
    try {
      const r = await fn();
      this.avisar(r.texto);
      await this.cargar();
    } catch (e) {
      this.avisar('⚠️ ' + (e as Error).message);
    } finally {
      this.ocupado.set(false);
    }
  }

  siguiente() { const f = this.franja(); if (f) this.hacer(() => this.est.siguientePaso(f.id)); }
  termine() { const f = this.franja(); if (f) this.hacer(() => this.est.termine(f.id)); }
  terminarTrabajo() { const f = this.franja(); if (f) this.hacer(() => this.est.terminarFranja(f.id)); }
  nivel(n: 'A' | 'B' | 'C') { const f = this.franja(); if (f) this.hacer(() => this.est.nivel(f.id, n)); }
  enviarAvance() {
    const f = this.franja();
    const t = this.textoAvance.trim();
    if (!f || !t) return;
    this.pidiendoAvance.set(false);
    this.textoAvance = '';
    this.hacer(() => this.est.avance(f.id, t));
  }

  private avisar(t: string) {
    this.mensaje.set(t);
    setTimeout(() => this.mensaje() === t && this.mensaje.set(''), 9000);
  }

  h12(hhmm: string): string {
    const [h, m] = hhmm.split(':').map(Number);
    if (h === 12 && m === 0) return '12:00 m.';
    const sufijo = h < 12 ? 'a. m.' : 'p. m.';
    return `${((h + 11) % 12) + 1}:${String(m).padStart(2, '0')} ${sufijo}`;
  }

  private sumar(hhmm: string, min: number): string {
    const [h, m] = hhmm.split(':').map(Number);
    const t = h * 60 + m + min;
    return `${String(Math.floor(t / 60) % 24).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}`;
  }
}
