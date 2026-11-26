import { Component, OnInit, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { HttpClient } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';

interface ItemCheck {
  id: number;
  titulo: string;
  emoji: string;
  hora: string;
  verificado: '' | 'si' | 'parcial' | 'no';
  minima: string;
  racha?: number;
  clave?: string;
}

interface Checklist {
  texto: string;
  items: ItemCheck[];
  completo: boolean;
  cierre?: string | null;
}

interface FilaGrid {
  clave: string;
  titulo: string;
  emoji: string;
  dias: (string | null)[];
  pct: number;
  planeados: number;
}

interface Resumen {
  lunes: string;
  domingo: string;
  puntaje: number;
  sin_verificar: number;
  grid: FilaGrid[];
  despertares: { fecha: string; meta: string; real: string | null }[];
  mensajes: string[];
  logros: string[];
  niveles: Record<string, string | number>;
  tema: string;
  analisis: string | null;
}

interface Bloque {
  id: number;
  fecha: string;
  clave: string;
  titulo: string;
  emoji: string;
  hora: string;
  duracion: number;
  estado: string;
  verificado: string;
  tipo: string;
}

interface Periodo {
  desde: string;
  hasta: string;
  tipo: string;
  nota: string;
}

@Component({
  selector: 'app-semana',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './semana.component.html',
  styleUrls: ['./semana.component.scss'],
})
export class SemanaComponent implements OnInit {
  private api = `${location.protocol}//${location.hostname}:8000`;

  readonly dias = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom'];
  lunes = signal(this.lunesDe(new Date()));
  checklist = signal<Checklist | null>(null);
  /** Día que se está revisando en «Cumplimiento» (por defecto hoy) */
  diaCumplimiento = signal(this.iso(new Date()));
  resumen = signal<Resumen | null>(null);
  bloques = signal<Bloque[]>([]);
  periodos = signal<Periodo[]>([]);
  cargando = signal(true);
  armando = signal(false);
  mensaje = signal('');
  nuevoPeriodo: Periodo = {
    desde: '',
    hasta: '',
    tipo: 'vacaciones',
    nota: '',
  };

  esSemanaActual = computed(() => this.lunes() === this.lunesDe(new Date()));
  porDia = computed(() => {
    const grupos: Bloque[][] = [[], [], [], [], [], [], []];
    for (const b of this.bloques()) {
      if (
        b.tipo === 'lista' ||
        ['verificacion', 'plan_semanal', 'revision', 'hueco_descanso'].includes(
          b.clave,
        )
      )
        continue;
      grupos[(new Date(b.fecha + 'T12:00:00').getDay() + 6) % 7].push(b);
    }
    return grupos;
  });

  constructor(private http: HttpClient) {}

  async ngOnInit() {
    await this.cargar();
  }

  private lunesDe(d: Date): string {
    const x = new Date(d);
    x.setDate(x.getDate() - ((x.getDay() + 6) % 7));
    return this.iso(x);
  }

  private iso(d: Date): string {
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }

  async cargar() {
    this.cargando.set(true);
    try {
      const [r, b, p] = await Promise.all([
        firstValueFrom(
          this.http.get<Resumen>(
            `${this.api}/plan/semana?lunes=${this.lunes()}`,
          ),
        ),
        firstValueFrom(
          this.http.get<Bloque[]>(
            `${this.api}/plan/semana/bloques?lunes=${this.lunes()}`,
          ),
        ),
        firstValueFrom(
          this.http.get<{ periodos: Periodo[] }>(`${this.api}/plan/periodos`),
        ),
      ]);
      this.resumen.set(r);
      this.bloques.set(b);
      this.periodos.set(p.periodos);
      if (!this.diasCumplimiento().includes(this.diaCumplimiento())) {
        const dias = this.diasCumplimiento();
        this.diaCumplimiento.set(dias[dias.length - 1] ?? this.lunes());
      }
      await this.cargarCumplimiento();
    } catch {
      this.avisar('⚠️ No pude conectar con Jarvis.');
    } finally {
      this.cargando.set(false);
    }
  }

  /** Días de la semana mostrada que ya pasaron (o son hoy): se pueden marcar */
  diasCumplimiento(): string[] {
    const hoy = this.iso(new Date());
    const res: string[] = [];
    const d = new Date(this.lunes() + 'T12:00:00');
    for (let i = 0; i < 7; i++) {
      const x = this.iso(d);
      if (x <= hoy) res.push(x);
      d.setDate(d.getDate() + 1);
    }
    return res;
  }

  async cargarCumplimiento() {
    try {
      const h = await firstValueFrom(
        this.http.get<{ checklist: Checklist }>(
          `${this.api}/plan/hoy?fecha=${this.diaCumplimiento()}`,
        ),
      );
      this.checklist.set(h.checklist);
    } catch {
      this.checklist.set(null);
    }
  }

  async elegirDia(fecha: string) {
    this.diaCumplimiento.set(fecha);
    await this.cargarCumplimiento();
  }

  /** «13:30» → «1:30 p. m.» */
  h12(hhmm: string | null | undefined): string {
    if (!hhmm || !/^\d{1,2}:\d{2}$/.test(hhmm)) return hhmm ?? '';
    const [h, m] = hhmm.split(':').map(Number);
    if (h === 12 && m === 0) return '12:00 m.';
    return `${h % 12 || 12}:${String(m).padStart(2, '0')} ${h < 12 ? 'a. m.' : 'p. m.'}`;
  }

  cambiarSemana(delta: number) {
    const d = new Date(this.lunes() + 'T12:00:00');
    d.setDate(d.getDate() + 7 * delta);
    this.lunes.set(this.iso(d));
    this.cargar();
  }

  async verificar(item: ItemCheck, valor: 'si' | 'parcial' | 'no') {
    const r = await firstValueFrom(
      this.http.post<Checklist>(`${this.api}/plan/verificar`, {
        id: item.id,
        valor,
      }),
    );
    await this.cargarCumplimiento();
    if (r.cierre) this.avisar(r.cierre);
    const res = await firstValueFrom(
      this.http.get<Resumen>(`${this.api}/plan/semana?lunes=${this.lunes()}`),
    );
    this.resumen.set(res);
  }

  async armar() {
    this.armando.set(true);
    try {
      const r = await firstValueFrom(
        this.http.post<{ texto: string }>(`${this.api}/plan/armar`, {}),
      );
      this.avisar('🗓️ Horario rehecho con sus reuniones actuales.');
      await this.cargar();
      return r;
    } finally {
      this.armando.set(false);
    }
  }

  async agregarPeriodo() {
    if (!this.nuevoPeriodo.desde || !this.nuevoPeriodo.hasta) return;
    const r = await firstValueFrom(
      this.http.post<{ texto: string }>(
        `${this.api}/plan/periodos`,
        this.nuevoPeriodo,
      ),
    );
    this.avisar(r.texto);
    this.nuevoPeriodo = { desde: '', hasta: '', tipo: 'vacaciones', nota: '' };
    await this.cargar();
  }

  async quitarPeriodo(p: Periodo) {
    await firstValueFrom(
      this.http.delete(`${this.api}/plan/periodos/${p.desde}`),
    );
    await this.cargar();
  }

  private avisar(texto: string) {
    this.mensaje.set(texto);
    setTimeout(() => this.mensaje.set(''), 6000);
  }

  // ── Ayudas para la plantilla (sin funciones flecha en el HTML) ──
  icono(estado: string | null): string {
    switch (estado) {
      case 'si':
        return '✅';
      case 'parcial':
        return '🟡';
      case 'no':
        return '❌';
      case 'sin':
        return '⬜';
      case 'pendiente':
        return '·';
      default:
        return '';
    }
  }

  claseCelda(estado: string | null): string {
    return estado ? `celda ${estado}` : 'celda vacia';
  }

  clasePct(pct: number): string {
    return pct >= 85 ? 'alto' : pct >= 50 ? 'medio' : 'bajo';
  }

  fechaCorta(iso: string): string {
    const d = new Date(iso + 'T12:00:00');
    return `${this.dias[(d.getDay() + 6) % 7]} ${d.getDate()}`;
  }

  rango(): string {
    const r = this.resumen();
    if (!r) return '';
    return `${r.lunes.slice(8)}/${r.lunes.slice(5, 7)} – ${r.domingo.slice(8)}/${r.domingo.slice(5, 7)}`;
  }

  diferencia(meta: string, real: string | null): string {
    if (!real) return 'sin registro';
    const a = +meta.slice(0, 2) * 60 + +meta.slice(3);
    const b = +real.slice(0, 2) * 60 + +real.slice(3);
    const d = b - a;
    return d <= 0 ? 'a tiempo' : `+${d} min`;
  }

  claseDespertar(meta: string, real: string | null): string {
    if (!real) return 'sin';
    const d =
      +real.slice(0, 2) * 60 +
      +real.slice(3) -
      (+meta.slice(0, 2) * 60 + +meta.slice(3));
    return d <= 15 ? 'ok' : d <= 60 ? 'medio' : 'tarde';
  }

  nivelesLista(): { k: string; v: string }[] {
    const n = this.resumen()?.niveles ?? {};
    const nombres: Record<string, string> = {
      despertar: 'Despertar',
      ingles: 'Inglés (min/día)',
      datacamp: 'DataCamp (h/sem)',
      versatil: `${this.resumen()?.tema ?? 'Aprendizaje'} (h/sem)`,
      trote: 'Trote (veces)',
      libro: 'Libro (min)',
    };
    return Object.keys(nombres).map((k) => ({
      k: nombres[k],
      v: String(n[k] ?? '—'),
    }));
  }

  esAhora(b: Bloque): boolean {
    return b.estado === 'iniciado';
  }
}
