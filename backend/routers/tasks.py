from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from ..db.database import get_db
from ..db.models import Task
from typing import Optional
from datetime import datetime

router = APIRouter(prefix="/tasks", tags=["tasks"])

class TaskCreate(BaseModel):
    titulo: str
    descripcion: str = ""
    prioridad: str = "media"
    fecha_limite: Optional[str] = None

@router.get("/")
def get_tasks(db: Session = Depends(get_db)):
    return db.query(Task).order_by(Task.creado_en.desc()).all()

@router.post("/")
def create_task(task: TaskCreate, db: Session = Depends(get_db)):
    fecha = datetime.fromisoformat(task.fecha_limite) if task.fecha_limite else None
    nueva = Task(titulo=task.titulo, descripcion=task.descripcion,
                 prioridad=task.prioridad, fecha_limite=fecha)
    db.add(nueva)
    db.commit()
    db.refresh(nueva)
    return nueva

@router.patch("/{task_id}/estado")
def update_estado(task_id: int, estado: str, db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        return {"error": "Tarea no encontrada"}
    task.estado = estado
    db.commit()
    return task

@router.delete("/{task_id}")
def delete_task(task_id: int, db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if task:
        db.delete(task)
        db.commit()
    return {"ok": True}