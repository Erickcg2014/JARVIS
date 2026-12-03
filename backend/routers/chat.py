"""
backend/routers/chat.py — Chat con Jarvis

Orden de atención (lo rápido primero, sin gastar tokens):
  1. Bienestar: "SOS", "días limpio", "recaí", "me voy a dormir"
     Registro rápido: "fui al gym", "ayer lavé la losa", "estudié inglés 1 h"
     Lecturas: "lectura de hoy", "evangelio de hoy", "lectura sobre la ira"
  2. Modos y filtro: "modo estudio datacamp", "termina el modo", "activa el filtro"
  3. Música y radio: "actívame", "pon la radio", "pausa"
  0. Personas: «gracias, Jarvis» / «eso es todo» (cierra la conversación), invitados y familia.
     Con invitados presentes solo se atienden rutas públicas y la IA va en modo invitado.
  4. IA con memoria y herramientas: todo lo demás ("crea un objetivo", "¿cómo voy?"…)

Cada mensaje queda medido (ruta, tiempos, herramientas, tokens). Con la cabecera
X-Jarvis-Prueba: 1 las acciones se simulan (lo usa la batería de pruebas).
"""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..services import (ai_service, bienestar_service, crecimiento_service, metricas, modes_service, music_service,
                        actas_service, finanzas_atajos, identidad, pc_atajos, personas_service, dichos, actividades_gba, horario_atajos, estudio_service, registro_rapido, reunion_service,
                        voz_service, agente_dev, errores, nextdns_service)

from ..services import pc_puente
from ..services import tarde_familia
from ..services import agenda
from ..services.seguridad import ROL

router = APIRouter(prefix="/chat", tags=["chat"])

import re as _re
from ..services.music_service import norm as metricas_norm

# Órdenes que necesitan el PC encendido (si está apagado se responde al instante, sin gastar IA)
PIDE_PC = _re.compile(r"^(?:oye |hey )?(?:jarvis )?(?:abre|abreme|abrir|ejecuta|lanza|inicia la rutina|corre la rutina|"
                      r"graba|empieza a grabar|reunion\b|(?:ya )?(?:termin|acab|finaliz|deten|para\b|parar|corta|fin de)\w* "
                      r"(?:(?:de|con) )?(?:(?:la|el) )?(?:reunion|grabacion|grabar)|(?:haz|hazme|genera|prepara) (?:el |un )?acta|"
                      r"cierra|preguntale a claude|(?:pidele|pide|encargale|encarga|dile) al agente|agente (?:aplicar|cambios|descartar) |"
                      r"(?:que esta haciendo|que hace|como va|estado del|cancela la tarea del) (?:el )?agente|"
                      r"haz commit|haz push|realiza la cuenta de cobro|anota en gba|gba\s*:)")

ATAJOS = [
    ("agenda", agenda.manejar),                 # recordatorios, tareas, actividades y eventos (+ respuestas «a las 10»)
    ("tarde_familia", tarde_familia.manejar),   # «mañana en la tarde comparto con mi mamá» (va antes que personas)
    ("personas", personas_service.manejar),   # «gracias, Jarvis», invitados y familia (va primero)
    ("identidad", identidad.manejar),
    ("dichos", dichos.manejar),               # «guarda este dicho: …» · «dime un dicho»
    ("gba", actividades_gba.manejar),         # «anota en GBA: …» · «realiza la cuenta de cobro» · correo semanal
    ("reunion", reunion_service.manejar),
    ("agente", agente_dev.manejar),           # «pídele al agente que…» · botones Aplicar / Descartar (en el PC)
    ("errores", errores.manejar),             # «¿qué errores hubo hoy?» · «revisa los errores»
    ("celular", nextdns_service.manejar),     # «bloquea el celular por 2 horas» · «¿cómo está el celular?»
    ("estudio", estudio_service.manejar),       # franjas («en esta franja voy a estudiar…»), Coursera, refuerzos
    ("bienestar", bienestar_service.manejar),
    ("registro", registro_rapido.manejar),
    ("pc", pc_atajos.manejar),
    ("finanzas", finanzas_atajos.manejar),
    ("actas", actas_service.manejar),
    ("lecturas", crecimiento_service.manejar),
    ("modos", modes_service.manejar),
    ("horario", horario_atajos.manejar),       # «acabo de despertarme» · «comenzaré con inglés» · «mañana no trabajo»
    ("musica", music_service.manejar),
]

