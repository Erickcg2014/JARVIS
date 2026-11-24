"""
backend/routers/metricas.py — Rendimiento de Jarvis (Fase 11)
"""
from fastapi import APIRouter

from ..services import metricas
from ..services import productividad_db as pdb

router = APIRouter(prefix="/metricas", tags=["metricas"])


@router.get("/resumen")
def resumen(horas: int = 24, pruebas: bool = False):
    return {**metricas.resumen(horas, pruebas), "texto": metricas.resumen_texto(horas)}


@router.get("/ultimas")
def ultimas(n: int = 50, pruebas: bool = False):
    filtro = "" if pruebas else "WHERE prueba = 0"
    return pdb.filas(f"SELECT * FROM metricas {filtro} ORDER BY id DESC LIMIT ?", (n,))


@router.delete("/pruebas")
def borrar_pruebas():
    """Limpia las métricas y la conversación de las baterías de prueba."""
    pdb.ejecutar("DELETE FROM metricas WHERE prueba = 1")
    pdb.ejecutar("DELETE FROM conversacion WHERE canal = 'prueba'")
    return {"ok": True}