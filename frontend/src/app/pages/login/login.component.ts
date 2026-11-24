import { Component, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { API, guardarToken } from '../../core/conexion';
import { WebSocketService } from '../../core/services/websocket.service';

/** Pantalla de entrada (solo en la versión desplegada). Ocupa toda la pantalla, encima del menú. */
@Component({
  selector: 'app-login',
  standalone: true,
  imports: [FormsModule],
  template: `
    <div class="fondo">
      <form class="tarjeta" (ngSubmit)="entrar()">
        <div class="esfera"></div>
        <h1>JARVIS</h1>
        <p class="sub">Asistente personal del señor Erick</p>
        <input type="password" name="clave" [(ngModel)]="clave" placeholder="Clave" autocomplete="current-password"
               [disabled]="cargando()" autofocus />
        <button type="submit" [disabled]="cargando() || !clave">{{ cargando() ? 'Entrando…' : 'Entrar' }}</button>
        @if (error()) { <p class="error">{{ error() }}</p> }
      </form>
    </div>
  `,
  styles: [`
    .fondo { position: fixed; inset: 0; z-index: 9999; display: grid; place-items: center;
             background: radial-gradient(circle at 50% 35%, #0c2233 0%, #05080d 70%); }
    .tarjeta { width: min(88vw, 340px); display: flex; flex-direction: column; align-items: center; gap: 14px;
               padding: 32px 26px; border-radius: 18px; background: rgba(255,255,255,0.04);
               border: 1px solid rgba(0,200,255,0.18); box-shadow: 0 0 40px rgba(0,180,255,0.08); }
    .esfera { width: 84px; height: 84px; border-radius: 50%; margin-bottom: 4px;
              background: radial-gradient(circle at 35% 30%, #7fe9ff, #0a8fc4 45%, #02324a 80%);
              box-shadow: 0 0 28px rgba(0,200,255,0.55); animation: latir 3s ease-in-out infinite; }
    @keyframes latir { 50% { transform: scale(1.06); box-shadow: 0 0 44px rgba(0,200,255,0.8); } }
    h1 { margin: 0; letter-spacing: 0.45em; color: #bdefff; font-weight: 600; font-size: 1.4rem; padding-left: .45em; }
    .sub { margin: 0 0 8px; color: #7fa7b8; font-size: .85rem; }
    input { width: 100%; box-sizing: border-box; padding: 12px 14px; border-radius: 10px; font-size: 1rem;
            border: 1px solid rgba(0,200,255,0.25); background: rgba(0,0,0,0.35); color: #e6f7ff; outline: none; }
    input:focus { border-color: #22c7ff; }
    button { width: 100%; padding: 12px; border: 0; border-radius: 10px; font-size: 1rem; cursor: pointer;
             background: linear-gradient(90deg, #0ea5d8, #22c7ff); color: #021018; font-weight: 600; }
    button:disabled { opacity: .5; cursor: default; }
    .error { margin: 0; color: #ff8a8a; font-size: .9rem; text-align: center; }
  `],
})
export class LoginComponent {
  clave = '';
  cargando = signal(false);
  error = signal('');

  constructor(private router: Router, private ws: WebSocketService) {}

  async entrar() {
    this.cargando.set(true);
    this.error.set('');
    try {
      const r = await fetch(`${API}/auth/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ clave: this.clave }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) {
        this.error.set(r.status === 429 ? 'Demasiados intentos. Espere 15 minutos.' : (d.detail || 'Clave incorrecta'));
        return;
      }
      guardarToken(d.token, d.expira);
      this.clave = '';
      this.ws.disconnect();
      this.ws.connect();
      this.router.navigateByUrl('/');
    } catch {
      this.error.set('No hay conexión con el servidor.');
    } finally {
      this.cargando.set(false);
    }
  }
}
