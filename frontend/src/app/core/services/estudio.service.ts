import { Injectable } from '@angular/core';

/** Fase ESTUDIO: franjas, guía de microbloques, rutas y avance (API /estudio/…). */

export interface Paso {
  codigo: string;
  nombre: string;
  min: number;
  instruccion: string;
  inicio?: string;
  fin?: string;
  estado?: 'hecho' | 'actual' | 'pendiente';
}

export interface Guia {
  tipo: 'conceptos' | 'codigo' | 'trabajo_ia' | 'cierre';
  nombre: string;
  emoji: string;
  nivel: string;
  pasos: Paso[];
  actual: number | null;
  segundos_restantes: number;
  terminado: boolean;
}

export interface Franja {
  id: number;
  fecha: string;
  hora: string;
  duracion: number;
  titulo: string;
  emoji: string;
  estado: string;
  clave: string;
  franja_tipo: '' | 'trabajo' | 'estudio' | 'descanso';
  pre_almuerzo?: boolean;
  ruta_id: number | null;
  descripcion: string;
  proyecto: string;
  nivel_ia?: string;
}

export interface BloqueEstudio {
  id: number;
  orden: number;
  fase: string;
  grupo: string;
  modulo: string;
  bloque: string;
  fuente: string;
  requiere_pago: number;
  horas: number;
  sesiones: number;
  estado: 'pendiente' | 'en_curso' | 'hecho' | 'archivado';
  cubierto: number;
  avance: string;
  url: string;
  recursos: string;
  estado_csv: string;
}

export interface Ahora {
  franja: Franja | null;
  en_curso?: boolean;
  guia?: Guia;
  capitulo?: BloqueEstudio | null;
  items?: { id: number; modulo: string; bloque: string; min: number; sesion?: number; de?: number; hecho: boolean; avance: string }[];
  texto: string;
}

export interface Fuente {
  id: number;
  fuente: string;
  requiere_pago: number;
  estado: 'activa' | 'en_espera' | 'vencida';
  activa_hasta: string | null;
}

export interface Ruta {
  id: number;
  nombre: string;
  papel: string;
  color: string;
  bloques: number;
  hechos: number;
  horas_total: number;
  horas_hechas: number;
  avance_pct: number;
  fuentes: Fuente[];
  siguiente: BloqueEstudio | null;
}

export interface Modulo {
  modulo: string;
  grupo: string;
  fuente: string;
  bloques: BloqueEstudio[];
  horas: number;
  hechas: number;
}

export interface Fase {
  fase: string;
  modulos: Modulo[];
  horas: number;
  hechas: number;
}

export interface Arbol extends Ruta {
  fases: Fase[];
}

export interface Estimado {
  ruta_id: number;
  ruta: string;
  avance_pct: number;
  horas_restantes: number;
  ritmo: number;
  ritmo_tipo: 'real' | 'planeado';
  semanas: number | null;
  eta: string | null;
}

export interface Concepto { id: number; concepto: string; estado: string; }
export interface Refuerzo { id: number; tema: string; estado: string; }

@Injectable({ providedIn: 'root' })
export class EstudioService {
  /** conexion.ts reescribe «…:8000» a la API correcta y agrega el token */
  readonly api = `${location.protocol}//${location.hostname}:8000/estudio`;

  private async pedir<T>(ruta: string, metodo = 'GET', cuerpo?: unknown): Promise<T> {
    const r = await fetch(`${this.api}${ruta}`, {
      method: metodo,
      headers: cuerpo !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: cuerpo !== undefined ? JSON.stringify(cuerpo) : undefined,
    });
    if (!r.ok) {
      let detalle = `Error ${r.status}`;
      try { detalle = (await r.json()).detail || detalle; } catch { /* sin cuerpo */ }
      throw new Error(detalle);
    }
    return r.json() as Promise<T>;
  }

  // ── Ahora y franjas ──
  ahora() { return this.pedir<Ahora>('/ahora'); }
  franjas(fecha?: string) {
    return this.pedir<{ fecha: string; franjas: Franja[]; meta_semanal: number; intensidad: string; descansos_restantes: number }>(
      '/franjas' + (fecha ? `?fecha=${fecha}` : ''));
  }
  cambiarFranja(id: number, tipo: 'trabajo' | 'estudio' | 'descanso', ruta?: string, proyecto?: string) {
    return this.pedir<{ texto: string }>(`/franjas/${id}`, 'POST', { tipo, ruta: ruta || null, proyecto: proyecto || null });
  }
  siguientePaso(id: number) { return this.pedir<{ texto: string }>(`/franjas/${id}/siguiente`, 'POST'); }
  nivel(id: number, nivel: 'A' | 'B' | 'C') { return this.pedir<{ texto: string }>(`/franjas/${id}/nivel`, 'POST', { nivel }); }
  termine(id: number, unidad = 'capitulo') {
    return this.pedir<{ texto: string }>(`/franjas/${id}/termine`, 'POST', { unidad, n: 1 });
  }
  avance(id: number, texto: string) { return this.pedir<{ texto: string }>(`/franjas/${id}/avance`, 'POST', { texto }); }
  terminarFranja(id: number) { return this.pedir<{ texto: string }>(`/franjas/${id}/terminar`, 'POST'); }

  // ── Rutas ──
  rutas() { return this.pedir<{ rutas: Ruta[] }>('/rutas'); }
  arbol(id: number) { return this.pedir<Arbol>(`/rutas/${id}`); }
  marcarBloque(id: number, estado: 'hecho' | 'en_curso' | 'pendiente', avance = '') {
    return this.pedir<BloqueEstudio>(`/bloques/${id}`, 'POST', { estado, avance });
  }
  fuente(fuente: string, accion: 'activar' | 'pausar', meses?: number) {
    return this.pedir<{ texto: string }>('/fuentes', 'POST', { fuente, accion, meses: meses || null });
  }
  importar(texto: string, ruta: string | null, aplicar: boolean) {
    return this.pedir<{ texto: string }>('/importar', 'POST', { texto, ruta, aplicar });
  }
  estimados() { return this.pedir<{ rutas: Estimado[]; texto: string }>('/estimados'); }
  intensidad(nivel: string) { return this.pedir<{ texto: string }>('/intensidad', 'POST', { nivel }); }

  // ── Proyectos, conceptos, refuerzos y bitácora ──
  proyectos() { return this.pedir<{ proyectos: string[] }>('/proyectos'); }
  nuevoProyecto(texto: string) { return this.pedir<{ texto: string; proyectos: string[] }>('/proyectos', 'POST', { texto }); }
  conceptos() { return this.pedir<{ pendientes: Concepto[] }>('/conceptos'); }
  nuevoConcepto(texto: string) { return this.pedir<{ texto: string }>('/conceptos', 'POST', { texto }); }
  conceptoResuelto(id: number) { return this.pedir<{ texto: string }>(`/conceptos/${id}/resuelto`, 'POST'); }
  refuerzos() { return this.pedir<{ refuerzos: Refuerzo[] }>('/refuerzos'); }
  refuerzoHecho(id: number) { return this.pedir<{ texto: string }>(`/refuerzos/${id}/hecho`, 'POST'); }
  bitacora() { return this.pedir<{ texto: string }>('/bitacora'); }
  nota(texto: string) { return this.pedir<{ texto: string }>('/bitacora', 'POST', { texto }); }
}
