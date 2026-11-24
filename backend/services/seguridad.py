"""
backend/services/seguridad.py — Rol del proceso, login y protección de la API (Fase 10)

ROL (variable JARVIS_ROL en .env):
  local     → como siempre: todo en el PC (desarrollo). Sin login si no hay JARVIS_CLAVE_HASH.
  servidor  → Oracle Cloud: cerebro, Telegram, horario, base de datos. Login obligatorio.
  agente    → el PC: ejecuta lo que toca el computador (apps, filtro, reuniones, GBA).

Login:
  POST /auth/login {"clave": "..."} → {"token", "expira"}   (token firmado, 90 días)
  GET  /auth/yo                    → 200 si el token es válido
  Todas las rutas (y el WebSocket /ws) piden «Authorization: Bearer <token>» o «?token=…».
  5 claves erradas desde una IP → bloqueo de 15 minutos.

Comandos:
  python -m backend.services.seguridad clave      → pide la clave y muestra JARVIS_CLAVE_HASH para el .env
  python -m backend.services.seguridad secretos   → genera JARVIS_SECRETO y AGENTE_TOKEN
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

ROL = os.getenv("JARVIS_ROL", "local").strip().lower()
DIAS_TOKEN = int(os.getenv("JARVIS_DIAS_TOKEN", "90"))
PUBLICAS = {"/auth/login", "/salud", "/"}
MAX_FALLOS, VENTANA_FALLOS = 5, 15 * 60


def _secreto() -> bytes:
    s = os.getenv("JARVIS_SECRETO", "")
    if not s:
        if ROL == "servidor":
            raise RuntimeError("Falta JARVIS_SECRETO en el .env del servidor "
                               "(python -m backend.services.seguridad secretos)")
        s = "solo-desarrollo-local"
    return s.encode()


def login_activo() -> bool:
    # El agente no expone ningún puerto: su app solo la usa él mismo por dentro.
    return ROL == "servidor" or (ROL == "local" and bool(os.getenv("JARVIS_CLAVE_HASH")))


# ── Clave ─────────────────────────────────────────────────────

def hash_clave(clave: str, iteraciones: int = 390_000) -> str:
    sal = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", clave.encode(), bytes.fromhex(sal), iteraciones).hex()
    return f"pbkdf2_sha256${iteraciones}${sal}${h}"


def verificar_clave(clave: str) -> bool:
    guardado = os.getenv("JARVIS_CLAVE_HASH", "")
    try:
        _, it, sal, h = guardado.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", clave.encode(), bytes.fromhex(sal), int(it)).hex()
        return hmac.compare_digest(calc, h)
    except Exception:
        return False


# ── Token ─────────────────────────────────────────────────────

def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def crear_token() -> tuple[str, int]:
    exp = int(time.time()) + DIAS_TOKEN * 86400
    carga = _b64(json.dumps({"exp": exp, "v": os.getenv("JARVIS_VERSION_TOKEN", "1")}).encode())
    firma = _b64(hmac.new(_secreto(), carga.encode(), hashlib.sha256).digest())
    return f"{carga}.{firma}", exp


def token_valido(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    carga, firma = token.rsplit(".", 1)
    esperada = _b64(hmac.new(_secreto(), carga.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(firma, esperada):
        return False
    try:
        datos = json.loads(_unb64(carga))
    except Exception:
        return False
    return datos.get("exp", 0) > time.time() and datos.get("v") == os.getenv("JARVIS_VERSION_TOKEN", "1")


def agente_valido(token: str | None) -> bool:
    esperado = os.getenv("AGENTE_TOKEN", "")
    return bool(esperado) and bool(token) and hmac.compare_digest(token, esperado)


# ── Middleware ASGI (HTTP y WebSocket) ────────────────────────

def _token_de(scope) -> str | None:
    for k, v in scope.get("headers", []):
        if k == b"authorization" and v.lower().startswith(b"bearer "):
            return v[7:].decode().strip()
    from urllib.parse import parse_qs
    qs = parse_qs(scope.get("query_string", b"").decode())
    return (qs.get("token") or [None])[0]


class Autenticacion:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or not login_activo():
            return await self.app(scope, receive, send)
        ruta = scope.get("path", "")
        if (ruta in PUBLICAS or scope.get("method") == "OPTIONS" or ruta == "/agente"
                or token_valido(_token_de(scope))):
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4401})
            return
        cuerpo = json.dumps({"detail": "No autorizado"}).encode()
        await send({"type": "http.response.start", "status": 401,
                    "headers": [(b"content-type", b"application/json"),
                                (b"access-control-allow-origin", b"*")]})
        await send({"type": "http.response.body", "body": cuerpo})


# ── Rutas ─────────────────────────────────────────────────────

router = APIRouter(prefix="/auth", tags=["auth"])
_fallos: dict[str, list[float]] = {}


class Login(BaseModel):
    clave: str


def _ip(request: Request) -> str:
    reenviada = request.headers.get("x-forwarded-for", "")
    return reenviada.split(",")[0].strip() or (request.client.host if request.client else "?")


@router.post("/login")
async def login(datos: Login, request: Request):
    ip = _ip(request)
    ahora = time.time()
    recientes = [t for t in _fallos.get(ip, []) if ahora - t < VENTANA_FALLOS]
    if len(recientes) >= MAX_FALLOS:
        raise HTTPException(429, "Demasiados intentos. Espere 15 minutos.")
    if not login_activo():
        token, exp = crear_token()
        return {"token": token, "expira": exp}
    if not verificar_clave(datos.clave):
        recientes.append(ahora)
        _fallos[ip] = recientes
        print(f"🔒 Clave incorrecta desde {ip} ({len(recientes)}/{MAX_FALLOS})")
        raise HTTPException(401, "Clave incorrecta")
    _fallos.pop(ip, None)
    token, exp = crear_token()
    return {"token": token, "expira": exp}


@router.get("/yo")
async def yo():
    return {"ok": True, "rol": ROL}


if __name__ == "__main__":
    import getpass
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "clave":
        c1 = getpass.getpass("Nueva clave para entrar a Jarvis (mín. 10 caracteres): ")
        c2 = getpass.getpass("Repítala: ")
        if c1 != c2 or len(c1) < 10:
            sys.exit("❌ No coinciden o es muy corta.")
        print("\nAgregue esta línea al .env del SERVIDOR (con comillas simples):\n")
        print(f"JARVIS_CLAVE_HASH='{hash_clave(c1)}'")
    elif len(sys.argv) > 1 and sys.argv[1] == "secretos":
        print(f"JARVIS_SECRETO={secrets.token_hex(32)}")
        print(f"AGENTE_TOKEN={secrets.token_urlsafe(40)}")
        print("\nJARVIS_SECRETO va solo en el servidor. AGENTE_TOKEN va en el servidor Y en el .env del PC.")
    else:
        print(__doc__)
