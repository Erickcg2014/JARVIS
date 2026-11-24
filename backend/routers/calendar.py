from fastapi import APIRouter
from pydantic import BaseModel
from datetime import date, time as dt_time
from typing import Optional
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from modules.calendar_manager import (
    get_events,
    get_events_today,
    get_events_tomorrow,
    create_event,
    eventos_a_texto,
)
from modules.date_parser import parse_fecha

router = APIRouter(prefix="/calendar", tags=["calendar"])


@router.get("/today")
def get_today():
    eventos = get_events_today()
    return {
        "fecha": str(date.today()),
        "eventos": eventos,
        "texto": eventos_a_texto(eventos, date.today()),
    }


@router.get("/tomorrow")
def get_tomorrow():
    from datetime import timedelta
    fecha = date.today() + timedelta(days=1)
    eventos = get_events_tomorrow()
    return {
        "fecha": str(fecha),
        "eventos": eventos,
        "texto": eventos_a_texto(eventos, fecha),
    }


@router.get("/date/{fecha_str}")
def get_by_date(fecha_str: str):
    try:
        fecha = date.fromisoformat(fecha_str)
    except ValueError:
        fecha = parse_fecha(fecha_str)
    if not fecha:
        return {"error": "Fecha no reconocida"}
    eventos = get_events(fecha)
    return {
        "fecha": str(fecha),
        "eventos": eventos,
        "texto": eventos_a_texto(eventos, fecha),
    }


class EventCreate(BaseModel):
    titulo: str
    fecha: str           # "2026-11-25"
    hora: Optional[str]  # "14:30" o null para todo el día
    descripcion: str = ""
    duracion_min: int = 60

@router.post("/event")
def new_event(body: EventCreate):
    fecha = date.fromisoformat(body.fecha)
    hora = None
    if body.hora:
        h, m = body.hora.split(":")
        hora = dt_time(int(h), int(m))
    ok = create_event(
        titulo=body.titulo,
        fecha=fecha,
        hora=hora,
        descripcion=body.descripcion,
        duracion_min=body.duracion_min,
    )
    return {"ok": ok}