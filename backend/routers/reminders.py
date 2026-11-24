from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from ..db.database import get_db
from ..db.models import Reminder
from ..services.scheduler import add_custom_reminder

router = APIRouter(prefix="/reminders", tags=["reminders"])

class ReminderCreate(BaseModel):
    mensaje: str
    hora: str     # "14:30"
    dias: str = "mon-fri"

@router.get("/")
def get_reminders(db: Session = Depends(get_db)):
    return db.query(Reminder).filter(Reminder.activo == True).all()

@router.post("/")
def create_reminder(rem: ReminderCreate, db: Session = Depends(get_db)):
    nuevo = Reminder(mensaje=rem.mensaje, hora=rem.hora, dias=rem.dias)
    db.add(nuevo)
    db.commit()
    db.refresh(nuevo)
    # También lo agrega al scheduler en memoria
    add_custom_reminder(rem.hora, rem.mensaje, rem.dias)
    return nuevo

@router.patch("/{reminder_id}/toggle")
def toggle_reminder(reminder_id: int, db: Session = Depends(get_db)):
    rem = db.query(Reminder).filter(Reminder.id == reminder_id).first()
    if not rem:
        return {"error": "No encontrado"}
    rem.activo = not rem.activo
    db.commit()
    return {"activo": rem.activo}