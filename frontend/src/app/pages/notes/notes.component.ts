import { Component, OnInit, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { HttpClient } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';

interface Note {
  id: number;
  contenido: string;
  etiquetas: string;
  creado_en: string;
}

@Component({
  selector: 'app-notes',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './notes.component.html',
  styleUrl: './notes.component.scss',
})
export class NotesComponent implements OnInit {
  private api = 'http://localhost:8000';

  notes = signal<Note[]>([]);
  loading = signal(false);
  newText = '';
  newTags = '';
  filter = '';

  constructor(private http: HttpClient) {}

  ngOnInit() {
    this.load();
  }

  async load() {
    this.loading.set(true);
    try {
      const data = await firstValueFrom(
        this.http.get<Note[]>(`${this.api}/notes/`),
      );
      this.notes.set(data);
    } finally {
      this.loading.set(false);
    }
  }

  async create() {
    if (!this.newText.trim()) return;
    await firstValueFrom(
      this.http.post(`${this.api}/notes/`, {
        contenido: this.newText,
        etiquetas: this.newTags,
      }),
    );
    this.newText = '';
    this.newTags = '';
    await this.load();
  }

  async delete(id: number) {
    await firstValueFrom(this.http.delete(`${this.api}/notes/${id}`));
    await this.load();
  }

  get filtered() {
    const f = this.filter.toLowerCase();
    return f
      ? this.notes().filter(
          (n) =>
            n.contenido.toLowerCase().includes(f) ||
            n.etiquetas.toLowerCase().includes(f),
        )
      : this.notes();
  }

  tags(n: Note) {
    return n.etiquetas
      ? n.etiquetas
          .split(',')
          .map((t) => t.trim())
          .filter(Boolean)
      : [];
  }

  formatDate(d: string) {
    return new Date(d).toLocaleDateString('es-CO', {
      day: '2-digit',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
    });
  }
}
