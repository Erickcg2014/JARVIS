import { Component, OnInit, signal, computed } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { HttpClient } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';

interface Progreso {
  objetivo_id: number;
  nombre: string;
  tipo: 'veces' | 'horas' | 'diario';
  hecho: number;
  meta: number;
  pct: number;
  estado: 'cumplido' | 'al_dia' | 'atrasado' | 'en_riesgo';
  texto: string;
  pendiente_hoy?: boolean;
  superado?: boolean;
  extra?: number;
}

interface Objetivo {
  id: number;
  nombre: string;
  tipo: 'veces' | 'horas' | 'diario';
  meta: number;
  categoria: string;
  dias: number[];
  progreso: Progreso;
  racha_semanas: number;
}

interface BloqueDia {
  id: number;
  titulo: string;
  hora: string;
  hora_plan: string;
  duracion: number;
  estado: string;
}

interface Prioridad {
  objetivo_id: number;
  sugerencia: string;
  estado: string;
}

@Component({
  selector: 'app-objetivos',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './objetivos.component.html',
  styleUrls: ['./objetivos.component.scss'],
})
export class ObjetivosComponent implements OnInit {
  private api = `${location.protocol}//${location.hostname}:8000`;

  objetivos = signal<Objetivo[]>([]);
  bloques = signal<BloqueDia[]>([]);
  prioridades = signal<Prioridad[]>([]);
  semana = signal('');
  loading = signal(true);
  showForm = signal(false);
  mensaje = signal<string | null>(null);

  nuevo = {
    nombre: '',
    tipo: 'veces' as 'veces' | 'horas' | 'diario',
    meta: 3,
    categoria: 'otro',
  };
  nuevoBloque = {
    titulo: '',
    hora: '08:00',
    duracion: 60,
    objetivo_id: null as number | null,
  };
  showBloque = signal(false);

  cumplidos = computed(
    () =>
      this.objetivos().filter((o) => o.progreso.estado === 'cumplido').length,
  );
  superados = computed(
    () => this.objetivos().filter((o) => o.progreso.superado).length,
  );
  pctGlobal = computed(() => {
    const os = this.objetivos();
    // Para el promedio cada objetivo cuenta hasta 100 %; lo superado se celebra aparte
    return os.length
      ? Math.round(
          os.reduce((s, o) => s + Math.min(100, o.progreso.pct), 0) / os.length,
        )
      : 0;
  });

  anchoBarra(o: Objetivo): number {
    return Math.min(100, o.progreso.pct);
  }

  claseObjetivo(o: Objetivo): string {
    return (
      'obj card e-' +
      o.progreso.estado +
      (o.progreso.superado ? ' superado' : '')
    );
  }

  readonly estadoTxt: Record<string, string> = {
    cumplido: 'Cumplido',
    al_dia: 'Al día',
    atrasado: 'Atrasado',
    en_riesgo: 'En riesgo',
  };
  readonly bloqueIcono: Record<string, string> = {
    pendiente: '⏳',
    pospuesto: '⏰',
    reprogramado: '🔄',
    iniciado: '▶️',
    hecho: '✅',
    parcial: '🟡',
    reemplazado: '↔️',
    omitido: '✖️',
  };

  constructor(private http: HttpClient) {}

  async ngOnInit() {
    await this.load();
  }

  async load() {
    this.loading.set(true);
    try {
      const [obj, hor] = await Promise.all([
        firstValueFrom(this.http.get<any>(`${this.api}/objetivos/`)),
        firstValueFrom(this.http.get<any>(`${this.api}/horario/`)),
      ]);
      const orden: Record<string, number> = {
        en_riesgo: 0,
        atrasado: 1,
        al_dia: 2,
        cumplido: 3,
      };
      this.objetivos.set(
        [...obj.objetivos].sort(
          (a: Objetivo, b: Objetivo) =>
            orden[a.progreso.estado] - orden[b.progreso.estado] ||
            b.progreso.pct - a.progreso.pct,
        ),
      );
      this.prioridades.set(obj.prioridades_hoy ?? []);
      this.semana.set(`${this.fmt(obj.desde)} – ${this.fmt(obj.hasta)}`);
      this.bloques.set(hor.hoy ?? []);
    } finally {
      this.loading.set(false);
    }
  }

