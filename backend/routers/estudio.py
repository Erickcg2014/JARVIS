"""
backend/routers/estudio.py — Fase ESTUDIO: rutas de estudio (CSV), fuentes con pago y avance
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services import estudio_service as est
from ..services import productividad_db as pdb

router = APIRouter(prefix="/estudio", tags=["estudio"])


class Importacion(BaseModel):
    texto: str                     # contenido del CSV (la app lo lee del archivo; Telegram lo descarga)
    ruta: str | None = None        # nombre de la ruta si el CSV no trae la columna «plan»
    aplicar: bool = False          # False = vista previa; True = aplicar


class Fuente(BaseModel):
    fuente: str                    # Coursera, Udemy…
    accion: str = "activar"        # activar | pausar
    meses: int | None = None
    ruta: str | None = None


class Papel(BaseModel):
    papel: str                     # principal | secundaria | complemento | en_cola | pausada | terminada


class Marca(BaseModel):
    estado: str                    # hecho | en_curso | pendiente
    avance: str = ""


@router.get("/rutas")
def rutas():
    est.init()
    return {"rutas": est.rutas(), "texto": est.resumen_texto()}


@router.get("/rutas/{ruta_id}")
def ruta(ruta_id: int):
    est.init()
    r = est.arbol(ruta_id)
    if not r:
        raise HTTPException(404, "Ruta no encontrada")
    return r


@router.post("/importar")
def importar(body: Importacion):
    est.init()
    try:
        return est.importar(body.texto, body.ruta, body.aplicar)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/importar/pendiente")
def importar_pendiente(body: Importacion):
    """Telegram: guarda el CSV recibido para aplicarlo cuando el señor toque «Aplicar»."""
    est.init()
    try:
        r = est.importar(body.texto, body.ruta, False)
    except ValueError as e:
        raise HTTPException(400, str(e))
    pdb.guardar_ajuste("estudio_import_pendiente", {"texto": body.texto, "ruta": body.ruta})
    return r


@router.post("/importar/confirmar")
def importar_confirmar():
    p = pdb.ajuste("estudio_import_pendiente")
    if not p:
        raise HTTPException(404, "No hay ningún CSV pendiente")
    pdb.guardar_ajuste("estudio_import_pendiente", None)
    return est.importar(p["texto"], p.get("ruta"), True)


@router.post("/fuentes")
def fuente(body: Fuente):
    est.init()
    if body.accion == "pausar":
        return {"texto": est.pausar_fuente(body.fuente)}
    return {"texto": est.activar_fuente(body.fuente, body.meses, body.ruta)}


@router.post("/rutas/{ruta_id}/papel")
def papel(ruta_id: int, body: Papel):
    r = pdb.fila("SELECT nombre FROM estudio_rutas WHERE id = ?", (ruta_id,))
    if not r:
        raise HTTPException(404, "Ruta no encontrada")
    return {"texto": est.cambiar_papel(r["nombre"], body.papel)}


@router.post("/bloques/{bloque_id}")
def marcar(bloque_id: int, body: Marca):
    """Desde la página «Plan de estudio»: hecho (queda en la bitácora y se reacomodan las franjas), en curso
    o pendiente (deshacer)."""
    from ..services import estudio_avance as _av
    _av.init()
    antes = pdb.fila("SELECT * FROM estudio_bloques WHERE id = ?", (bloque_id,))
    if not antes or body.estado not in ("hecho", "en_curso", "pendiente"):
        raise HTTPException(400, "Bloque o estado no válido")
    if body.estado == "hecho":
        _av._hecho(antes)
    else:
        est.marcar(bloque_id, body.estado, body.avance)
        if body.estado == "pendiente":
            pdb.ejecutar("UPDATE estudio_bloques SET horas_hechas = 0, sesiones_hechas = 0, avance = '' WHERE id = ?",
                         (bloque_id,))
            _av.bitacora("avance", f"{antes['modulo']} → {antes['bloque']} · vuelve a pendiente", antes["ruta_id"],
                         bloque_id)
        elif body.avance:
            _av.bitacora("avance", f"{antes['modulo']} → {antes['bloque']} · {body.avance}", antes["ruta_id"], bloque_id)
    _av._reacomodar()
    return pdb.fila("SELECT * FROM estudio_bloques WHERE id = ?", (bloque_id,))


# ── Etapas 2 y 3: franjas, proyectos, intensidad, recall y refuerzos ─────

from datetime import date as _date, timedelta

from ..services import estudio_franjas as fr


class CambioFranja(BaseModel):
    tipo: str                      # trabajo | estudio
    ruta: str | None = None        # para estudio: DataCamp, Backend, Servidores…
    proyecto: str | None = None    # para trabajo: SolidarIA…


class Texto(BaseModel):
    texto: str


class Nivel(BaseModel):
    nivel: str                     # normal | intenso | maximo


@router.get("/franjas")
def franjas(fecha: str | None = None):
    """Las franjas de un día (por defecto hoy) con su tipo, ruta y lo que toca estudiar."""
    fr.init()
    d = _date.fromisoformat(fecha) if fecha else pdb.hoy()
    franjas = [{**f, "pre_almuerzo": fr.es_pre_almuerzo(f)} for f in fr._franjas(d)]
    return {"fecha": d.isoformat(), "franjas": franjas, "resumen": fr.para_hoy(d, con_botones=False)["texto"],
            "meta_semanal": fr.meta_semanal(), "intensidad": fr.intensidad(),
            "descansos_restantes": fr.descansos_restantes(d)}


@router.post("/franjas/{bd_id}/descanso")
def descanso(bd_id: int):
    """☕ Descanso antes del almuerzo (botón del aviso de las 12 m.)."""
    fr.init()
    return {"texto": fr.tomar_descanso(bd_id)}


@router.post("/franjas/{bd_id}")
async def cambiar_franja(bd_id: int, c: CambioFranja):
    fr.init()
    f = pdb.fila("SELECT * FROM bloques_dia WHERE id = ? AND clave = 'trabajo'", (bd_id,))
    if not f:
        raise HTTPException(404, "Esa franja ya no está en el horario.")
    if c.tipo == "descanso":                         # la franja antes del almuerzo (2 por semana)
        return {"texto": fr.tomar_descanso(bd_id), "franja": pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bd_id,))}
    if c.tipo not in ("trabajo", "estudio"):
        raise HTTPException(400, "tipo debe ser trabajo, estudio o descanso")
    ruta = est.ruta_por_nombre(c.ruta) if c.ruta else None
    texto = fr._elegir(f, c.tipo, ruta=ruta, proyecto=(c.proyecto or "").strip())   # también actualiza el calendario
    return {"texto": texto, "franja": pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bd_id,))}


@router.post("/reasignar")
async def reasignar():
    """Vuelve a repartir las franjas de hoy al domingo (tras cambiar rutas, fuentes o la intensidad)."""
    d = pdb.hoy()
    ids = await fr.asignar_y_sincronizar(*fr.semana_desde(d))
    return {"cambiadas": len(ids)}


@router.get("/proyectos")
def proyectos():
    fr.init()
    return {"proyectos": fr.proyectos()}


@router.post("/proyectos")
def nuevo_proyecto(t: Texto):
    fr.init()
    return {"texto": fr.agregar_proyecto(t.texto), "proyectos": fr.proyectos()}


@router.post("/intensidad")
def intensidad(n: Nivel):
    fr.init()
    return {"texto": fr.cambiar_intensidad(n.nivel)}


@router.get("/manana")
def mensaje_manana():
    """Vista previa del mensaje de las 7:45 a. m. (recall + «Para hoy tiene…»)."""
    return fr.mensaje_manana() or {"texto": "Hoy no es día laboral: no hay mensaje de recall.", "botones": []}


@router.post("/recall/{accion}")
def recall(accion: str):
    fr.init()
    if accion not in ("ok", "saltar", "fallo"):
        raise HTTPException(400, "accion: ok | saltar | fallo")
    return {"texto": fr.recall(accion)}


@router.get("/refuerzos")
def refuerzos():
    fr.init()
    return {"refuerzos": fr.refuerzos_pendientes()}


@router.post("/refuerzos")
def nuevo_refuerzo(t: Texto):
    fr.init()
    return {"texto": fr.agregar_refuerzo(t.texto)}


@router.post("/refuerzos/{ref_id}/hecho")
def refuerzo_hecho(ref_id: int):
    fr.init()
    return {"texto": fr.reforzado(ref_id)}


# ── Etapa 4: guía de microbloques («Ahora») ───────────────

from ..services import estudio_guia as guia


class NivelIA(BaseModel):
    nivel: str                     # A aprender | B entender | C trámite


@router.get("/ahora")
def ahora():
    """Franja en curso (o la próxima): protocolo, microbloque actual con lo que le queda y lo que sigue."""
    guia.init()
    return guia.ahora()


def _franja(bd_id: int) -> dict:
    f = pdb.fila("SELECT * FROM bloques_dia WHERE id = ? AND clave = 'trabajo'", (bd_id,))
    if not f:
        raise HTTPException(404, "Esa franja ya no está en el horario.")
    return f


@router.get("/franjas/{bd_id}/guia")
def guia_de(bd_id: int):
    guia.init()
    return guia.estado(_franja(bd_id))


@router.post("/franjas/{bd_id}/siguiente")
def siguiente_paso(bd_id: int):
    guia.init()
    return {"texto": guia.siguiente_paso(_franja(bd_id))}


@router.post("/franjas/{bd_id}/nivel")
def nivel(bd_id: int, n: NivelIA):
    guia.init()
    return {"texto": guia.poner_nivel(_franja(bd_id), n.nivel)}


# ── Etapa 5: avance confirmado, bitácora y conceptos pendientes ─────

from ..services import estudio_avance as av


class Termine(BaseModel):
    unidad: str = "capitulo"       # capitulo | sesion | modulo | curso
    n: int = 1                     # «terminé 2 capítulos»
    nombre: str | None = None      # un capítulo por su nombre


class Avance(BaseModel):
    texto: str                     # «hasta dónde llegó»: una lección o un capítulo


@router.post("/franjas/{bd_id}/termine")
def termine(bd_id: int, t: Termine):
    """«Terminé el capítulo» (franja de estudio): marca hecho y dice qué sigue."""
    _franja(bd_id)
    if t.unidad not in ("capitulo", "sesion", "modulo", "curso"):
        raise HTTPException(400, "unidad: capitulo | sesion | modulo | curso")
    return {"texto": av.termine(t.unidad, max(1, t.n), "", t.nombre or "", franja_id=bd_id)}


@router.post("/franjas/{bd_id}/avance")
def avance(bd_id: int, a: Avance):
    """«Avancé hasta…» (avance parcial)."""
    _franja(bd_id)
    return {"texto": av.avance_hasta(a.texto)}


@router.post("/franjas/{bd_id}/terminar")
def terminar(bd_id: int):
    """«Terminé» de una franja de trabajo."""
    _franja(bd_id)
    return {"texto": av.terminar_franja(bd_id)}


@router.get("/conceptos")
def conceptos():
    av.init()
    return {"pendientes": av.conceptos_pendientes()}


@router.post("/conceptos")
def nuevo_concepto(t: Texto):
    return {"texto": av.concepto(t.texto)}


@router.post("/conceptos/{cid}/resuelto")
def concepto_resuelto(cid: int):
    av.init()
    c = pdb.fila("SELECT concepto FROM estudio_conceptos WHERE id = ?", (cid,))
    if not c:
        raise HTTPException(404, "No encontré ese concepto.")
    return {"texto": av.resolver(c["concepto"])}


@router.get("/bitacora")
def bitacora(desde: str | None = None, hasta: str | None = None):
    av.init()
    h = _date.fromisoformat(hasta) if hasta else pdb.hoy()
    d = _date.fromisoformat(desde) if desde else h - timedelta(days=h.weekday())
    return {"desde": d.isoformat(), "hasta": h.isoformat(),
            "entradas": pdb.filas("SELECT * FROM estudio_bitacora WHERE fecha BETWEEN ? AND ? ORDER BY fecha, hora, id",
                                  (d.isoformat(), h.isoformat())),
            "texto": av.texto_bitacora(d, h)}


@router.post("/bitacora")
def nota(t: Texto):
    return {"texto": av.nota(t.texto)}


# ── Etapa 6: cierre semanal, fechas estimadas y notas de voz ─────

from ..services import estudio_cierre as cierre
from ..services import notas_voz as nv


@router.get("/estimados")
def estimados():
    """Fecha estimada de cada ruta (ritmo real de 4 semanas o el planeado)."""
    return {"rutas": cierre.estimados(), "texto": cierre.texto_estimados()}


@router.get("/semana")
def semana(fecha: str | None = None):
    """Resumen de la semana de estudio (el del cierre del viernes)."""
    return {"texto": cierre.resumen_semana(_date.fromisoformat(fecha) if fecha else None)}


@router.get("/voz")
def notas_de_voz():
    nv.init()
    return {"cola": nv.pendientes(), "notas": pdb.filas("SELECT * FROM notas_voz ORDER BY id DESC LIMIT 30")}


@router.get("/voz/{nid}")
def nota_de_voz(nid: int):
    nv.init()
    n = pdb.fila("SELECT * FROM notas_voz WHERE id = ?", (nid,))
    if not n:
        raise HTTPException(404, "No encontré esa nota de voz.")
    return n


@router.post("/voz/{nid}/{que}")
def accion_nota(nid: int, que: str):
    if que not in ("bit", "con", "ok"):
        raise HTTPException(400, "que: bit | con | ok")
    return {"texto": nv.accion(nid, que)}
