import { Injectable, signal } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';

/** Acción que acompaña una respuesta (música, menú de música, confirmar fin de modo) */
export interface JarvisAction {
  tipo:
    | 'musica'
    | 'menu_musica'
    | 'confirmar_fin'
    | 'botones'
    | 'fin_conversacion';
  id?: string;
  nombre?: string;
  url?: string;
  abierto_en_pc?: boolean;
  opciones?: { id: string; nombre: string }[];
  botones?: { texto: string; url?: string; data?: string }[][];
}

export interface Message {
  role: 'user' | 'jarvis';
  content: string;
  /** Mismo texto con [etiquetas] de tono para la voz de Jarvis (si las hay) */
  voz?: string;
  accion?: JarvisAction | null;
}

interface ChatResponse {
  respuesta: string;
  accion?: JarvisAction | null;
  voz?: string;
}

@Injectable({ providedIn: 'root' })
export class JarvisService {
  /** Funciona en el PC (localhost) y desde el celular en la misma red (IP del PC) */
  readonly api = `${location.protocol}//${location.hostname}:8000`;

  /** 'pc' → la música se abre en el PC; 'movil' → se muestra un botón para abrirla aquí */
  readonly origen: 'pc' | 'movil' =
    /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent) ||
    !['localhost', '127.0.0.1'].includes(location.hostname)
      ? 'movil'
      : 'pc';

  messages = signal<Message[]>([]);
  loading = signal(false);

  constructor(private http: HttpClient) {}

  /**
   * @param antesDeMostrar se llama con la respuesta ANTES de mostrarla (ej. preparar la voz completa),
   *   para que el texto y la voz aparezcan juntos. Mientras tanto se ven los puntos de «escribiendo».
   */
  async send(
    mensaje: string,
    antesDeMostrar?: (r: Message) => Promise<void>,
  ): Promise<Message | null> {
    const texto = mensaje.trim();
    if (!texto) return null;

    // Historial para la IA: sin pedidos de música, con roles que entiende el modelo
    const historial = this.messages()
      .filter((m) => !m.accion)
      .slice(-12)
      .map((m) => ({
        role: m.role === 'jarvis' ? 'assistant' : 'user',
        content: m.content,
      }));

    this.messages.update((list) => [...list, { role: 'user', content: texto }]);
    this.loading.set(true);

    try {
      const res = await firstValueFrom(
        this.http.post<ChatResponse>(`${this.api}/chat/`, {
          mensaje: texto,
          historial,
          origen: this.origen,
        }),
      );
      const reply: Message = {
        role: 'jarvis',
        content: res.respuesta,
        voz: res.voz ?? undefined,
        accion: res.accion ?? null,
      };
      if (antesDeMostrar) {
        try {
          await antesDeMostrar(reply);
        } catch {
          /* si la voz falla, igual se muestra */
        }
      }
      if (reply.accion) {
        // El pedido de música tampoco debe quedar en el historial de la IA
        this.messages.update((list) => {
          const copia = [...list];
          copia[copia.length - 1] = {
            ...copia[copia.length - 1],
            accion: reply.accion,
          };
          return copia;
        });
      }
      this.messages.update((list) => [...list, reply]);
      return reply;
    } catch (err: any) {
      const detalle =
        err?.error?.detail || 'No pude conectarme con el backend.';
      const reply: Message = { role: 'jarvis', content: `⚠️ ${detalle}` };
      this.messages.update((list) => [...list, reply]);
      return reply;
    } finally {
      this.loading.set(false);
    }
  }

  /** Abre una música desde el menú (sin escribir) */
  async playMusic(id: string): Promise<Message | null> {
    this.loading.set(true);
    try {
      const res = await firstValueFrom(
        this.http.post<ChatResponse>(`${this.api}/music/play`, {
          id,
          origen: this.origen,
        }),
      );
      const reply: Message = {
        role: 'jarvis',
        content: res.respuesta,
        accion: res.accion ?? null,
      };
      this.messages.update((list) => [...list, reply]);
      return reply;
    } finally {
      this.loading.set(false);
    }
  }

  async musicControl(accion: 'pausa' | 'siguiente' | 'anterior') {
    await firstValueFrom(
      this.http.post(`${this.api}/music/control/${accion}`, {}),
    );
  }

  /** Agrega un mensaje de Jarvis sin pasar por el backend */
  addLocal(content: string) {
    this.messages.update((list) => [...list, { role: 'jarvis', content }]);
  }

  clear() {
    this.messages.set([]);
  }

  // Compatibilidad con lo que ya usaba la app
  getTodayEvents() {
    return firstValueFrom(this.http.get<any>(`${this.api}/calendar/today`));
  }

  getTasks() {
    return firstValueFrom(this.http.get<any[]>(`${this.api}/tasks/`));
  }
}
