"""
backend/routers/productividad.py — API de objetivos, horario, bienestar y memoria (Fase 6.5)
"""
from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services import productividad_db as pdb
from ..services import objetivos_service as obj
from ..services import horario_service as horario
from ..services import bienestar_service as bienestar
from ..services import ai_service

router = APIRouter(tags=["productividad"])


# ── Objetivos ───────────────────────────────────────────────

class NuevoObjetivo(BaseModel):
    nombre: str
    tipo: str                       # veces | horas | diario
    meta: float
    dias: list[int] | None = None
    categoria: str = ""
    frases: list[str] = []


class EditarObjetivo(BaseModel):
    nombre: str | None = None
    meta: float | None = None
    dias: list[int] | None = None
    activo: bool | None = None


class Registro(BaseModel):
    cantidad: float | None = None
    fecha: str | None = None
    nota: str = ""


@router.get("/objetivos/")
def objetivos(fecha: str | None = None):
    ref = date.fromisoformat(fecha) if fecha else None
    lunes, domingo = obj.semana(ref)
    items = []
    for o in obj.listar():
        p = obj.progreso(o, ref)
        items.append({**o, "progreso": p, "racha_semanas": obj.racha_semanas(o, ref)})
    return {"desde": lunes.isoformat(), "hasta": domingo.isoformat(), "objetivos": items,
            "prioridades_hoy": obj.prioridades_hoy(ref)}


@router.post("/objetivos/")
def crear_objetivo(o: NuevoObjetivo):
    try:
        return obj.crear(o.nombre, o.tipo, o.meta, o.dias, o.categoria, o.frases)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.patch("/objetivos/{objetivo_id}")
def editar_objetivo(objetivo_id: int, o: EditarObjetivo):
    r = obj.editar(objetivo_id, **o.model_dump())
    if not r:
        raise HTTPException(404, "No existe ese objetivo")
    return r


@router.delete("/objetivos/{objetivo_id}")
def eliminar_objetivo(objetivo_id: int):
    return {"ok": obj.eliminar(objetivo_id)}


@router.post("/objetivos/{objetivo_id}/registrar")
def registrar(objetivo_id: int, r: Registro):
    try:
        return obj.registrar(objetivo_id, r.cantidad, r.fecha, r.nota, origen="app")
    except ValueError as e:
        raise HTTPException(404, str(e))


@router.post("/objetivos/{objetivo_id}/deshacer")
def deshacer(objetivo_id: int):
    return {"ok": obj.deshacer_ultimo(objetivo_id)}


@router.post("/objetivos/{objetivo_id}/empezar")
async def empezar_objetivo(objetivo_id: int, origen: str = "pc", minutos: int | None = None):
    return await horario.empezar_objetivo(objetivo_id, origen, minutos)


# ── Horario ─────────────────────────────────────────────────

class NuevoBloque(BaseModel):
    titulo: str
    hora: str
    duracion: int
    dias: list[int] | None = None
    objetivo_id: int | None = None
    modo: str | None = None


class AccionBloque(BaseModel):
    accion: str                     # empezar | corta | posponer | mover | cambiar | omitir[:motivo] | hecho
    hora: str | None = None
    motivo: str | None = None
    origen: str = "pc"


@router.get("/horario/")
def ver_horario(fecha: str | None = None):
    f = date.fromisoformat(fecha) if fecha else None
    return {"hoy": horario.bloques_de(f), "plantilla": horario.listar_bloques()}


@router.post("/horario/")
def crear_bloque(b: NuevoBloque):
    try:
        return horario.crear_bloque(b.titulo, b.hora, b.duracion, b.dias, b.objetivo_id, b.modo)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.delete("/horario/{bloque_id}")
def eliminar_bloque(bloque_id: int):
    return {"ok": horario.eliminar_bloque(bloque_id)}


@router.post("/horario/dia/{bloque_dia_id}/accion")
async def accion_bloque(bloque_dia_id: int, a: AccionBloque):
    return await horario.accion(bloque_dia_id, a.accion, a.origen, a.hora, a.motivo)


@router.get("/horario/revision")
def revision():
    est = horario.estadisticas_semana()
    return {"estadisticas": est, "estrategias": horario.estrategias(est), "texto": horario.revision_texto(est)}


# ── Bienestar (privado) ─────────────────────────────────────

@router.post("/bienestar/sos")
async def sos():
    return await bienestar.sos()


@router.post("/bienestar/sos/{opcion}")
async def sos_respuesta(opcion: str):
    if opcion not in ("ok", "recaida", "mal"):
        raise HTTPException(400, "Opción no válida")
    return {"respuesta": await bienestar.respuesta_boton_sos(opcion)}


@router.get("/bienestar/limpio")
def limpio():
    return {**bienestar.estado_contador(), "texto": bienestar.contador_texto()}


@router.post("/bienestar/dormir")
def dormir():
    return {"respuesta": bienestar.registrar_dormir()}


# ── Memoria ─────────────────────────────────────────────────

@router.get("/memoria/")
def ver_memoria():
    return {"hechos": pdb.filas("SELECT * FROM memoria ORDER BY id"),
            "conversacion_reciente": ai_service.historial_guardado()}


@router.delete("/memoria/conversacion")
def olvidar_conversacion():
    ai_service.borrar_conversacion()
    return {"ok": True}


@router.delete("/memoria/{hecho_id}")
def olvidar_hecho(hecho_id: int):
    pdb.ejecutar("DELETE FROM memoria WHERE id = ?", (hecho_id,))
    return {"ok": True}