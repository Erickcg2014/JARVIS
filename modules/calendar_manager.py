"""
Calendar_manager.py — Manejo de calendarios con Google Calendar

Requiere:
    pip install google-auth-oauthlib google-auth-httplib2 google-api-python-client

Archivos necesarios:
    credentials/google_credentials.json  ← descargado de Google Cloud Console, Activar la API de Google Calendar
    credentials/google_token.json        ← generado automáticamente al autorizar
"""

import os
import json
from datetime import date, time, datetime, timedelta, timezone

BASE_DIR   = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CREDS_DIR  = os.path.join(BASE_DIR, "credentials")
CREDS_FILE = os.path.join(CREDS_DIR, "google_credentials.json")
TOKEN_FILE = os.path.join(CREDS_DIR, "google_token.json")

SCOPES = ["https://www.googleapis.com/auth/calendar"]


#  Autenticación

def _get_service():
    """
    Retorna un servicio autenticado de Google Calendar.
    La primera vez abre el navegador para autorizar.
    Después usa el token guardado en credentials/google_token.json.
    """
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build

    creds = None

    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(CREDS_FILE):
                raise FileNotFoundError(
                    f"No se encontró {CREDS_FILE}. "
                    "Descarga el archivo de Google Cloud Console."
                )
            flow = InstalledAppFlow.from_client_secrets_file(CREDS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)

        os.makedirs(CREDS_DIR, exist_ok=True)
        with open(TOKEN_FILE, "w") as f:
            f.write(creds.to_json())

    return build("calendar", "v3", credentials=creds)


#  Consultar eventos

def get_events(fecha: date) -> list[dict]:
    """
    Retorna los eventos de Google Calendar para una fecha dada.

    Cada evento retornado tiene:
        {
            "titulo":      str,
            "hora":        str,   # "10:00 AM", "Todo el día", etc.
            "descripcion": str,   # "" si no hay
            "todo_el_dia": bool,
        }
    """
    try:
        service = _get_service()
    except Exception as e:
        print(f"  [calendar] Error de autenticación: {e}")
        return []

    # Rango: inicio y fin del día en UTC
    inicio_local = datetime(fecha.year, fecha.month, fecha.day, 0, 0, 0)
    fin_local    = inicio_local + timedelta(days=1)

    tz_offset  = _tz_offset_local()
    inicio_str = inicio_local.strftime(f"%Y-%m-%dT00:00:00{tz_offset}")
    fin_str    = fin_local.strftime(f"%Y-%m-%dT00:00:00{tz_offset}")

    try:
        result = service.events().list(
            calendarId="primary",
            timeMin=inicio_str,
            timeMax=fin_str,
            singleEvents=True,
            orderBy="startTime",
            maxResults=20,
        ).execute()
    except Exception as e:
        print(f"  [calendar] Error al consultar eventos: {e}")
        return []

    eventos = []
    for item in result.get("items", []):
        start = item.get("start", {})
        todo_el_dia = "date" in start and "dateTime" not in start

        if todo_el_dia:
            hora_str = "Todo el día"
        else:
            dt_str = start.get("dateTime", "")
            try:
                dt = datetime.fromisoformat(dt_str)
                h  = dt.hour
                m  = dt.minute
                periodo = "AM" if h < 12 else "PM"
                h12 = h % 12 or 12
                hora_str = f"{h12}:{m:02d} {periodo}"
            except Exception:
                hora_str = dt_str

        eventos.append({
            "titulo":      item.get("summary", "Sin título"),
            "hora":        hora_str,
            "descripcion": item.get("description", ""),
            "todo_el_dia": todo_el_dia,
        })

    return eventos


def get_events_today() -> list[dict]:
    return get_events(date.today())


def get_events_tomorrow() -> list[dict]:
    return get_events(date.today() + timedelta(days=1))


#  Crear evento

def create_event(
    titulo:      str,
    fecha:       date,
    hora:        time | None = None,
    descripcion: str = "",
    duracion_min: int = 60,
) -> bool:
    """
    Crea un evento en Google Calendar.

    Si hora es None → evento de todo el día.
    Retorna True si se creó correctamente, False si hubo error.
    """
    try:
        service = _get_service()
    except Exception as e:
        print(f"  [calendar] Error de autenticación: {e}")
        return False

    tz_str = _tz_name_local()

    if hora is None:
        # Evento de todo el día
        body = {
            "summary":     titulo,
            "description": descripcion,
            "start": {"date": fecha.isoformat()},
            "end":   {"date": (fecha + timedelta(days=1)).isoformat()},
        }
    else:
        inicio = datetime(fecha.year, fecha.month, fecha.day, hora.hour, hora.minute)
        fin    = inicio + timedelta(minutes=duracion_min)
        body   = {
            "summary":     titulo,
            "description": descripcion,
            "start": {"dateTime": inicio.isoformat(), "timeZone": tz_str},
            "end":   {"dateTime": fin.isoformat(),    "timeZone": tz_str},
        }

    try:
        service.events().insert(calendarId="primary", body=body).execute()
        print(f"  [calendar] Evento creado: '{titulo}' — {fecha}")
        return True
    except Exception as e:
        print(f"  [calendar] Error al crear evento: {e}")
        return False


#  Utilidades de zona horaria

def _tz_offset_local() -> str:
    """Retorna el offset local como string '+HH:MM' o '-HH:MM'."""
    import time as _time  
    offset_sec = -_time.timezone if _time.daylight == 0 else -_time.altzone
    horas = offset_sec // 3600
    mins  = (abs(offset_sec) % 3600) // 60
    signo = "+" if horas >= 0 else "-"
    return f"{signo}{abs(horas):02d}:{mins:02d}"


def _tz_name_local() -> str:
    """Retorna el nombre IANA de la zona horaria local si está disponible."""
    try:
        import tzlocal
        return str(tzlocal.get_localzone())
    except ImportError:
        pass
    # Fallback a UTC offset
    return "America/Bogota"


#  Formatea lista de eventos para TTS

def eventos_a_texto(eventos: list[dict], fecha: date) -> str:
    """
    Convierte la lista de eventos a un texto natural para que Jarvis lo lea.
    """
    from modules.date_parser import fecha_a_texto

    if not eventos:
        fecha_str = fecha_a_texto(fecha)
        return f"No tiene eventos agendados para {fecha_str}, señor."

    fecha_str = fecha_a_texto(fecha)
    n = len(eventos)
    intro = f"Tiene {n} evento{'s' if n > 1 else ''} para {fecha_str}. "

    partes = []
    for i, ev in enumerate(eventos, 1):
        titulo = ev["titulo"]
        hora   = ev["hora"]
        desc   = ev["descripcion"].strip()

        if ev["todo_el_dia"]:
            parte = f"Evento {i}: {titulo}, todo el día"
        else:
            parte = f"Evento {i}: {titulo}, a las {hora}"

        if desc:
            desc_corta = desc[:100] + ("…" if len(desc) > 100 else "")
            parte += f". Descripción: {desc_corta}"

        partes.append(parte)

    return intro + ". ".join(partes) + "."