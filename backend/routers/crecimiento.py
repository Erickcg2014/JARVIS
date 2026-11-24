"""
backend/routers/crecimiento.py — Lecturas bíblicas, Evangelio, frase y noticias (Fase 8)
"""
from fastapi import APIRouter, HTTPException

from ..services import crecimiento_service as crec

router = APIRouter(prefix="/crecimiento", tags=["crecimiento"])


@router.get("/hoy")
async def lectura_hoy():
    d = await crec.hoy()
    return {**d, "mensaje": crec.mensaje(d)}


@router.post("/hoy/otra")
async def otra(tema: str | None = None):
    if tema and tema not in crec.catalogo()["temas"]:
        raise HTTPException(400, "Tema no válido")
    d = await crec.hoy(forzar_nueva=True, tema=tema)
    return {**d, "mensaje": crec.mensaje(d)}


@router.post("/hoy/leida")
def leida():
    return {"respuesta": crec.marcar_leida()}


@router.post("/favorita")
def favorita(lectura_id: str | None = None):
    return {"respuesta": crec.alternar_favorita(lectura_id)}


@router.get("/catalogo")
def catalogo():
    cat = crec.catalogo()
    return {"temas": cat["temas"], "lecturas": [crec.enriquecer(l) for l in cat["lecturas"]]}


@router.get("/sugerir")
async def sugerir(situacion: str):
    return await crec.sugerir(situacion)


@router.get("/historial")
def historial(dias: int = 60):
    return {"historial": crec.historial(dias), "favoritas": crec.favoritas()}


@router.get("/buenos-dias")
async def buenos_dias():
    return {"frase": crec.frase_del_dia(), "noticias": await crec.noticias()}