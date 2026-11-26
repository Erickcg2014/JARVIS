"""
backend/routers/plan.py — Horario automático, verificación y resumen semanal (Fase 12)
"""
from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services import planificador as plan
from ..services import productividad_db as pdb

router = APIRouter(prefix="/plan", tags=["plan"])


class Verificacion(BaseModel):
    id: int
    valor: str               # si | parcial | no


class Periodo(BaseModel):
    desde: str
    hasta: str
    tipo: str                # vacaciones | descanso
    nota: str = ""


@router.get("/hoy")
def hoy(fecha: str | None = None):
    f = date.fromisoformat(fecha) if fecha else pdb.hoy()
    bloques = pdb.filas("SELECT id, clave, titulo, emoji, hora, duracion, estado, verificado, tipo, minima, hora_real, "
                        "nota FROM bloques_dia WHERE fecha = ? AND origen IN ('plan', 'extra') "
                        "AND estado != 'reemplazado' ORDER BY hora", (f.isoformat(),))
    for b in bloques:
        b["hora_12"] = plan.h12(b["hora"])
    return {"fecha": f.isoformat(), "tipo_dia": plan.tipo_dia(f), "bloques": bloques, "checklist": plan.checklist(f)}


async def _cierre(fecha: date) -> str:
    texto = plan.cierre_del_dia(fecha)
    try:
        from ..services.finanzas_service import linea_noche
        extra = await linea_noche()
        if extra:
            texto += "\n" + extra
    except Exception as e:
        print(f"⚠️ Finanzas en el cierre: {e}")
    return texto


@router.post("/verificar")
async def verificar(v: Verificacion):
    try:
        plan.verificar(v.id, v.valor)
    except ValueError as e:
        raise HTTPException(400, str(e))
    b = pdb.fila("SELECT fecha, clave FROM bloques_dia WHERE id = ?", (v.id,))
    fecha = date.fromisoformat(b["fecha"])
    if b["clave"] == "cama" and fecha < pdb.hoy():        # el libro de anoche se muestra en la lista de hoy
        fecha = pdb.hoy()
    c = plan.checklist(fecha)
    return {**c, "cierre": await _cierre(fecha) if c["completo"] else None}


@router.post("/verificar-todo/{fecha}")
async def verificar_todo(fecha: str):
    f = date.fromisoformat(fecha)
    plan.verificar_todo(f)
    return {**plan.checklist(f), "cierre": await _cierre(f)}


@router.post("/despierto/{bd_id}")
def despierto(bd_id: int):
    return {"texto": plan.registrar_despertar(bd_id), "botones": plan.botones_libro_anoche()}


@router.get("/semana")
def semana(lunes: str | None = None, marcar_visto: bool = True):
    l = date.fromisoformat(lunes) if lunes else plan.lunes_de(pdb.hoy())
    r = plan.resumen_semana(l)
    if marcar_visto:
        pdb.guardar_ajuste(f"resumen_visto:{l.isoformat()}", True)
    return {**r, "texto": plan.resumen_texto(r)}


@router.get("/semana/bloques")
def bloques_semana(lunes: str | None = None):
    l = date.fromisoformat(lunes) if lunes else plan.lunes_de(pdb.hoy())
    from datetime import timedelta
    return pdb.filas("SELECT id, fecha, clave, titulo, emoji, hora, duracion, estado, verificado, tipo, color "
                     "FROM bloques_dia WHERE origen IN ('plan', 'extra') AND estado != 'reemplazado' "
                     "AND fecha BETWEEN ? AND ? ORDER BY fecha, hora",
                     (l.isoformat(), (l + timedelta(days=6)).isoformat()))


@router.post("/armar")
async def armar(desde: str | None = None):
    return {"texto": await plan.armar_semana(date.fromisoformat(desde) if desde else None)}


@router.get("/periodos")
def periodos():
    return {"periodos": plan.periodos(), "tipos": plan.PERIODOS_TIPOS}


@router.post("/periodos")
def agregar_periodo(p: Periodo):
    return {"texto": plan.agregar_periodo(date.fromisoformat(p.desde), date.fromisoformat(p.hasta), p.tipo, p.nota)}


@router.delete("/periodos/{desde}")
def quitar_periodo(desde: str):
    return {"ok": plan.quitar_periodo(date.fromisoformat(desde))}


@router.get("/calendario")
def calendario():
    from ..services import gcal
    try:
        return gcal.info()
    except Exception as e:
        return {"error": str(e)}
