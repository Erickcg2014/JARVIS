"""
backend/routers/reunion.py — Grabación de reuniones (botones de Telegram y de la app)
"""
from fastapi import APIRouter

from ..services import reunion_service as reu

router = APIRouter(prefix="/reunion", tags=["reunion"])


@router.post("/iniciar")
async def iniciar(titulo: str | None = None, solo_sistema: bool = False):
    return {"texto": reu.iniciar(titulo, solo_sistema)}


@router.post("/detener")
async def detener(acta: bool = True):
    return {"texto": await reu.detener(acta)}


@router.get("/estado")
def estado():
    return {"grabando": reu.grabando(), "texto": reu.estado()}