"""
backend/routers/music.py — API de música
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from ..services import music_service as music

router = APIRouter(prefix="/music", tags=["music"])


class PlayRequest(BaseModel):
    id: str | None = None          # id de la lista (activacion, salsa, gym…)
    texto: str | None = None       # o una frase: "pon mi playlist gym en aleatorio"
    aleatorio: bool = False
    cancion: str | None = None
    origen: str = "pc"             # pc = abre en el PC | movil / telegram = solo devuelve la URL


class NuevaPlaylist(BaseModel):
    nombre: str
    url: str
    frases: list[str] = []


class AbrirRequest(BaseModel):
    url: str


@router.get("/")
def listar():
    return [
        {"id": l["id"], "nombre": l["nombre"], "tipo": l["tipo"], "frases": l.get("frases", [])}
        for l in music.todas_las_listas()
    ]


@router.post("/play")
async def play(req: PlayRequest):
    if req.id:
        return await music.reproducir(req.id, req.origen, req.aleatorio, req.cancion)
    if req.texto:
        r = await music.manejar(req.texto, req.origen)
        if r:
            return r
    raise HTTPException(400, "No entendí qué música poner.")


@router.post("/abrir")
def abrir(req: AbrirRequest):
    """Abre en el PC una URL de YouTube (lo usa el botón de Telegram)."""
    if not music.es_url_youtube(req.url):
        raise HTTPException(400, "Solo se permiten enlaces de YouTube.")
    return {"ok": music.abrir_en_pc(req.url)}


@router.post("/control/{accion}")
def control(accion: str):
    if accion not in ("pausa", "siguiente", "anterior"):
        raise HTTPException(400, "Acción no válida: usa pausa, siguiente o anterior.")
    return {"ok": music.tecla_multimedia(accion)}


@router.post("/playlists")
async def agregar(p: NuevaPlaylist):
    try:
        nueva = music.agregar_playlist(p.nombre, p.url, p.frases)
    except ValueError as e:
        raise HTTPException(400, str(e))
    canciones = await music.canciones_de({**nueva, "tipo": "playlist"}, refrescar=True)
    return {**nueva, "canciones": len(canciones)}


@router.delete("/playlists/{id_lista}")
def quitar(id_lista: str):
    if not music.quitar_playlist(id_lista):
        raise HTTPException(404, "No existe esa playlist.")
    return {"ok": True}


@router.get("/playlists/{id_lista}/canciones")
async def canciones(id_lista: str, refrescar: bool = False):
    lista = music.buscar_lista(id_lista)
    if not lista:
        raise HTTPException(404, "No existe esa lista.")
    return await music.canciones_de(lista, refrescar)