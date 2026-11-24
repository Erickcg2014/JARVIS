import { Injectable, signal } from '@angular/core';
import { wsUrl } from '../conexion';

export interface WsMessage {
  tipo:
    | 'notificacion'
    | 'recordatorio'
    | 'habito'
    | 'modo'
    | 'bloque'
    | 'checkin'
    | 'lectura'
    | 'verificacion'
    | 'ping';
  botones?: { texto: string; data: string }[][];
  mensaje: string;
  hora?: string;
}

@Injectable({ providedIn: 'root' })
export class WebSocketService {
  connected = signal(false);
  lastMessage = signal<WsMessage | null>(null);

  private ws: WebSocket | null = null;
  private reconnectTimer: any;
  private listeners: ((msg: WsMessage) => void)[] = [];

  connect() {
    if (this.ws?.readyState === WebSocket.OPEN) return;

    try {
      this.ws = new WebSocket(wsUrl()); // local: ws://…:8000/ws · desplegado: wss://…/api/ws?token=…

      this.ws.onopen = () => {
        this.connected.set(true);
        clearTimeout(this.reconnectTimer);
        console.log('🔗 WebSocket conectado');
      };

      this.ws.onmessage = (event) => {
        try {
          const data: WsMessage = JSON.parse(event.data);
          this.lastMessage.set(data);
          this.listeners.forEach((fn) => fn(data));
        } catch {
          // ignore malformed
        }
      };

      this.ws.onclose = () => {
        this.connected.set(false);
        this.scheduleReconnect();
      };

      this.ws.onerror = () => {
        this.connected.set(false);
      };
    } catch (e) {
      this.scheduleReconnect();
    }
  }

  disconnect() {
    clearTimeout(this.reconnectTimer);
    this.ws?.close();
    this.ws = null;
    this.connected.set(false);
  }

  onMessage(fn: (msg: WsMessage) => void): () => void {
    this.listeners.push(fn);
    return () => {
      this.listeners = this.listeners.filter((l) => l !== fn);
    };
  }

  private scheduleReconnect() {
    clearTimeout(this.reconnectTimer);
    this.reconnectTimer = setTimeout(() => this.connect(), 5000);
  }
}
