import { Component, OnInit, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { HttpClient } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';

interface Task {
  id: number;
  titulo: string;
  descripcion: string;
  estado: 'pendiente' | 'en_progreso' | 'hecho';
  prioridad: 'alta' | 'media' | 'baja';
  fecha_limite: string | null;
}

@Component({
  selector: 'app-tasks',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './tasks.component.html',
  styleUrl: './tasks.component.scss',
})
export class TasksComponent implements OnInit {
  private api = 'http://localhost:8000';

  tasks = signal<Task[]>([]);
  loading = signal(false);
  showing = signal<'pendiente' | 'en_progreso' | 'hecho' | 'all'>('all');

  newTask = {
    titulo: '',
    descripcion: '',
    prioridad: 'media',
    fecha_limite: '',
  };
  showForm = signal(false);

  constructor(private http: HttpClient) {}

  ngOnInit() {
    this.load();
  }

  async load() {
    this.loading.set(true);
    try {
      const data = await firstValueFrom(
        this.http.get<Task[]>(`${this.api}/tasks/`),
      );
      this.tasks.set(data);
    } finally {
      this.loading.set(false);
    }
  }

  get filtered() {
    const f = this.showing();
    return f === 'all'
      ? this.tasks()
      : this.tasks().filter((t) => t.estado === f);
  }

  get counts() {
    const t = this.tasks();
    return {
      all: t.length,
      pendiente: t.filter((x) => x.estado === 'pendiente').length,
      en_progreso: t.filter((x) => x.estado === 'en_progreso').length,
      hecho: t.filter((x) => x.estado === 'hecho').length,
    };
  }

  async create() {
    if (!this.newTask.titulo.trim()) return;
    await firstValueFrom(this.http.post(`${this.api}/tasks/`, this.newTask));
    this.newTask = {
      titulo: '',
      descripcion: '',
      prioridad: 'media',
      fecha_limite: '',
    };
    this.showForm.set(false);
    await this.load();
  }

  async updateEstado(id: number, estado: string) {
    await firstValueFrom(
      this.http.patch(`${this.api}/tasks/${id}/estado?estado=${estado}`, {}),
    );
    await this.load();
  }

  async delete(id: number) {
    await firstValueFrom(this.http.delete(`${this.api}/tasks/${id}`));
    await this.load();
  }

  prioridadClass(p: string) {
    return { alta: 'prio-high', media: 'prio-med', baja: 'prio-low' }[p] ?? '';
  }

  toggleForm() {
    this.showForm.update((v) => !v);
  }
}
