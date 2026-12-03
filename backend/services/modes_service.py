"""
backend/services/modes_service.py — Modos de trabajo (Fase 6)

"Jarvis, modo estudio"  → música de enfoque + bloqueo firme + Pomodoro 25/5 + no molestar
"modo estudio por 2 horas", "¿cuánto falta?", "termina el modo" → "sí, terminar"
"desactiva el filtro" (con espera de 60 min), "activa el filtro", "estado del filtro"

El modo activo se guarda en data/modo_activo.json: si el backend se reinicia,
el modo continúa donde iba (y el bloqueo se mantiene).
"""
import asyncio
import json
import math
import re
import time
from datetime import datetime
from pathlib import Path

from . import blocker
from . import music_service
from .music_service import norm, _contiene
from .metricas import es_prueba

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
MODOS = DATA_DIR / "modos.json"
ACTIVO = DATA_DIR / "modo_activo.json"
SESIONES = DATA_DIR / "sesiones.json"

CONFIRMACION_SEG = 90          # tiempo para confirmar "sí, terminar"
INTERVALO_PROCESOS = 5         # cada cuántos segundos revisa apps bloqueadas

_notify = None                 # lo conecta main.py (WebSocket + Telegram)
_tarea_fases: asyncio.Task | None = None
_tarea_procesos: asyncio.Task | None = None
_activo: dict | None = None


def set_notify(fn):
    global _notify
    _notify = fn


async def _avisar(mensaje: str, tipo: str = "modo", botones: list | None = None):
    if _notify:
        try:
            await _notify({"tipo": tipo, "mensaje": mensaje, "botones": botones or []})
        except Exception as e:
            print(f"⚠️ Aviso de modo falló: {e}")


# ════════════════════════════════════════════════════════════
#  Configuración y persistencia
# ════════════════════════════════════════════════════════════

# Modos que trae el código aunque no estén en data/modos.json (ese archivo es del señor y no se toca)
MODOS_FABRICA = [{
    "id": "ajedrez", "nombre": "Ajedrez", "icono": "♟️", "duracion": 60,
    "frases": ["modo ajedrez"],
    "bloqueo": ["redes", "mensajeria", "juegos"],      # YouTube queda libre para los videos de ajedrez
    "no_molestar": True,
    "mensaje_inicio": "Modo ajedrez: YouTube habilitado para sus videos de ajedrez; lo demás bloqueado.",
    "mensaje_fin": "Terminó su sesión de ajedrez. ¡Bien hecho, señor!",
}]


# data/modos.json es del señor y no se toca: sus textos de fábrica se dicen de usted al mostrarlos
USTED = {
    "Modo estudio activado. 25 minutos de enfoque, yo cuido las distracciones 📚":
        "Modo estudio activado. 25 minutos de enfoque, yo cuido las distracciones 📚",
    "Terminaste tu sesión de estudio. ¡Excelente trabajo, Erick!": "Terminó su sesión de estudio. ¡Excelente trabajo, señor!",
    "Modo ejercicio. 45 minutos, ¡a darlo todo! 🔥": "Modo ejercicio. 45 minutos, ¡a darlo todo, señor! 🔥",
    "¡Entreno completado! Hidrátate y estira 💧": "¡Entreno completado! Hidrátese y estire 💧",
    "Modo descanso. Baja el ritmo, desconéctate un rato 🌙": "Modo descanso. Baje el ritmo y desconéctese un rato 🌙",
    "Ya es hora de dormir. Mañana será un gran día. Buenas noches, Erick.":
        "Ya es hora de dormir. Mañana será un gran día. Buenas noches, señor.",
}


def modos() -> list[dict]:
    propios = json.loads(MODOS.read_text(encoding="utf-8"))["modos"]
    ids = {m["id"] for m in propios}
    return propios + [m for m in MODOS_FABRICA if m["id"] not in ids]


def buscar_modo(id_modo: str) -> dict | None:
    return next((m for m in modos() if m["id"] == id_modo), None)


