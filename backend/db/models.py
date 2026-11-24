from sqlalchemy import Column, Integer, String, Boolean, DateTime, Text
from sqlalchemy.ext.declarative import declarative_base
from datetime import datetime

Base = declarative_base()

class Task(Base):
    __tablename__ = "tasks"
    id          = Column(Integer, primary_key=True)
    titulo      = Column(String(200), nullable=False)
    descripcion = Column(Text, default="")
    estado      = Column(String(20), default="pendiente")  # pendiente/en_progreso/hecho
    prioridad   = Column(String(10), default="media")      # alta/media/baja
    fecha_limite= Column(DateTime, nullable=True)
    creado_en   = Column(DateTime, default=datetime.utcnow)

class Note(Base):
    __tablename__ = "notes"
    id        = Column(Integer, primary_key=True)
    contenido = Column(Text, nullable=False)
    etiquetas = Column(String(200), default="")
    creado_en = Column(DateTime, default=datetime.utcnow)

class Reminder(Base):
    __tablename__ = "reminders"
    id        = Column(Integer, primary_key=True)
    mensaje   = Column(String(300), nullable=False)
    hora      = Column(String(5))   # "08:00"
    dias      = Column(String(50), default="lun,mar,mie,jue,vie")
    activo    = Column(Boolean, default=True)

class Habit(Base):
    __tablename__ = "habits"
    id        = Column(Integer, primary_key=True)
    nombre    = Column(String(100), nullable=False)
    racha     = Column(Integer, default=0)
    ultimo_registro = Column(DateTime, nullable=True)