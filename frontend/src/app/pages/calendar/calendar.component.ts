import { Component, OnInit, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { HttpClient } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';

interface CalEvent {
  titulo: string;
  hora: string;
  descripcion: string;
  todo_el_dia: boolean;
}

@Component({
  selector: 'app-calendar',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './calendar.component.html',
  styleUrl: './calendar.component.scss',
})
export class CalendarComponent implements OnInit {
  private api = 'http://localhost:8000';

  eventos = signal<CalEvent[]>([]);
  texto = signal('');
  fecha = signal(new Date().toISOString().split('T')[0]);
  loading = signal(false);
  showForm = signal(false);

  newEvent = {
    titulo: '',
    fecha: '',
    hora: '',
    descripcion: '',
    duracion_min: 60,
  };

  constructor(private http: HttpClient) {}

  ngOnInit() {
    this.loadToday();
  }

  async loadToday() {
    this.loading.set(true);
    try {
      const r = await firstValueFrom(
        this.http.get<any>(`${this.api}/calendar/today`),
      );
      this.eventos.set(r.eventos);
      this.texto.set(r.texto);
      this.fecha.set(r.fecha);
    } finally {
      this.loading.set(false);
    }
  }

  async loadDate(f: string) {
    this.loading.set(true);
    try {
      const r = await firstValueFrom(
        this.http.get<any>(`${this.api}/calendar/date/${f}`),
      );
      this.eventos.set(r.eventos);
      this.texto.set(r.texto);
      this.fecha.set(r.fecha);
    } finally {
      this.loading.set(false);
    }
  }

  async create() {
    if (!this.newEvent.titulo || !this.newEvent.fecha) return;
    await firstValueFrom(
      this.http.post(`${this.api}/calendar/event`, {
        ...this.newEvent,
        hora: this.newEvent.hora || null,
      }),
    );
    this.showForm.set(false);
    this.newEvent = {
      titulo: '',
      fecha: '',
      hora: '',
      descripcion: '',
      duracion_min: 60,
    };
    await this.loadDate(this.fecha());
  }

  get fechaDisplay() {
    const d = new Date(this.fecha() + 'T12:00:00');
    return d.toLocaleDateString('es-CO', {
      weekday: 'long',
      year: 'numeric',
      month: 'long',
      day: 'numeric',
    });
  }
  toggleForm() {
    this.showForm.update((v) => !v);
  }
}