def _guardar():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if _activo:
        ACTIVO.write_text(json.dumps(_activo, ensure_ascii=False, indent=2), encoding="utf-8")
    elif ACTIVO.exists():
        ACTIVO.unlink()


def _registrar_sesion(sesion: dict):
    try:
        historial = json.loads(SESIONES.read_text(encoding="utf-8"))
    except Exception:
        historial = []
    historial.append(sesion)
    SESIONES.write_text(json.dumps(historial[-500:], ensure_ascii=False, indent=2), encoding="utf-8")


# ════════════════════════════════════════════════════════════
#  Plan de fases
# ════════════════════════════════════════════════════════════

def _plan(modo: dict, minutos: int | None) -> list[dict]:
    pomo = modo.get("pomodoro")
    if pomo and minutos and minutos < pomo["enfoque"] + pomo["descanso"]:
        return [{"tipo": "enfoque", "min": minutos, "n": 1, "de": 1}]     # versión corta: un solo bloque
    if pomo:
        ciclos = pomo["ciclos"]
        if minutos:
            ciclos = max(1, math.ceil(minutos / (pomo["enfoque"] + pomo["descanso"])))
        fases = []
        for i in range(1, ciclos + 1):
            fases.append({"tipo": "enfoque", "min": pomo["enfoque"], "n": i, "de": ciclos})
            if i < ciclos:
                largo = i % 4 == 0
                fases.append({"tipo": "descanso_largo" if largo else "descanso",
                              "min": pomo["descanso_largo"] if largo else pomo["descanso"]})
        if minutos:                               # no pasarse del tiempo pedido (p. ej. la franja de 1 h 15 min)
            sobra = sum(f["min"] for f in fases) - int(minutos)
            if sobra > 0 and fases[-1]["min"] - sobra >= 5:
                fases[-1]["min"] -= sobra
        return fases
    return [{"tipo": "bloque", "min": minutos or modo.get("duracion", 60)}]


# ════════════════════════════════════════════════════════════
#  Estado
# ════════════════════════════════════════════════════════════

def _fase_actual(ahora: float | None = None) -> tuple[int, dict, float] | None:
    if not _activo:
        return None
    ahora = ahora or time.time()
    t = _activo["inicio"]
    for i, f in enumerate(_activo["plan"]):
        fin = t + f["min"] * 60
        if ahora < fin:
            return i, f, fin
        t = fin
    return None


def estado() -> dict:
    if not _activo:
        return {"activo": False}
    actual = _fase_actual()
    ahora = time.time()
    if not actual:
        return {"activo": False}
    i, fase, fin_fase = actual
    pomodoros = sum(1 for f in _activo["plan"][:i] if f["tipo"] == "enfoque")
    return {
        "activo": True,
        "id": _activo["id"],
        "nombre": _activo["nombre"],
        "icono": _activo["icono"],
        "fase": fase["tipo"],
        "fase_n": fase.get("n"),
        "fase_de": fase.get("de"),
        "restante_fase_seg": int(fin_fase - ahora),
        "restante_total_seg": int(_activo["fin"] - ahora),
        "fin": _activo["fin"],
        "pomodoros_hechos": pomodoros,
        "bloqueo": bool(_activo["bloqueo"]),
        "esperando_confirmacion": _activo.get("confirmar_hasta", 0) > ahora,
        "confirmado": _activo.get("confirmado", True),
    }


def _fmt_min(seg: float) -> str:
    m = max(0, int(seg + 59) // 60)
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h} h {m} min" if m else f"{h} h"
    return f"{m} min"


def silenciar(tipo: str, mensaje: str) -> bool:
    """No molestar: retiene avisos no urgentes y los entrega al terminar el modo."""
    if _activo and _activo.get("no_molestar") and tipo in ("notificacion", "habito"):
        _activo.setdefault("retenidos", []).append(mensaje)
        _guardar()
        return True
    return False


# ════════════════════════════════════════════════════════════
#  Tareas en segundo plano
# ════════════════════════════════════════════════════════════

