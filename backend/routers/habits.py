from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from ..db.database import get_db
from ..db.models import Habit
from datetime import datetime, date

router = APIRouter(prefix="/habits", tags=["habits"])

class HabitCreate(BaseModel):
    nombre: str

@router.get("/")
def get_habits(db: Session = Depends(get_db)):
    return db.query(Habit).all()

@router.post("/")
def create_habit(habit: HabitCreate, db: Session = Depends(get_db)):
    nuevo = Habit(nombre=habit.nombre)
    db.add(nuevo)
    db.commit()
    db.refresh(nuevo)
    return nuevo

@router.post("/{habit_id}/check")
def check_habit(habit_id: int, db: Session = Depends(get_db)):
    """Registra que el hábito se cumplió hoy. Suma racha si fue ayer."""
    habit = db.query(Habit).filter(Habit.id == habit_id).first()
    if not habit:
        return {"error": "Hábito no encontrado"}

    hoy = date.today()
    ultimo = habit.ultimo_registro.date() if habit.ultimo_registro else None

    if ultimo == hoy:
        return {"mensaje": "Ya registrado hoy", "racha": habit.racha}

    if ultimo == hoy.__class__.fromordinal(hoy.toordinal() - 1):
        habit.racha += 1  # día consecutivo
    else:
        habit.racha = 1   # racha reiniciada

    habit.ultimo_registro = datetime.utcnow()
    db.commit()
    return {"mensaje": "Hábito registrado ✓", "racha": habit.racha}

@router.delete("/{habit_id}")
def delete_habit(habit_id: int, db: Session = Depends(get_db)):
    habit = db.query(Habit).filter(Habit.id == habit_id).first()
    if habit:
        db.delete(habit)
        db.commit()
    return {"ok": True}