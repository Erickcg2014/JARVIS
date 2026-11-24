"""
backend/routers/voz.py — Voz de Jarvis (Fish Audio)

POST /voz/plan  {texto}  → {"activa": bool, "trozos": [...]}   texto limpio y dividido en frases
POST /voz/tts   {texto}  → audio/mpeg  (204 si no hay voz Fish: la app usa la del navegador)
GET  /voz/estado          → proveedor, frases en caché y último error
"""
from fastapi import APIRouter, Response
from pydantic import BaseModel

from ..services import voz_service as voz

router = APIRouter(prefix="/voz", tags=["voz"])


class Texto(BaseModel):
    texto: str


@router.post("/plan")
def plan(t: Texto):
    trozos = voz.partir(t.texto)
    # Si Fish está en pausa pero esas frases ya están guardadas, igual suenan con la voz de Jarvis
    return {"activa": voz.activa() or voz.en_cache(trozos), "trozos": trozos}


@router.post("/tts")
async def tts(t: Texto):
    audio = await voz.sintetizar(t.texto)
    if not audio:
        return Response(status_code=204)
    return Response(content=audio, media_type="audio/mpeg", headers={"Cache-Control": "max-age=86400"})


@router.get("/estado")
def estado():
    return voz.estado()