async def _correr_fases():
    try:
        while _activo:
            actual = _fase_actual()
            if not actual:
                await terminar(completado=True)
                return
            i, fase, fin_fase = actual

            if _activo.get("fase_anunciada", 0) < i:
                _activo["fase_anunciada"] = i
                _guardar()
                if fase["tipo"] == "enfoque":
                    await _avisar(f"▶️ De vuelta al enfoque ({fase['n']}/{fase['de']}). {fase['min']} minutos, usted puede.")
                elif fase["tipo"] == "descanso_largo":
                    await _avisar(f"☕ Descanso largo de {fase['min']} minutos. Levántese, estire y tome agua.")
                else:
                    await _avisar(f"⏸️ Descanso de {fase['min']} minutos. Despegue los ojos de la pantalla.")

            # Avisos intermedios en modos por bloque (ejercicio, descanso)
            transcurrido_min = (time.time() - _activo["inicio"]) / 60
            for aviso in _activo.get("avisos", []):
                if aviso not in _activo.get("avisos_dados", []) and transcurrido_min >= aviso:
                    _activo.setdefault("avisos_dados", []).append(aviso)
                    _guardar()
                    restante = _activo["fin"] - time.time()
                    await _avisar(f"⏱️ Lleva {aviso} minutos. Quedan {_fmt_min(restante)} 💪")

            await asyncio.sleep(min(15, max(1, fin_fase - time.time())))
    except asyncio.CancelledError:
        pass


async def _vigilar_procesos():
    try:
        while _activo and _activo.get("procesos"):
            cerrados = await asyncio.to_thread(blocker.cerrar_procesos, _activo["procesos"])
            nuevos = [c for c in cerrados if c not in _activo.setdefault("cerrados", [])]
            if nuevos:
                _activo["cerrados"] += nuevos
                _guardar()
                nombres = ", ".join(n.replace(".exe", "") for n in nuevos)
                await _avisar(f"🚫 Cerré {nombres}. Siga enfocado, señor, lo está haciendo bien.")
            await asyncio.sleep(INTERVALO_PROCESOS)
    except asyncio.CancelledError:
        pass


def _lanzar_tareas():
    global _tarea_fases, _tarea_procesos
    _cancelar_tareas()
    _tarea_fases = asyncio.create_task(_correr_fases())
    if _activo and _activo.get("procesos"):
        _tarea_procesos = asyncio.create_task(_vigilar_procesos())


def _cancelar_tareas():
    for t in (_tarea_fases, _tarea_procesos):
        if t and not t.done() and t is not asyncio.current_task():
            t.cancel()


# ════════════════════════════════════════════════════════════
#  Iniciar / terminar
# ════════════════════════════════════════════════════════════

# Lo que Jarvis activa solo (por el horario o por procrastinación) no cuenta como estudio/trabajo
# hasta que el señor confirme que está en eso.
ORIGENES_AUTOMATICOS = {"horario", "procrastinacion"}


