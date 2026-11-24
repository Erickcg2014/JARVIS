import { Component, OnInit, signal, computed } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { HttpClient } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';

interface Lectura {
  id: string;
  tema: string;
  tema_nombre: string;
  tema_icono: string;
  titulo: string;
  referencia: string;
  referencia_larga: string;
  clave: string[];
  idea: string;
  url: string | null;
  favorita: boolean;
  fecha?: string;
  leida?: boolean;
}

interface Hoy {
  fecha: string;
  lectura: Lectura;
  motivo: string;
  reflexion: string;
  evangelio: { texto: string; url: string | null } | null;
  leida: boolean;
}

interface Tema {
  nombre: string;
  icono: string;
}

@Component({
  selector: 'app-readings',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './readings.component.html',
  styleUrls: ['./readings.component.scss'],
})
export class ReadingsComponent implements OnInit {
  private api = `${location.protocol}//${location.hostname}:8000`;

  hoy = signal<Hoy | null>(null);
  cargando = signal(true);
  temas = signal<Record<string, Tema>>({});
  catalogo = signal<Lectura[]>([]);
  temaActivo = signal<string>('tentacion');
  historial = signal<Lectura[]>([]);
  favoritas = signal<Lectura[]>([]);
  sugerida = signal<Lectura | null>(null);
  situacion = '';
  mensaje = signal<string | null>(null);

  readonly atajos = [
    'ira',
    'ansiedad',
    'tristeza',
    'miedo',
    'pereza',
    'procrastinar',
    'tentación',
    'perdonar',
    'gratitud',
    'humildad',
  ];

  temaKeys = computed(() => Object.keys(this.temas()));
  delTema = computed(() =>
    this.catalogo().filter((l) => l.tema === this.temaActivo()),
  );

  constructor(private http: HttpClient) {}

  async ngOnInit() {
    await Promise.all([
      this.cargarHoy(),
      this.cargarCatalogo(),
      this.cargarHistorial(),
    ]);
  }

  async cargarHoy() {
    this.cargando.set(true);
    try {
      this.hoy.set(
        await firstValueFrom(this.http.get<Hoy>(`${this.api}/crecimiento/hoy`)),
      );
    } finally {
      this.cargando.set(false);
    }
  }

  async cargarCatalogo() {
    const r = await firstValueFrom(
      this.http.get<any>(`${this.api}/crecimiento/catalogo`),
    );
    this.temas.set(r.temas);
    this.catalogo.set(r.lecturas);
  }

  async cargarHistorial() {
    const r = await firstValueFrom(
      this.http.get<any>(`${this.api}/crecimiento/historial?dias=30`),
    );
    this.historial.set(r.historial);
    this.favoritas.set(r.favoritas);
  }

  private flash(t: string) {
    this.mensaje.set(t);
    setTimeout(() => this.mensaje.set(null), 3500);
  }

  async marcarLeida() {
    const r = await firstValueFrom(
      this.http.post<any>(`${this.api}/crecimiento/hoy/leida`, {}),
    );
    this.flash(r.respuesta);
    await this.cargarHoy();
    await this.cargarHistorial();
  }

  async favorita(l?: Lectura) {
    const q = l ? `?lectura_id=${l.id}` : '';
    const r = await firstValueFrom(
      this.http.post<any>(`${this.api}/crecimiento/favorita${q}`, {}),
    );
    this.flash(r.respuesta);
    await Promise.all([
      this.cargarHoy(),
      this.cargarCatalogo(),
      this.cargarHistorial(),
    ]);
  }

  async otra() {
    this.cargando.set(true);
    try {
      this.hoy.set(
        await firstValueFrom(
          this.http.post<Hoy>(`${this.api}/crecimiento/hoy/otra`, {}),
        ),
      );
    } finally {
      this.cargando.set(false);
    }
  }

  async sugerir(texto?: string) {
    const s = (texto ?? this.situacion).trim();
    if (!s) return;
    this.situacion = s;
    this.sugerida.set(
      await firstValueFrom(
        this.http.get<Lectura>(
          `${this.api}/crecimiento/sugerir?situacion=${encodeURIComponent(s)}`,
        ),
      ),
    );
  }

  elegirTema(t: string) {
    this.temaActivo.set(t);
  }

  fechaCorta(iso?: string) {
    if (!iso) return '';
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
}
