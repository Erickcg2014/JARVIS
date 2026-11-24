"""
backend/main.py — versión Fase 3 con WebSocket
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from .db.database import init_db
from .routers import chat, tasks, calendar, notes, habits, reminders
from .routers.websocket import router as ws_router, get_manager
from .services.scheduler import init_scheduler, stop_scheduler, set_notify_callback

app = FastAPI(title="Jarvis API", version="2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def startup():
    init_db()

    # Conectar scheduler → WebSocket
    manager = get_manager()

    async def notify_ws(data: dict):
        await manager.broadcast(data)

    set_notify_callback(notify_ws)
    init_scheduler()
    print("✅ Jarvis backend v2.0 iniciado con WebSocket")


@app.on_event("shutdown")
def shutdown():
    stop_scheduler()


# Routers
app.include_router(ws_router)         # WebSocket en /ws
app.include_router(chat.router)
app.include_router(tasks.router)
app.include_router(calendar.router)
app.include_router(notes.router)
app.include_router(habits.router)
app.include_router(reminders.router)


@app.get("/")
def root():
    return {"status": "Jarvis online", "version": "2.0"}