async def iniciar(id_modo: str, origen: str = "pc", minutos: int | None = None,
                  objetivo_id: int | None = None, bloque_dia_id: int | None = None,
                  confirmado: bool | None = None) -> dict:
    global _activo
    if confirmado is None:
        confirmado = origen not in ORIGENES_AUTOMATICOS
    modo = buscar_modo(id_modo)
    if not modo:
        return {"respuesta": "No conozco ese modo.", "accion": None}
    if es_prueba():
        extra = f" por {minutos} min" if minutos else ""
        return {"respuesta": f"🧪 Iniciaría el modo {modo['nombre'].lower()}{extra}.", "accion": None,
                "modo": {"activo": False}}

    if _activo:                                   # cambiar de modo: cierra el anterior sin confirmar
        await terminar(completado=False, silencioso=True)

    plan = _plan(modo, minutos)
    inicio = time.time()
    total = sum(f["min"] for f in plan) * 60

    bloqueo = {"ok": True, "procesos": []}
    if modo.get("bloqueo"):
        try:
            bloqueo = await asyncio.to_thread(blocker.bloquear_grupos, modo["bloqueo"]) or {}
        except Exception as e:                       # PC apagado o sin permisos: el modo sigue, sin bloqueo
            print(f"⚠️ No pude aplicar el bloqueo del modo {modo['id']}: {e!r}")
            bloqueo = {}
    if not isinstance(bloqueo, dict):               # el puente puede devolver True/None si el PC no responde
        bloqueo = {}
    bloqueo = {"ok": bloqueo.get("ok", False), "procesos": bloqueo.get("procesos") or []}

    _activo = {
        "id": modo["id"], "nombre": modo["nombre"], "icono": modo.get("icono", "◎"),
        "inicio": inicio, "fin": inicio + total, "plan": plan,
        "bloqueo": modo.get("bloqueo", []), "procesos": bloqueo["procesos"],
        "no_molestar": modo.get("no_molestar", False),
        "avisos": modo.get("avisos", []), "fase_anunciada": 0, "retenidos": [],
        "objetivo_id": objetivo_id, "bloque_dia_id": bloque_dia_id,
        "confirmado": confirmado, "confirmado_desde": inicio if confirmado else None,
    }
    _guardar()
    _lanzar_tareas()
    if modo.get("bloqueo"):                          # el celular también (NextDNS), mientras dure el modo
        try:
            from . import nextdns_service
            await nextdns_service.aplicar("modo", nextdns_service.DISTRACCIONES, int(total // 60) + 1)
        except Exception as e:
            print(f"⚠️ Celular: {e!r}")
    if bloqueo["procesos"]:
        await asyncio.to_thread(blocker.cerrar_procesos, bloqueo["procesos"])

    # Música del modo (con respaldo si la lista no existe)
    accion_musica = None
    id_musica = modo.get("musica")
    if id_musica and not music_service.buscar_lista(id_musica):
        id_musica = modo.get("musica_respaldo")
    if id_musica and music_service.buscar_lista(id_musica):
        r = await music_service.reproducir(id_musica, origen)
        accion_musica = r.get("accion")

    texto = USTED.get(modo.get("mensaje_inicio") or "", modo.get("mensaje_inicio")) or f"Modo {modo['nombre']} activado."
    if minutos:
        n = sum(1 for f in plan if f["tipo"] == "enfoque")
        detalle = f"{n} pomodoro{'s' if n != 1 else ''}, unos {_fmt_min(total)}" if n else _fmt_min(total)
        cola = re.sub(r"^\d+ minutos[^,.!]*[,.]?\s*", "", texto.split(". ", 1)[-1])
        cola = re.sub(r"^([¡¿]?)(\w)", lambda m: m.group(1) + m.group(2).upper(), cola)
        texto = f"Modo {modo['nombre'].lower()} activado: {detalle}. " + cola
    if objetivo_id:
        from . import objetivos_service
        o = objetivos_service.obtener(objetivo_id)
        if o:
            texto += (f" 🎯 El tiempo se suma a {o['nombre']}." if confirmado else
                      f" 🎯 El tiempo se suma a {o['nombre']} cuando me confirme que está en eso.")
    if modo.get("bloqueo") and not bloqueo["ok"]:
        texto += (" ⚠️ No pude bloquear las páginas porque el backend no corre como "
                  "administrador. Ábralo con start-jarvis.bat.")
    return {"respuesta": texto, "accion": accion_musica, "modo": estado()}


async def pedir_terminar() -> dict:
    """Primer paso: si el modo es de enfoque y no ha terminado, pide confirmación."""
    if es_prueba():
        return {"respuesta": "🧪 Pediría confirmación para terminar el modo.", "accion": {"tipo": "confirmar_fin"}}
    if not _activo:
        return {"respuesta": "No hay ningún modo activo.", "accion": None}
    if not _activo["bloqueo"]:
        return await terminar(completado=False)

    _activo["confirmar_hasta"] = time.time() + CONFIRMACION_SEG
    _guardar()
    restante = _fmt_min(_activo["fin"] - time.time())
    return {
        "respuesta": (f"Le quedan {restante} de {_activo['nombre'].lower()}. "
                      "Ya llegó lejos, señor, ¿seguro que quiere parar? "
                      "Si es así, diga «sí, terminar»."),
        "accion": {"tipo": "confirmar_fin"},
        "modo": estado(),
    }


async def confirmar_terminar() -> dict:
    if es_prueba():
        return {"respuesta": "🧪 Terminaría el modo.", "accion": None}
    if not _activo:
        return {"respuesta": "No hay ningún modo activo.", "accion": None}
    if _activo.get("confirmar_hasta", 0) < time.time() and _activo["bloqueo"]:
        return await pedir_terminar()
    return await terminar(completado=False)


async def terminar(completado: bool, silencioso: bool = False) -> dict:
    global _activo
    if not _activo:
        return {"respuesta": "No hay ningún modo activo.", "accion": None}

    sesion = _activo
    _activo = None
    _guardar()
    _cancelar_tareas()
    if sesion["bloqueo"]:
        await asyncio.to_thread(blocker.desbloquear_enfoque)
        try:
            from . import nextdns_service
            await nextdns_service.quitar("modo")
        except Exception as e:
            print(f"⚠️ Celular: {e!r}")

    ahora = time.time()
    enfoque_seg, pomodoros = _enfoque(sesion, sesion["inicio"], ahora)
    minutos = int(enfoque_seg // 60)
    confirmado = sesion.get("confirmado", True)          # sesiones viejas (antes de este cambio): confirmadas
    if confirmado and sesion.get("confirmado_desde") and sesion["confirmado_desde"] > sesion["inicio"]:
        minutos_cuenta = int(_enfoque(sesion, sesion["confirmado_desde"], ahora)[0] // 60)
    else:
        minutos_cuenta = minutos

    _registrar_sesion({
        "modo": sesion["id"], "completado": completado,
        "inicio": datetime.fromtimestamp(sesion["inicio"]).isoformat(timespec="minutes"),
        "fin": datetime.fromtimestamp(ahora).isoformat(timespec="minutes"),
        "minutos_enfoque": minutos if confirmado else 0, "pomodoros": pomodoros,
    })

    # Avance del objetivo y del bloque del horario: solo si el señor confirmó que estaba en eso
    botones = []
    try:
        from . import horario_service
        if confirmado:
            avance = horario_service.registrar_fin_de_modo(sesion.get("objetivo_id"), sesion.get("bloque_dia_id"),
                                                           minutos_cuenta, completado)

        else:
            avance = horario_service.registrar_sin_confirmar(sesion.get("bloque_dia_id"), minutos)
            bd = sesion.get("bloque_dia_id")
            if bd and minutos >= 5:
                avance += " ¿Sí estuvo en eso? Si fue solo una parte, dígame cuánto."
                botones = [[{"texto": f"✅ Sí, los {minutos} min", "data": f"blq:{bd}:cuenta:{minutos}"},
                            {"texto": "✖️ No", "data": f"blq:{bd}:nocuenta"}]]
    except Exception as e:
        print(f"⚠️ No pude registrar el avance del modo: {e}")
        avance = ""

    modo = buscar_modo(sesion["id"]) or {}
    partes = [USTED.get(modo.get("mensaje_fin", ""), modo.get("mensaje_fin", "Modo terminado.")) if completado and confirmado
              else f"Modo {sesion['nombre'].lower()} terminado."]
    if minutos:
        if not confirmado:
            resumen = f"El modo estuvo activo {_fmt_min(minutos * 60)}"
        elif minutos_cuenta != minutos:
            resumen = f"Desde que me confirmó, se enfocó {_fmt_min(minutos_cuenta * 60)}"
        else:
            resumen = f"Se enfocó {_fmt_min(minutos * 60)}"
        if pomodoros and minutos_cuenta == minutos:
            resumen += f" ({pomodoros} pomodoro{'s' if pomodoros != 1 else ''})"
        partes.append(resumen + "." + (f" {avance}" if avance else ""))
    elif avance:
        partes.append(avance)
    if sesion.get("retenidos"):
        partes.append("Mientras estaba concentrado:\n• " + "\n• ".join(sesion["retenidos"]))
    texto = " ".join(partes[:2]) + ("\n\n" + partes[2] if len(partes) > 2 else "")

    callado = False
    if not confirmado:
        try:
            from . import horario_service
            callado = horario_service.en_silencio()       # no ha respondido: la pregunta espera al reporte
        except Exception:
            pass
    if not silencioso and completado and not callado:
        await _avisar(texto, tipo="notificacion", botones=botones)
    return {"respuesta": texto, "accion": {"tipo": "botones", "botones": botones} if botones else None,
            "modo": {"activo": False}}


def _enfoque(sesion: dict, desde: float, hasta: float) -> tuple[float, int]:
    """Segundos de enfoque (sin descansos) entre `desde` y `hasta`, y pomodoros completos."""
    seg, t, pomodoros = 0.0, sesion["inicio"], 0
    for f in sesion["plan"]:
        fin = t + f["min"] * 60
        if f["tipo"] in ("enfoque", "bloque"):
            seg += max(0, min(hasta, fin) - max(t, desde))
            if f["tipo"] == "enfoque" and hasta >= fin:
                pomodoros += 1
        t = fin
    return seg, pomodoros


def confirmar() -> dict:
    """«Ya estoy estudiando» / botón «Ya estoy»: desde ahora el tiempo del modo cuenta."""
    if not _activo:
        return {"respuesta": "No hay ningún modo activo, señor.", "accion": None}
    if _activo.get("confirmado", True):
        return {"respuesta": f"Perfecto, señor: el tiempo de {_activo['nombre'].lower()} ya está contando.",
                "accion": None, "modo": estado()}
    _activo["confirmado"] = True
    _activo["confirmado_desde"] = time.time()
    _guardar()
    return {"respuesta": f"✅ Anotado, señor: desde ahora cuenta su tiempo de {_activo['nombre'].lower()} "
                         f"(quedan {_fmt_min(_activo['fin'] - time.time())}).", "accion": None, "modo": estado()}


async def restaurar_al_iniciar():
    """Al arrancar el backend: retoma el modo guardado o limpia el bloqueo viejo."""
    global _activo
    try:
        guardado = json.loads(ACTIVO.read_text(encoding="utf-8")) if ACTIVO.exists() else None
    except Exception:
        guardado = None

    if guardado and guardado.get("fin", 0) > time.time():
        _activo = guardado
        if _activo["bloqueo"]:
            await asyncio.to_thread(blocker.bloquear_grupos, _activo["bloqueo"])
        _lanzar_tareas()
        print(f"⏯️ Modo {_activo['nombre']} retomado ({_fmt_min(_activo['fin'] - time.time())} restantes)")
    else:
        _activo = None
        _guardar()
        await asyncio.to_thread(blocker.desbloquear_enfoque)

    # El filtro puede tardar (descarga la lista): corre en segundo plano
    asyncio.create_task(_aplicar_filtro_inicio())


async def _aplicar_filtro_inicio():
    try:
        filtro = await blocker.aplicar_filtro_adulto()
    except Exception as e:
        print(f"⚠️ Filtro adulto: {e}")
        return
    if filtro.get("activo"):
        como = "DNS para familias" if filtro.get("metodo") == "dns" else f"{filtro.get('dominios', 0):,} dominios"
        print(f"🛡️ Filtro de contenido adulto activo ({como})")
    elif not blocker.es_admin():
        print("⚠️ Filtro adulto y bloqueo inactivos: ejecuta el backend como administrador.")


async def detener_al_apagar():
    _cancelar_tareas()


# ════════════════════════════════════════════════════════════
#  Filtro adulto: respuestas para el chat
# ════════════════════════════════════════════════════════════

async def filtro_desactivar() -> dict:
    if es_prueba():
        return {"respuesta": "🧪 Iniciaría la espera para desactivar el filtro.", "accion": None}
    r = await asyncio.to_thread(blocker.pedir_desactivar_filtro)
    textos = {
        "espera_iniciada": (f"Puedo desactivarlo, pero no al instante: empieza una espera de "
                            f"{r.get('minutos')} minutos. Si después de ese tiempo aún lo quiere, "
                            "pídamelo otra vez. Mientras tanto, ¿qué tal si sale de la pantalla un rato, "
                            "una caminata, agua o una llamada? Si le pesa, también podemos hablar. "
                            "Puede decir «mantén el filtro» para cancelar."),
        "en_espera": (f"Aún faltan {r.get('minutos')} minutos de espera. Este impulso suele pasar; "
                      "cambie de ambiente un momento. Diga «mantén el filtro» si prefiere dejarlo."),
        "desactivado": "Filtro desactivado. Cuando quiera volver a activarlo, solo dígame «activa el filtro».",
        "ya_desactivado": "El filtro ya está desactivado. Dime «activa el filtro» para encenderlo.",
    }
    return {"respuesta": textos[r["estado"]], "accion": None}


async def filtro_mantener() -> dict:
    if es_prueba():
        return {"respuesta": "🧪 Mantendría el filtro.", "accion": None}
    cancelado = await asyncio.to_thread(blocker.cancelar_desactivar_filtro)
    texto = ("Bien hecho, Erick. El filtro sigue activo 💪" if cancelado
             else "El filtro sigue activo.")
    return {"respuesta": texto, "accion": None}


async def filtro_activar() -> dict:
    if es_prueba():
        return {"respuesta": "🧪 Activaría el filtro.", "accion": None}
    r = await blocker.reactivar_filtro()
    if r.get("activo"):
        como = "DNS para familias" if r.get("metodo") == "dns" else f"{r.get('dominios', 0):,} sitios bloqueados"
        return {"respuesta": f"🛡️ Filtro activado ({como} y búsqueda segura).", "accion": None}
    return {"respuesta": "No pude activar el filtro: el backend debe correr como administrador.", "accion": None}


def filtro_estado_texto() -> dict:
    e = blocker.estado_filtro()
    if e["activo"]:
        como = "DNS para familias en su red" if e.get("metodo") == "dns" else f"{e['dominios']:,} sitios bloqueados"
        texto = f"🛡️ El filtro está activo ({como})."
        if "desactivar_en_min" in e:
            texto += f" Hay una solicitud para desactivarlo: faltan {e['desactivar_en_min']} min de espera."
    else:
        texto = "El filtro está desactivado." + ("" if e["admin"] else " (El backend no corre como administrador.)")
    return {"respuesta": texto, "accion": None}


# ════════════════════════════════════════════════════════════
#  Intenciones desde el chat
# ════════════════════════════════════════════════════════════

FRASES_TERMINAR = ["termina el modo", "terminar el modo", "terminar modo", "termina modo",
                   "salir del modo", "sal del modo", "detener el modo", "deten el modo",
                   "para el modo", "acaba el modo", "finaliza el modo", "quitar el modo", "quita el modo"]
FRASES_CONFIRMAR = ["si terminar", "si termina", "si terminalo", "confirmo", "si salir", "si seguro",
                    "si quiero terminar", "si para", "si detenlo"]
FRASES_ESTADO = ["cuanto falta", "cuanto me falta", "como voy", "estado del modo", "tiempo restante",
                 "cuanto queda", "en que modo estoy"]
FRASES_FILTRO_OFF = ["desactiva el filtro", "desactivar el filtro", "quita el filtro", "quitar el filtro",
                     "apaga el filtro", "apagar el filtro"]
FRASES_FILTRO_MANTENER = ["manten el filtro", "mantener el filtro", "deja el filtro", "no desactives el filtro",
                          "cancela la desactivacion", "mejor no"]
FRASES_FILTRO_ON = ["activa el filtro", "activar el filtro", "reactiva el filtro", "enciende el filtro"]
FRASES_FILTRO_ESTADO = ["estado del filtro", "el filtro esta activo", "como esta el filtro"]


FRASES_YA_ESTOY = ["ya estoy estudiando", "si estoy estudiando", "estoy estudiando", "ya estoy trabajando",
                   "si estoy trabajando", "estoy trabajando", "ya estoy en eso", "estoy en eso", "ya empece",
                   "ya arranque", "ya estoy", "ya comence", "si estoy en eso", "confirmo"]


def _minutos_pedidos(t: str) -> int | None:
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(h|hora|horas|min|mins|minuto|minutos)\b", t)
    if not m:
        if re.search(r"\b(una|1) hora\b", t):
            return 60
        if "media hora" in t:
            return 30
        return None
    n = float(m.group(1).replace(",", "."))
    return int(n * 60) if m.group(2).startswith("h") else int(n)


async def manejar(texto: str, origen: str = "pc") -> dict | None:
    t = norm(texto)
    t = re.sub(r"^(oye |hey |ok )?jarvis ", "", t).strip()
    if not t:
        return None

    if any(_contiene(t, f) for f in FRASES_FILTRO_MANTENER) and blocker.estado_filtro().get("desactivar_en_min") is not None:
        return await filtro_mantener()
    if any(_contiene(t, f) for f in FRASES_FILTRO_OFF):
        return await filtro_desactivar()
    if any(_contiene(t, f) for f in FRASES_FILTRO_ON):
        return await filtro_activar()
    if any(_contiene(t, f) for f in FRASES_FILTRO_ESTADO):
        return filtro_estado_texto()

    if _activo and not _activo.get("confirmado", True) and any(_contiene(t, f) for f in FRASES_YA_ESTOY):
        return confirmar()
    if _activo and any(_contiene(t, f) for f in FRASES_CONFIRMAR):
        if _activo.get("confirmar_hasta", 0) > time.time():
            return await confirmar_terminar()
    if any(_contiene(t, f) for f in FRASES_TERMINAR):
        return await pedir_terminar()
    if any(_contiene(t, f) for f in FRASES_ESTADO) and (_activo or "modo" in t):
        e = estado()
        if not e["activo"]:
            return {"respuesta": "No tiene ningún modo activo, señor.", "accion": None}
        fase = {"enfoque": "de enfoque", "descanso": "de descanso", "descanso_largo": "de descanso largo",
                "bloque": ""}[e["fase"]]
        texto_r = f"{e['icono']} {e['nombre']}: quedan {_fmt_min(e['restante_fase_seg'])} {fase}".strip()
        if e["fase"] != "bloque":
            texto_r += f" y {_fmt_min(e['restante_total_seg'])} en total"
        return {"respuesta": texto_r + ".", "accion": None, "modo": e}

    # Ajedrez lo atiende el horario («estudiaré ajedrez»: usa su bloque y deja YouTube libre)
    if re.search(r"\bajedrez\b", t):
        return None
    for m in modos():
        for f in m.get("frases", []):
            f = norm(f)
            # Solo órdenes cortas («modo estudio», «voy a estudiar 40 minutos datacamp»). En un relato largo
            # («hoy me levanté…, voy a estudiar…, pero primero…») la frase no es una orden: lo entiende la IA.
            if _contiene(t, f) and len(t.split()) <= len(f.split()) + 6:
                return await iniciar(m["id"], origen, _minutos_pedidos(t), objetivo_id=_objetivo_en(t))
    return None


def _objetivo_en(t: str) -> int | None:
    """'modo estudio datacamp' → id de DataCamp; 'modo trabajo' → id de Trabajo."""
    try:
        from . import objetivos_service
    except Exception:
        return None
    mejor, largo = None, 0
    for o in objetivos_service.listar():
        for f in [norm(o["nombre"]), *o["frases"]]:
            if f and len(f) > largo and _contiene(t, f):
                mejor, largo = o["id"], len(f)
    return mejor