# Con invitados presentes solo se atiende lo que no expone la vida privada del señor Erick.
PUBLICOS_CON_INVITADOS = {"personas", "identidad", "dichos", "lecturas", "musica"}


class ChatRequest(BaseModel):
    mensaje: str
    historial: list = []
    origen: str = "pc"            # pc | movil | telegram
    usar_memoria: bool = True     # False para pedidos sueltos (versículo, motivación)


def _separar_voz(r: dict) -> dict:
    """Las [etiquetas] de voz van solo en "voz"; el texto del chat y de Telegram sale limpio."""
    texto = _re.sub(r"(\bm)\.\.", r"\1.", r.get("respuesta") or "")    # «7:30 a. m..» → «7:30 a. m.»
    if not voz_service.tiene_etiquetas(texto):
        return {**r, "respuesta": texto} if "respuesta" in r else r
    return {**r, "respuesta": voz_service.quitar_etiquetas(texto), "voz": r.get("voz") or texto}


@router.post("/")
async def send_message(req: ChatRequest, request: Request):
    prueba = request.headers.get("x-jarvis-prueba") == "1"
    token = metricas.activar_prueba(prueba)
    metricas.iniciar(req.mensaje, req.origen)
    try:
        respuesta = None
        # Telegram es un canal privado: ahí siempre escribe el señor Erick (sin modo invitado en todo el mensaje)
        personas_service.marcar_canal(req.origen)
        if not prueba and ROL != "agente":
            try:                                   # el señor está presente: se acaba el silencio de los avisos
                from ..services import horario_service
                horario_service.marcar_interaccion()
            except Exception as e:
                print(f"⚠️ No pude marcar la interacción: {e!r}")
        invitados = personas_service.modo_invitado()
        if invitados:
            personas_service.tocar_invitados()
        candidatos = [(n, m) for n, m in ATAJOS if not (invitados and n not in PUBLICOS_CON_INVITADOS)]
        if ai_service.respuesta_a_pendiente(req.mensaje):
            candidatos = []                        # «sí, continúa» / «no» a una respuesta larga: va directo a la IA
        i = 0
        while i < len(candidatos):
            nombre, manejador = candidatos[i]
            if ROL == "servidor" and nombre in pc_puente.ATAJOS_PC:
                # Atajos del PC seguidos → una sola consulta al agente (si el PC está apagado, se saltan)
                grupo = []
                while i < len(candidatos) and candidatos[i][0] in pc_puente.ATAJOS_PC:
                    grupo.append(candidatos[i][0])
                    i += 1
                respuesta = await pc_puente.atajos(grupo, req.mensaje, req.origen, prueba)
                if respuesta:
                    nombre = respuesta.pop("_atajo", grupo[0])
            else:
                respuesta = await manejador(req.mensaje, req.origen)
                i += 1
            if respuesta:
                metricas.marcar_ruta(nombre)
                if req.usar_memoria or invitados:
                    canal = "invitados" if invitados else req.origen
                    ai_service.guardar_turno(req.mensaje, respuesta["respuesta"], canal)
                break
        if (not respuesta and ROL == "servidor" and not pc_puente.en_linea()
                and PIDE_PC.search(metricas_norm(req.mensaje))):
            respuesta = {"respuesta": pc_puente.APAGADO, "accion": None}
            metricas.marcar_ruta("pc")
        if not respuesta:
            metricas.marcar_ruta("ia")
            respuesta = await ai_service.conversar(req.mensaje, req.historial, req.origen,
                                                   req.usar_memoria, invitados=bool(invitados))
        if isinstance(respuesta.get("respuesta"), str):        # «7:30 p. m..» → «7:30 p. m.»
            respuesta["respuesta"] = _re.sub(r"(\bm)\.\.", r"\1.", respuesta["respuesta"])
        respuesta = _separar_voz(respuesta)
        # La voz arranca ya en el servidor (los 2 primeros trozos), mientras la respuesta viaja al navegador.
        # Telegram no habla: ahí no se gasta voz.
        if not prueba and req.origen != "telegram":
            voz_service.adelantar(respuesta.get("voz") or respuesta.get("respuesta") or "")
        info = metricas.terminar()
        return {**respuesta, "_metricas": info} if prueba else respuesta
    except HTTPException as e:
        metricas.terminar(str(e.detail))
        raise
    except Exception as e:
        metricas.terminar(str(e))
        raise
    finally:
        metricas._prueba.reset(token)
