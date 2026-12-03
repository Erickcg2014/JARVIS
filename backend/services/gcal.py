"""
backend/services/gcal.py — Google Calendar para el horario (Fase 12)

Usa las credenciales que ya tienes en JARVIS/credentials/ (google_credentials.json y google_token.json).

- Lee cuándo estás OCUPADO en el calendario del trabajo (compartido como «disponible/ocupado»)
  con la consulta free/busy: no necesita ver los detalles de las reuniones.
- Escribe los bloques del horario en un calendario aparte llamado «Jarvis» en tu cuenta personal
  (si el permiso no alcanza para crearlo, los pone en tu calendario principal con el prefijo ◆).

Todo es síncrono (librería de Google): desde código async llámalo con asyncio.to_thread.
"""
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

from . import productividad_db as pdb

RAIZ = Path(__file__).resolve().parents[2]
CARPETA = RAIZ / "credentials"
TOKEN = CARPETA / "google_token.json"
CLIENTE = CARPETA / "google_credentials.json"
ALCANCE_COMPLETO = "https://www.googleapis.com/auth/calendar"
NOMBRE_CALENDARIO = "Jarvis"
DOMINIO_TRABAJO = os.getenv("DOMINIO_TRABAJO", "gbalatam.com")

_servicio_cache = None
ultimo_error = ""


class SinCalendario(Exception):
    pass


def _servicio():
    """Cliente de la API. Refresca el token si venció y lo guarda."""
    global _servicio_cache, ultimo_error
    if _servicio_cache:
        return _servicio_cache
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError:
        ultimo_error = "Faltan librerías: pip install google-api-python-client google-auth-oauthlib"
        raise SinCalendario(ultimo_error)
    if not TOKEN.exists():
        ultimo_error = f"No encontré {TOKEN}"
        raise SinCalendario(ultimo_error)
    from google.auth.exceptions import RefreshError
    creds = Credentials.from_authorized_user_file(str(TOKEN))
    if not creds.valid and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError:
            ultimo_error = ("El permiso de Google venció (invalid_grant). Ejecute: "
                            "python backend/pruebas/google_calendario.py --reautorizar")
            raise SinCalendario(ultimo_error)
        TOKEN.write_text(creds.to_json(), encoding="utf-8")
    _servicio_cache = build("calendar", "v3", credentials=creds, cache_discovery=False)
    return _servicio_cache


def alcances() -> list[str]:
    try:
        return json.loads(TOKEN.read_text(encoding="utf-8")).get("scopes", [])
    except Exception:
        return []


def disponible() -> bool:
    try:
        _servicio()
        return True
    except Exception:
        return False


def info() -> dict:
    """Cuenta conectada, permisos y calendarios visibles (para diagnosticar)."""
    s = _servicio()
    cals = s.calendarList().list().execute().get("items", [])
    principal = next((c for c in cals if c.get("primary")), {})
    return {
        "cuenta": principal.get("id"),
        "alcances": alcances(),
        "puede_crear_calendarios": ALCANCE_COMPLETO in alcances(),
        "calendarios": [{"id": c["id"], "nombre": c.get("summary"), "acceso": c.get("accessRole")} for c in cals],
        "trabajo": calendarios_trabajo(cals),
    }


# ════════════════════════════════════════════════════════════
#  Ocupado (trabajo y calendario personal)
# ════════════════════════════════════════════════════════════

def calendarios_trabajo(cals: list | None = None) -> list[str]:
    fijos = pdb.ajuste("calendarios_ocupado")
    if fijos:
        return fijos
    cals = cals if cals is not None else _servicio().calendarList().list().execute().get("items", [])
    return [c["id"] for c in cals
            if c["id"].endswith("@" + DOMINIO_TRABAJO) or c.get("accessRole") == "freeBusyReader"]


