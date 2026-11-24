from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from ..db.database import get_db
from ..db.models import Note

router = APIRouter(prefix="/notes", tags=["notes"])

class NoteCreate(BaseModel):
    contenido: str
    etiquetas: str = ""  # "trabajo,ideas,personal"

@router.get("/")
def get_notes(db: Session = Depends(get_db)):
    return db.query(Note).order_by(Note.creado_en.desc()).all()

@router.post("/")
def create_note(note: NoteCreate, db: Session = Depends(get_db)):
    nueva = Note(contenido=note.contenido, etiquetas=note.etiquetas)
    db.add(nueva)
    db.commit()
    db.refresh(nueva)
    return nueva

@router.delete("/{note_id}")
def delete_note(note_id: int, db: Session = Depends(get_db)):
    note = db.query(Note).filter(Note.id == note_id).first()
    if note:
        db.delete(note)
        db.commit()
    return {"ok": True}