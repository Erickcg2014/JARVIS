"""Página «Tareas» de la app: recordatorios, tareas y actividades de la agenda (services/agenda.py)."""
from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services import agenda

router = APIRouter(prefix="/tasks", tags=["tareas"])


class Nueva(BaseModel):
    titulo: str
    descripcion: str = ""
    prioridad: str = "media"
    fecha_limite: str | None = None
    hora: str | None = None            # HH:MM (opcional: si no, queda «durante el día»)
    tipo: str = "tarea"                # tarea | recordatorio


@router.get("/")
def listar():
    return agenda.para_app()


@router.post("/")
def crear(n: Nueva):
    agenda.init()
    tipo = n.tipo if n.tipo in ("tarea", "recordatorio") else "tarea"
    limite = date.fromisoformat(n.fecha_limite) if n.fecha_limite else None
    if tipo == "tarea":                    # en la app, «fecha límite» es el vencimiento; la tarea empieza hoy
        r = agenda.crear(tipo, n.titulo.strip(), None, n.hora or None, vence=limite)
    else:
        r = agenda.crear(tipo, n.titulo.strip(), limite, n.hora or None)
    it = agenda.pdb.fila("SELECT id, estado FROM agenda ORDER BY id DESC LIMIT 1")
    if it and it["estado"] == "esperando_hora":        # desde la app no se pregunta: queda durante el día
        agenda.poner_hora(it["id"], None)
    return {"ok": True, "texto": r["texto"]}


@router.patch("/{tid}/estado")
def estado(tid: int, estado: str):
    agenda.init()
    if not agenda._get(tid):
        raise HTTPException(404, "No encontré esa tarea.")
    if estado == "hecho":
        return {"texto": agenda.marcar(tid, "hecho")}
    agenda._upd(tid, estado="pendiente")
    return {"texto": "Listo."}


@router.delete("/{tid}")
def borrar(tid: int):
    agenda.init()
    if not agenda._get(tid):
        raise HTTPException(404, "No encontré esa tarea.")
    return {"texto": agenda.marcar(tid, "descartado")}
