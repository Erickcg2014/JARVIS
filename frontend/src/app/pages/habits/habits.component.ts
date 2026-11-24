import { Component, OnInit, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { HttpClient } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';

interface Habit {
  id: number;
  nombre: string;
  racha: number;
  ultimo_registro: string | null;
}

@Component({
  selector: 'app-habits',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './habits.component.html',
  styleUrl: './habits.component.scss',
})
export class HabitsComponent implements OnInit {
  private api = 'http://localhost:8000';

  habits = signal<Habit[]>([]);
  loading = signal(false);
  newName = '';

  constructor(private http: HttpClient) {}

  ngOnInit() {
    this.load();
  }

  async load() {
    this.loading.set(true);
    try {
      const data = await firstValueFrom(
        this.http.get<Habit[]>(`${this.api}/habits/`),
      );
      this.habits.set(data);
    } finally {
      this.loading.set(false);
    }
  }

  async create() {
    if (!this.newName.trim()) return;
    await firstValueFrom(
      this.http.post(`${this.api}/habits/`, { nombre: this.newName }),
    );
    this.newName = '';
    await this.load();
  }

  async check(id: number) {
    const res = await firstValueFrom(
      this.http.post<any>(`${this.api}/habits/${id}/check`, {}),
    );
    // Actualiza localmente para feedback inmediato
    this.habits.update((list) =>
      list.map((h) =>
        h.id === id
          ? {
              ...h,
              racha: res.racha,
              ultimo_registro: new Date().toISOString(),
            }
          : h,
      ),
    );
  }

  async delete(id: number) {
    await firstValueFrom(this.http.delete(`${this.api}/habits/${id}`));
    await this.load();
  }

  doneToday(h: Habit): boolean {
    if (!h.ultimo_registro) return false;
    const hoy = new Date().toISOString().split('T')[0];
    return h.ultimo_registro.split('T')[0] === hoy;
  }

  rachaLabel(r: number): string {
    if (r === 0) return 'Sin racha';
    if (r === 1) return '1 día';
    return `${r} días`;
  }

  rachaClass(r: number): string {
    if (r >= 30) return 'racha-gold';
    if (r >= 7) return 'racha-blue';
    if (r >= 1) return 'racha-green';
    return '';
  }
}