def ocupado(desde: datetime, hasta: datetime) -> list[tuple[datetime, datetime]]:
    """Intervalos ocupados (reuniones del trabajo y eventos personales que no sean de Jarvis)."""
    s = _servicio()
    ids = list(calendarios_trabajo())
    if calendario_jarvis() != "primary":
        ids.append("primary")                  # tus citas personales también cuentan
    if not ids:
        return []
    r = s.freebusy().query(body={
        "timeMin": desde.isoformat(), "timeMax": hasta.isoformat(),
        "timeZone": "America/Bogota", "items": [{"id": i} for i in ids],
    }).execute()
    res = []
    for cal in r.get("calendars", {}).values():
        for b in cal.get("busy", []):
            ini = datetime.fromisoformat(b["start"].replace("Z", "+00:00")).astimezone(pdb.TZ)
            fin = datetime.fromisoformat(b["end"].replace("Z", "+00:00")).astimezone(pdb.TZ)
            res.append((ini, fin))
    return _unir(sorted(res))


def _unir(intervalos: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    res = []
    for a, b in intervalos:
        if res and a <= res[-1][1]:
            res[-1] = (res[-1][0], max(res[-1][1], b))
        else:
            res.append((a, b))
    return res


# ════════════════════════════════════════════════════════════
#  Calendario «Jarvis» y sus eventos
# ════════════════════════════════════════════════════════════

def calendario_jarvis() -> str:
    cid = pdb.ajuste("gcal_calendario_jarvis")
    if cid:
        return cid
    s = _servicio()
    for c in s.calendarList().list().execute().get("items", []):
        if c.get("summary") == NOMBRE_CALENDARIO and c.get("accessRole") == "owner":
            pdb.guardar_ajuste("gcal_calendario_jarvis", c["id"])
            return c["id"]
    try:
        nuevo = s.calendars().insert(body={"summary": NOMBRE_CALENDARIO, "timeZone": "America/Bogota",
                                           "description": "Horario automático de Jarvis"}).execute()
        cid = nuevo["id"]
        print("📅 Creé el calendario «Jarvis» en tu cuenta de Google")
    except Exception as e:
        print(f"⚠️ No pude crear el calendario «Jarvis» ({e}). Uso tu calendario principal. "
              "Para tener uno aparte: python backend/pruebas/google_calendario.py --reautorizar")
        cid = "primary"
    pdb.guardar_ajuste("gcal_calendario_jarvis", cid)
    return cid


COLOR = {"ejercicio": "10", "estudio": "9", "fe": "5", "hogar": "6", "salud": "2", "familia": "4",
         "crecimiento": "3", "sistema": "8", "finanzas": "11"}      # verde, azul, amarillo, naranja, salvia, rosa, morado, gris

# Por actividad (gana sobre COLOR). El señor lo cambia con «pon el trabajo en color …» → data/colores_calendario.json
COLOR_ACTIVIDAD = {"trabajo": "5", "misa_jueves": "3", "misa_domingo": "3"}   # trabajo: Plátano (amarillo) · misa: Uva (morado)
NOMBRES_COLOR = {"1": "Lavanda", "2": "Salvia", "3": "Uva", "4": "Flamenco", "5": "Plátano", "6": "Mandarina",
                 "7": "Pavo real", "8": "Grafito", "9": "Arándano", "10": "Albahaca", "11": "Tomate"}
ARCHIVO_COLORES = Path(__file__).resolve().parents[1] / "data" / "colores_calendario.json"


def colores_actividad() -> dict:
    try:
        return {**COLOR_ACTIVIDAD, **json.loads(ARCHIVO_COLORES.read_text(encoding="utf-8"))}
    except Exception:
        return dict(COLOR_ACTIVIDAD)


def guardar_color_actividad(clave: str, color_id: str):
    actual = {}
    try:
        actual = json.loads(ARCHIVO_COLORES.read_text(encoding="utf-8"))
    except Exception:
        pass
    actual[clave] = color_id
    ARCHIVO_COLORES.write_text(json.dumps(actual, ensure_ascii=False, indent=2), encoding="utf-8")


def _cuerpo(bd: dict) -> dict:
    ini = datetime.combine(date.fromisoformat(bd["fecha"]), datetime.strptime(bd["hora"], "%H:%M").time(), tzinfo=pdb.TZ)
    fin = ini + timedelta(minutes=max(bd["duracion"], 10))
    prefijo = {"si": "✅ ", "parcial": "🟡 ", "no": "✖️ "}.get(bd.get("verificado") or "", "")
    if calendario_jarvis() == "primary":
        prefijo = "◆ " + prefijo
    cuerpo = {
        "summary": f"{prefijo}{bd.get('emoji') or ''} {bd['titulo']}".replace("  ", " ").strip(),
        "start": {"dateTime": ini.isoformat(), "timeZone": "America/Bogota"},
        "end": {"dateTime": fin.isoformat(), "timeZone": "America/Bogota"},
        "description": "\n\n".join(x for x in (bd.get("descripcion") or "",
                                                 bd.get("minima") and f"Versión mínima: {bd['minima']}" or "") if x),
        "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 5}]},
        "extendedProperties": {"private": {"jarvis_bd": str(bd["id"])}},
        "transparency": "transparent",          # no te marca como «ocupado» para otros
    }
    por_actividad = colores_actividad()
    if bd.get("clave") in por_actividad:
        cuerpo["colorId"] = por_actividad[bd["clave"]]
    elif bd.get("color") in COLOR:
        cuerpo["colorId"] = COLOR[bd["color"]]
    return cuerpo


def _ya_no_existe(s, cid: str, evento_id: str) -> bool:
    try:
        return s.events().get(calendarId=cid, eventId=evento_id).execute().get("status") == "cancelled"
    except Exception as e:
        estado = getattr(getattr(e, "resp", None), "status", None)
        return str(estado) in ("404", "410")


def _eventos_del_bloque(s, cid: str, bd_id: int) -> list[dict]:
    try:
        r = s.events().list(calendarId=cid, privateExtendedProperty=f"jarvis_bd={bd_id}", showDeleted=False,
                            maxResults=10).execute()
        return [e for e in r.get("items", []) if e.get("status") != "cancelled"]
    except Exception:
        return []


def guardar_evento(bd: dict) -> str | None:
    """Crea o actualiza el evento de un bloque. Devuelve el id del evento.
    Nunca deja dos eventos para el mismo bloque: si hay copias (p. ej. por un fallo de red), deja una."""
    s, cid = _servicio(), calendario_jarvis()
    cuerpo = _cuerpo(bd)
    if bd.get("evento_id"):
        try:
            s.events().patch(calendarId=cid, eventId=bd["evento_id"], body=cuerpo).execute()
            for e in _eventos_del_bloque(s, cid, bd["id"]):      # limpia duplicados viejos
                if e["id"] != bd["evento_id"]:
                    borrar_evento(e["id"])
            return bd["evento_id"]
        except Exception:
            if not _ya_no_existe(s, cid, bd["evento_id"]):
                raise                           # fallo de red: se reintenta luego, sin crear una copia
    previos = _eventos_del_bloque(s, cid, bd["id"])
    if previos:
        eid = previos[0]["id"]
        s.events().patch(calendarId=cid, eventId=eid, body=cuerpo).execute()
        for e in previos[1:]:
            borrar_evento(e["id"])
        return eid
    return s.events().insert(calendarId=cid, body=cuerpo).execute()["id"]


def borrar_evento(evento_id: str):
    try:
        _servicio().events().delete(calendarId=calendario_jarvis(), eventId=evento_id).execute()
    except Exception:
        pass


def guardar_evento_simple(evento_id: str | None, titulo: str, inicio: datetime, minutos: int,
                          descripcion: str = "", color: str = "", avisos_min: tuple = (0,)) -> str:
    """Evento suelto en el calendario «Jarvis» (p. ej. fechas de pago). Crea o actualiza."""
    s, cid = _servicio(), calendario_jarvis()
    cuerpo = {
        "summary": titulo, "description": descripcion,
        "start": {"dateTime": inicio.isoformat(), "timeZone": "America/Bogota"},
        "end": {"dateTime": (inicio + timedelta(minutes=minutos)).isoformat(), "timeZone": "America/Bogota"},
        "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": m} for m in avisos_min]},
        "transparency": "transparent",
    }
    if color in COLOR:
        cuerpo["colorId"] = COLOR[color]
    if evento_id:
        try:
            s.events().patch(calendarId=cid, eventId=evento_id, body=cuerpo).execute()
            return evento_id
        except Exception:
            pass
    return s.events().insert(calendarId=cid, body=cuerpo).execute()["id"]
