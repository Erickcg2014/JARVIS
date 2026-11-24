"""
backend/routers/modes.py — API de modos de trabajo y filtro de contenido
"""
import json
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services import modes_service as modes
from ..services import blocker

router = APIRouter(tags=["modes"])


class StartRequest(BaseModel):
    minutos: int | None = None
    origen: str = "pc"


class StopRequest(BaseModel):
    confirmar: bool = False


@router.get("/modes/")
def listar():
    return [{"id": m["id"], "nombre": m["nombre"], "icono": m.get("icono", "◎"),
             "bloqueo": bool(m.get("bloqueo")), "pomodoro": m.get("pomodoro"),
             "duracion": m.get("duracion")} for m in modes.modos()]


@router.get("/modes/estado")
def estado():
    return modes.estado()


@router.post("/modes/{id_modo}/start")
async def iniciar(id_modo: str, req: StartRequest = StartRequest()):
    if not modes.buscar_modo(id_modo):
        raise HTTPException(404, "No existe ese modo.")
    return await modes.iniciar(id_modo, req.origen, req.minutos)


@router.post("/modes/stop")
async def terminar(req: StopRequest = StopRequest()):
    return await (modes.confirmar_terminar() if req.confirmar else modes.pedir_terminar())


@router.get("/modes/sesiones")
def sesiones(dias: int = 7):
    try:
        todas = json.loads(modes.SESIONES.read_text(encoding="utf-8"))
    except Exception:
        todas = []
    desde = (datetime.now() - timedelta(days=dias)).isoformat(timespec="minutes")
    recientes = [s for s in todas if s["inicio"] >= desde]
    return {
        "dias": dias,
        "sesiones": len(recientes),
        "minutos_enfoque": sum(s["minutos_enfoque"] for s in recientes),
        "pomodoros": sum(s["pomodoros"] for s in recientes),
        "detalle": recientes[-50:],
    }


# ── Filtro de contenido adulto ──────────────────────────────

@router.get("/filtro")
def filtro_estado():
    return blocker.estado_filtro()


@router.post("/filtro/desactivar")
async def filtro_desactivar():
    return await modes.filtro_desactivar()


@router.post("/filtro/mantener")
async def filtro_mantener():
    return await modes.filtro_mantener()


@router.post("/filtro/activar")
async def filtro_activar():
    return await modes.filtro_activar()