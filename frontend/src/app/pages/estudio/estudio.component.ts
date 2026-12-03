import { Component, OnInit, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { AhoraCardComponent } from '../../shared/components/ahora-card/ahora-card.component';
import {
  Arbol,
  BloqueEstudio,
  Concepto,
  Estimado,
  EstudioService,
  Franja,
  Refuerzo,
  Ruta,
} from '../../core/services/estudio.service';

/** Página «Plan de estudio» (Fase ESTUDIO, etapa 7). */
@Component({
  selector: 'app-estudio',
  standalone: true,
  imports: [CommonModule, FormsModule, AhoraCardComponent],
  templateUrl: './estudio.component.html',
  styleUrls: ['./estudio.component.scss'],
})
export class EstudioComponent implements OnInit {
  cargando = signal(true);
  mensaje = signal('');

  franjas = signal<Franja[]>([]);
  intensidad = signal('intenso');
  meta = signal(13);
  descansos = signal(2);
  rutas = signal<Ruta[]>([]);
  estimados = signal<Estimado[]>([]);
  arboles = signal<Record<number, Arbol>>({});
  abiertas = signal<Set<number>>(new Set());
  modulosAbiertos = signal<Set<string>>(new Set());
  soloPendientes = signal(true);
  proyectos = signal<string[]>([]);
  conceptos = signal<Concepto[]>([]);
  refuerzos = signal<Refuerzo[]>([]);
  bitacora = signal('');

  // formularios
  mesesCoursera = 2;
  nuevoProyecto = '';
  nuevoConcepto = '';
  nuevaNota = '';
  csvTexto = '';
  csvNombre = '';
  csvRuta = '';
  csvVista = signal('');

  readonly niveles = [
    { id: 'normal', nombre: 'Normal', franjas: 8 },
    { id: 'intenso', nombre: 'Intenso', franjas: 13 },
    { id: 'maximo', nombre: 'Máximo', franjas: 17 },
  ];

  constructor(private est: EstudioService) {}

  franjasEstudio = computed(
    () => this.franjas().filter((f) => f.franja_tipo === 'estudio').length,
  );

  async ngOnInit() {
    await this.cargarTodo();
    this.cargando.set(false);
  }

  async cargarTodo() {
    await Promise.all([
      this.cargarFranjas(),
      this.cargarRutas(),
      this.cargarListas(),
    ]);
  }

  async cargarFranjas() {
    try {
      const r = await this.est.franjas();
      this.franjas.set(r.franjas);
      this.intensidad.set(r.intensidad);
      this.meta.set(r.meta_semanal);
      this.descansos.set(r.descansos_restantes ?? 0);
    } catch (e) {
      this.avisar('⚠️ ' + (e as Error).message);
    }
  }

  async cargarRutas() {
    try {
      const [r, e] = await Promise.all([
        this.est.rutas(),
        this.est.estimados(),
      ]);
      this.rutas.set(r.rutas);
      this.estimados.set(e.rutas);
      for (const id of this.abiertas()) await this.cargarArbol(id);
    } catch (e) {
      this.avisar('⚠️ ' + (e as Error).message);
    }
  }

  async cargarListas() {
    try {
      const [p, c, rf, b] = await Promise.all([
        this.est.proyectos(),
        this.est.conceptos(),
        this.est.refuerzos(),
        this.est.bitacora(),
      ]);
      this.proyectos.set(p.proyectos);
      this.conceptos.set(c.pendientes);
      this.refuerzos.set(rf.refuerzos);
      this.bitacora.set(b.texto);
    } catch {
      /* opcional */
    }
  }

  async cargarArbol(id: number) {
    const a = await this.est.arbol(id);
    this.arboles.update((x) => ({ ...x, [id]: a }));
  }

  estimado(id: number) {
    return this.estimados().find((e) => e.ruta_id === id);
  }

  async alternarRuta(id: number) {
    const s = new Set(this.abiertas());
    if (s.has(id)) s.delete(id);
    else {
      s.add(id);
      if (!this.arboles()[id]) await this.cargarArbol(id);
    }
    this.abiertas.set(s);
  }

  claveModulo(ruta: number, fase: string, modulo: string) {
    return `${ruta}|${fase}|${modulo}`;
  }

  alternarModulo(k: string) {
    const s = new Set(this.modulosAbiertos());
    s.has(k) ? s.delete(k) : s.add(k);
    this.modulosAbiertos.set(s);
  }

  visibles(bloques: BloqueEstudio[]) {
    return this.soloPendientes()
      ? bloques.filter((b) => b.estado !== 'hecho')
      : bloques;
  }

  pct(hechas: number, total: number) {
    return total ? Math.round((100 * hechas) / total) : 0;
  }

  // ── Acciones ──
  private async hacer(
    fn: () => Promise<{ texto?: string } | unknown>,
    recargar: () => Promise<void> = () => this.cargarTodo(),
  ) {
    try {
      const r = (await fn()) as { texto?: string };
      if (r?.texto) this.avisar(r.texto);
      await recargar();
    } catch (e) {
      this.avisar('⚠️ ' + (e as Error).message);
    }
  }

  cambiarFranja(
    f: Franja,
    tipo: 'trabajo' | 'estudio' | 'descanso',
    ruta?: string,
    proyecto?: string,
  ) {
    this.hacer(() => this.est.cambiarFranja(f.id, tipo, ruta, proyecto));
  }

  rutaDeFranja(f: Franja) {
    return this.rutas().find((r) => r.id === f.ruta_id)?.nombre || '';
  }

  ponerIntensidad(n: string) {
    this.hacer(() => this.est.intensidad(n));
  }

  marcar(b: BloqueEstudio, estado: 'hecho' | 'en_curso' | 'pendiente') {
    this.hacer(
      async () => {
        await this.est.marcarBloque(b.id, estado);
        return {
          texto:
            estado === 'hecho'
              ? `✅ Hecho: ${b.bloque}`
              : estado === 'pendiente'
                ? `↩️ ${b.bloque} vuelve a pendiente`
                : `▶️ En curso: ${b.bloque}`,
        };
      },
      async () => {
        await Promise.all([
          this.cargarRutas(),
          this.cargarFranjas(),
          this.cargarListas(),
        ]);
      },
    );
  }

  activarFuente(fuente: string) {
    this.hacer(() => this.est.fuente(fuente, 'activar', this.mesesCoursera));
  }
  pausarFuente(fuente: string) {
    this.hacer(() => this.est.fuente(fuente, 'pausar'));
  }

  agregarProyecto() {
    const t = this.nuevoProyecto.trim();
    if (!t) return;
    this.nuevoProyecto = '';
    this.hacer(
      () => this.est.nuevoProyecto(t),
      () => this.cargarListas(),
    );
  }

  agregarConcepto() {
    const t = this.nuevoConcepto.trim();
    if (!t) return;
    this.nuevoConcepto = '';
    this.hacer(
      () => this.est.nuevoConcepto(t),
      () => this.cargarListas(),
    );
  }
  resolverConcepto(c: Concepto) {
    this.hacer(
      () => this.est.conceptoResuelto(c.id),
      () => this.cargarListas(),
    );
  }
  reforzado(r: Refuerzo) {
    this.hacer(
      () => this.est.refuerzoHecho(r.id),
      () => this.cargarListas(),
    );
  }

  agregarNota() {
    const t = this.nuevaNota.trim();
    if (!t) return;
    this.nuevaNota = '';
    this.hacer(
      () => this.est.nota(t),
      () => this.cargarListas(),
    );
  }

  // ── CSV ──
  async leerCsv(ev: Event) {
    const archivo = (ev.target as HTMLInputElement).files?.[0];
    if (!archivo) return;
    this.csvNombre = archivo.name;
    this.csvTexto = await archivo.text();
    await this.vistaPrevia();
  }

  async vistaPrevia() {
    if (!this.csvTexto) return;
    try {
      const r = await this.est.importar(
        this.csvTexto,
        this.csvRuta.trim() || null,
        false,
      );
      this.csvVista.set(r.texto);
    } catch (e) {
      this.csvVista.set('⚠️ ' + (e as Error).message);
    }
  }

  aplicarCsv() {
    if (!this.csvTexto) return;
    this.hacer(async () => {
      const r = await this.est.importar(
        this.csvTexto,
        this.csvRuta.trim() || null,
        true,
      );
      this.csvTexto = '';
      this.csvNombre = '';
      this.csvVista.set('');
      return r;
    });
  }

  cancelarCsv() {
    this.csvTexto = '';
    this.csvNombre = '';
    this.csvVista.set('');
  }

  // ── Utilidades ──
  avisar(t: string) {
    this.mensaje.set(t);
    setTimeout(() => this.mensaje() === t && this.mensaje.set(''), 8000);
  }

  h12(hhmm: string): string {
    const [h, m] = hhmm.split(':').map(Number);
    if (h === 12 && m === 0) return '12:00 m.';
    return `${((h + 11) % 12) + 1}:${String(m).padStart(2, '0')} ${h < 12 ? 'a. m.' : 'p. m.'}`;
  }

  fecha(iso: string | null): string {
    if (!iso) return '—';
    const [a, m, d] = iso.split('-').map(Number);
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
    return `${d} ${meses[m - 1]} ${a}`;
  }

  estadoIcono(b: BloqueEstudio) {
    return b.estado === 'hecho'
      ? b.cubierto
        ? '↪'
        : '✓'
      : b.estado === 'en_curso'
        ? '▶'
        : '○';
  }

  primeraUrl(u: string) {
    return (u || '').split(';')[0].trim();
  }

  esPago(r: Ruta) {
    return r.fuentes.filter((f) => f.requiere_pago);
  }
}
