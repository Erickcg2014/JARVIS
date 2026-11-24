/**
 * core/conexion.ts — Dónde está la API de Jarvis y cómo se entra (Fase 10)
 *
 * - En desarrollo (ng serve en localhost:4200) la API sigue en http://<host>:8000, sin login.
 * - Desplegado (https://jarvis-erick.duckdns.org) la API está en /api, con login.
 *
 * Para no tocar cada página, aquí se ajustan fetch() y HttpClient (XHR):
 *   · cualquier URL a «…:8000» se reescribe a la API correcta;
 *   · se agrega «Authorization: Bearer <token>»;
 *   · si la API responde 401, se borra el token y se va a /login.
 * Se importa una sola vez, primero que todo, en main.ts.
 */
const CLAVE_TOKEN = 'jarvis_token';

export const esDesarrollo =
  location.port === '4200' ||
  (['localhost', '127.0.0.1'].includes(location.hostname) &&
    location.port !== '');

export const API = esDesarrollo
  ? `${location.protocol}//${location.hostname}:8000`
  : `${location.origin}/api`;

const WS_BASE = esDesarrollo
  ? `ws://${location.hostname}:8000/ws`
  : `${location.origin.replace(/^http/, 'ws')}/api/ws`;

export function token(): string | null {
  try {
    const t = localStorage.getItem(CLAVE_TOKEN);
    const exp = Number(localStorage.getItem(CLAVE_TOKEN + '_exp') || 0);
    if (t && exp && exp * 1000 < Date.now()) {
      borrarToken();
      return null;
    }
    return t;
  } catch {
    return null;
  }
}

export function guardarToken(t: string, expira: number) {
  try {
    localStorage.setItem(CLAVE_TOKEN, t);
    localStorage.setItem(CLAVE_TOKEN + '_exp', String(expira));
  } catch {
    /* modo privado */
  }
}

export function borrarToken() {
  try {
    localStorage.removeItem(CLAVE_TOKEN);
    localStorage.removeItem(CLAVE_TOKEN + '_exp');
  } catch {
    /* nada */
  }
}

/** ¿Puede usar la app? En desarrollo siempre; desplegado, con token. */
export const sesionActiva = () => esDesarrollo || !!token();

export function wsUrl(): string {
  const t = token();
  return t ? `${WS_BASE}?token=${encodeURIComponent(t)}` : WS_BASE;
}

const VIEJAS = [
  'http://localhost:8000',
  'http://127.0.0.1:8000',
  `${location.protocol}//${location.hostname}:8000`,
];

function reescribir(url: string): string {
  for (const v of VIEJAS) {
    if (url.startsWith(v)) return API + url.slice(v.length);
  }
  return url;
}

const esDeLaApi = (url: string) => url.startsWith(API);
const esLogin = (url: string) => url.includes('/auth/login');

function sesionVencida() {
  if (esDesarrollo) return;
  borrarToken();
  if (!location.pathname.startsWith('/login')) location.href = '/login';
}

// ── fetch() ─────────────────────────────────────────────────
const fetchOriginal = window.fetch.bind(window);
window.fetch = async (entrada: RequestInfo | URL, init?: RequestInit) => {
  let url =
    typeof entrada === 'string'
      ? entrada
      : entrada instanceof URL
        ? entrada.href
        : entrada.url;
  url = reescribir(url);
  if (!esDeLaApi(url)) return fetchOriginal(entrada, init);
  const headers = new Headers(
    init?.headers || (entrada instanceof Request ? entrada.headers : undefined),
  );
  const t = token();
  if (t) headers.set('Authorization', `Bearer ${t}`);
  const r = await fetchOriginal(
    entrada instanceof Request ? new Request(url, entrada) : url,
    { ...init, headers },
  );
  if (r.status === 401 && !esLogin(url)) sesionVencida();
  return r;
};

// ── XMLHttpRequest (lo usa HttpClient) ──────────────────────
const abrirOriginal = XMLHttpRequest.prototype.open;
const enviarOriginal = XMLHttpRequest.prototype.send;
XMLHttpRequest.prototype.open = function (
  this: XMLHttpRequest & { _api?: string },
  metodo: string,
  url: string | URL,
  ...resto: any[]
) {
  const nueva = reescribir(typeof url === 'string' ? url : url.href);
  this._api = esDeLaApi(nueva) ? nueva : undefined;
  return (abrirOriginal as any).call(
    this,
    metodo,
    nueva,
    ...(resto.length ? resto : [true]),
  );
} as any;
XMLHttpRequest.prototype.send = function (
  this: XMLHttpRequest & { _api?: string },
  cuerpo?: any,
) {
  if (this._api) {
    const t = token();
    if (t) this.setRequestHeader('Authorization', `Bearer ${t}`);
    const url = this._api;
    this.addEventListener('load', () => {
      if (this.status === 401 && !esLogin(url)) sesionVencida();
    });
  }
  return enviarOriginal.call(this, cuerpo);
};
