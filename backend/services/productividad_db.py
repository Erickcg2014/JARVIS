"""
backend/services/productividad_db.py — Base de datos de productividad (Fase 6.5)

SQLite propia (backend/data/productividad.db), separada de jarvis.db para no tocar
las tablas que ya tienes. Guarda: objetivos, registros de avance, horario, estado
diario de los bloques, conversación compartida (app + Telegram), memoria de largo
plazo y el contador de días limpio.
"""
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, date, timedelta, timezone
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DB_PATH = DATA_DIR / "productividad.db"
try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("America/Bogota")
except Exception:                       # Windows sin el paquete tzdata
    TZ = timezone(timedelta(hours=-5), "America/Bogota")   # Colombia no cambia de horario

_lock = threading.Lock()

ESQUEMA = """
CREATE TABLE IF NOT EXISTS objetivos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre      TEXT NOT NULL,
    tipo        TEXT NOT NULL CHECK (tipo IN ('veces', 'horas', 'diario')),
    meta        REAL NOT NULL,          -- veces/semana | horas/semana | minutos/día
    dias        TEXT NOT NULL DEFAULT '0,1,2,3,4,5,6',   -- días que cuentan (0 = lunes)
    categoria   TEXT DEFAULT '',
    frases      TEXT DEFAULT '[]',      -- palabras para reconocerlo al registrar
    activo      INTEGER NOT NULL DEFAULT 1,
    creado      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS registros (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    objetivo_id  INTEGER NOT NULL REFERENCES objetivos(id) ON DELETE CASCADE,
    fecha        TEXT NOT NULL,         -- YYYY-MM-DD
    cantidad     REAL NOT NULL,         -- veces: 1 | horas: horas | diario: minutos
    nota         TEXT DEFAULT '',
    origen       TEXT DEFAULT '',
    creado       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_registros_fecha ON registros(fecha);

CREATE TABLE IF NOT EXISTS bloques (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    titulo       TEXT NOT NULL,
    objetivo_id  INTEGER REFERENCES objetivos(id) ON DELETE SET NULL,
    dias         TEXT NOT NULL DEFAULT '0,1,2,3,4,5,6',
    hora         TEXT NOT NULL,         -- HH:MM
    duracion     INTEGER NOT NULL,      -- minutos
    modo         TEXT DEFAULT 'estudio',
    activo       INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS bloques_dia (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    bloque_id    INTEGER REFERENCES bloques(id) ON DELETE CASCADE,
    fecha        TEXT NOT NULL,
    titulo       TEXT NOT NULL,
    objetivo_id  INTEGER,
    hora         TEXT NOT NULL,         -- hora vigente (cambia si se reprograma o pospone)
    hora_plan    TEXT NOT NULL,         -- hora original planeada
    inicio_real  TEXT,                  -- HH:MM en que de verdad empezó
    duracion     INTEGER NOT NULL,
    modo         TEXT DEFAULT 'estudio',
    estado       TEXT NOT NULL DEFAULT 'pendiente',
        -- pendiente | pospuesto | iniciado | hecho | parcial | reprogramado | reemplazado | omitido
    motivo       TEXT DEFAULT '',
    posposiciones INTEGER DEFAULT 0,
    avisos       INTEGER DEFAULT 0,     -- 0 nada · 1 aviso de inicio · 2 plan B enviado
    actualizado  TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_bloque_dia ON bloques_dia(bloque_id, fecha) WHERE bloque_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS conversacion (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    rol       TEXT NOT NULL,            -- user | assistant
    contenido TEXT NOT NULL,
    canal     TEXT DEFAULT '',
    creado    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memoria (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    hecho   TEXT NOT NULL,
    creado  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS limpio (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    evento   TEXT NOT NULL,             -- inicio | recaida | victoria
    fecha    TEXT NOT NULL,             -- ISO con hora
    nota     TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS ajustes (
    clave  TEXT PRIMARY KEY,
    valor  TEXT
);
"""


def ahora() -> datetime:
    return datetime.now(TZ)


def hoy() -> date:
    return ahora().date()


def _conectar() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


@contextmanager
def db():
    with _lock:
        con = _conectar()
        try:
            yield con
            con.commit()
        finally:
            con.close()


def init():
    with db() as con:
        con.executescript(ESQUEMA)


def filas(sql: str, params: tuple = ()) -> list[dict]:
    with db() as con:
        return [dict(r) for r in con.execute(sql, params).fetchall()]


def fila(sql: str, params: tuple = ()) -> dict | None:
    r = filas(sql, params)
    return r[0] if r else None


def ejecutar(sql: str, params: tuple = ()) -> int:
    with db() as con:
        cur = con.execute(sql, params)
        return cur.lastrowid


def ajuste(clave: str, defecto=None):
    r = fila("SELECT valor FROM ajustes WHERE clave = ?", (clave,))
    return json.loads(r["valor"]) if r else defecto


def guardar_ajuste(clave: str, valor):
    ejecutar("INSERT INTO ajustes (clave, valor) VALUES (?, ?) "
             "ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor",
             (clave, json.dumps(valor, ensure_ascii=False)))