  private fmt(iso: string) {
    const [, m, d] = iso.split('-');
    const meses = [
      'ene',
      'feb',
      'mar',
      'abr',
      'may',
      'jun',
      'jul',
      'ago',
      'sep',
      'oct',
      'nov',
      'dic',
    ];
    return `${+d} ${meses[+m - 1]}`;
  }

  private flash(texto: string) {
    this.mensaje.set(texto);
    setTimeout(() => this.mensaje.set(null), 3500);
  }

  // ── Registro rápido ───────────────────────────────────────
  async registrar(o: Objetivo, cantidad?: number) {
    const r = await firstValueFrom(
      this.http.post<any>(`${this.api}/objetivos/${o.id}/registrar`, {
        cantidad: cantidad ?? null,
      }),
    );
    this.flash(`✅ ${r.objetivo}: ${r.progreso.texto}`);
    await this.load();
  }

  async deshacer(o: Objetivo) {
    await firstValueFrom(
      this.http.post(`${this.api}/objetivos/${o.id}/deshacer`, {}),
    );
    this.flash(`↩️ Se quitó el último registro de ${o.nombre}`);
    await this.load();
  }

  async empezar(objetivoId: number) {
    const r = await firstValueFrom(
      this.http.post<any>(
        `${this.api}/objetivos/${objetivoId}/empezar?origen=pc`,
        {},
      ),
    );
    this.flash(r.respuesta);
  }

  toggleForm() {
    this.showForm.update((v) => !v);
  }
  toggleBloque() {
    this.showBloque.update((v) => !v);
  }

  // ── Crear / quitar ────────────────────────────────────────
  async crear() {
    if (!this.nuevo.nombre.trim() || this.nuevo.meta <= 0) return;
    await firstValueFrom(this.http.post(`${this.api}/objetivos/`, this.nuevo));
    this.nuevo = { nombre: '', tipo: 'veces', meta: 3, categoria: 'otro' };
    this.showForm.set(false);
    await this.load();
  }

  async quitar(o: Objetivo) {
    if (
      !confirm(`¿Quitar el objetivo «${o.nombre}»? Su historial se conserva.`)
    )
      return;
    await firstValueFrom(this.http.delete(`${this.api}/objetivos/${o.id}`));
    await this.load();
  }

  async crearBloque() {
    if (!this.nuevoBloque.titulo.trim()) return;
    await firstValueFrom(
      this.http.post(`${this.api}/horario/`, {
        titulo: this.nuevoBloque.titulo,
        hora: this.nuevoBloque.hora,
        duracion: this.nuevoBloque.duracion,
        objetivo_id: this.nuevoBloque.objetivo_id,
      }),
    );
    this.nuevoBloque = {
      titulo: '',
      hora: '08:00',
      duracion: 60,
      objetivo_id: null,
    };
    this.showBloque.set(false);
    await this.load();
  }

  async accionBloque(b: BloqueDia, accion: string) {
    const r = await firstValueFrom(
      this.http.post<any>(`${this.api}/horario/dia/${b.id}/accion`, {
        accion,
        origen: 'pc',
      }),
    );
    this.flash(r.respuesta);
    await this.load();
  }

  unidad(o: Objetivo): string {
    if (o.tipo === 'diario') return `${o.meta} min cada día`;
    if (o.tipo === 'horas') return `${o.meta} h por semana`;
    return `${o.meta} ${o.meta === 1 ? 'vez' : 'veces'} por semana`;
  }

  activo(b: BloqueDia): boolean {
    return ['pendiente', 'pospuesto', 'reprogramado'].includes(b.estado);
  }
}
