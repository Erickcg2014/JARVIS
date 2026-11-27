"""
backend/services/horario_service.py — Horario y plan B contra la procrastinación (Fase 6.5)

Cada bloque del horario ("inglés todos los días a las 8:00, 60 min") genera cada día:
  1. Aviso al inicio con botones: ▶️ Empiezo · ⏰ En 15 min · 🔄 Mover · ✖️ Omitir
  2. Si a los 10 minutos no has empezado → PLAN B:
        ⚡ Versión corta (arrancar con poco) · 🕘 Mover al siguiente hueco libre
        ↔️ Cambiar por el objetivo más atrasado · ✖️ Omitir (con motivo)
  3. Al terminar el modo, el avance se registra solo en el objetivo.
Además: check-ins proactivos (15:00 y 19:30), plan del día y revisión del domingo
con estrategias según lo que pasó (motivos, retrasos, posposiciones).
"""
import asyncio
import re
from collections import Counter
from datetime import date, datetime, time as dtime, timedelta

from . import productividad_db as pdb
from . import objetivos_service as obj

AVISO_RESCATE_MIN = 10          # minutos de gracia antes del plan B
POSPONER_MIN = 15
ULTIMA_HORA = "22:00"           # no reprogramar después de esta hora

MODO_POR_CATEGORIA = {"estudio": "estudio", "crecimiento": "estudio", "trabajo": "trabajo",
                      "ejercicio": "ejercicio"}
MOTIVOS = {"cansancio": "😴 Cansancio", "distraccion": "📱 Distracción", "tiempo": "⏰ No me alcanzó",
           "imprevisto": "🚧 Imprevisto"}

_notify = None


def set_notify(fn):
    global _notify
    _notify = fn


async def _avisar(mensaje: str, botones: list | None = None, tipo: str = "bloque"):
    import re as _re
    mensaje = _re.sub(r"(\bm)\.\.", r"\1.", mensaje)          # «7:30 a. m..» → «7:30 a. m.»
    if _notify:
        await _notify({"tipo": tipo, "mensaje": mensaje, "botones": botones or []})


def _dt(fecha: date, hora: str) -> datetime:
    return datetime.combine(fecha, dtime.fromisoformat(hora), tzinfo=pdb.TZ)


def _hhmm(dt: datetime) -> str:
    return dt.strftime("%H:%M")


def modo_para(objetivo: dict | None) -> str | None:
    return MODO_POR_CATEGORIA.get((objetivo or {}).get("categoria", ""))


# ════════════════════════════════════════════════════════════
#  Plantilla del horario
# ════════════════════════════════════════════════════════════

def sembrar():
    if pdb.fila("SELECT id FROM bloques LIMIT 1"):
        return
    ingles = obj.buscar("ingles")
    crear_bloque("Inglés", "08:00", 60, list(range(7)), ingles["id"] if ingles else None, "estudio")
    print("🗓️ Horario inicial: inglés todos los días a las 8:00")


def listar_bloques() -> list[dict]:
    out = []
    for b in pdb.filas("SELECT * FROM bloques WHERE activo = 1 ORDER BY hora"):
        b["dias"] = [int(d) for d in b["dias"].split(",") if d != ""]
        out.append(b)
    return out


def crear_bloque(titulo: str, hora: str, duracion: int, dias: list[int] | None = None,
                 objetivo_id: int | None = None, modo: str | None = None) -> dict:
    dtime.fromisoformat(hora)                     # valida HH:MM
    if objetivo_id and not modo:
        modo = modo_para(obj.obtener(objetivo_id))
    bid = pdb.ejecutar(
        "INSERT INTO bloques (titulo, objetivo_id, dias, hora, duracion, modo) VALUES (?,?,?,?,?,?)",
        (titulo, objetivo_id, ",".join(str(d) for d in sorted(set(dias or range(7)))), hora, int(duracion), modo))
    # Si el bloque es para hoy y aún no pasa su hora, lo agrega al día de hoy
    _generar_dia(pdb.hoy())
    return pdb.fila("SELECT * FROM bloques WHERE id = ?", (bid,))


def eliminar_bloque(bloque_id: int) -> bool:
    pdb.ejecutar("UPDATE bloques SET activo = 0 WHERE id = ?", (bloque_id,))
    pdb.ejecutar("DELETE FROM bloques_dia WHERE bloque_id = ? AND fecha >= ? AND estado = 'pendiente'",
                 (bloque_id, pdb.hoy().isoformat()))
    return True


# ════════════════════════════════════════════════════════════
#  Bloques del día
# ════════════════════════════════════════════════════════════

def _generar_dia(fecha: date):
    for b in listar_bloques():
        if fecha.weekday() in b["dias"]:
            with pdb.db() as con:
                con.execute(
                    "INSERT OR IGNORE INTO bloques_dia (bloque_id, fecha, titulo, objetivo_id, hora, hora_plan, "
                    "duracion, modo) VALUES (?,?,?,?,?,?,?,?)",
                    (b["id"], fecha.isoformat(), b["titulo"], b["objetivo_id"], b["hora"], b["hora"],
                     b["duracion"], b["modo"]))


def bloques_de(fecha: date | None = None) -> list[dict]:
    fecha = fecha or pdb.hoy()
    _generar_dia(fecha)
    return pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? ORDER BY hora", (fecha.isoformat(),))


def obtener_dia(bd_id: int) -> dict | None:
    return pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bd_id,))


def _actualizar(bd_id: int, **campos):
    campos["actualizado"] = pdb.ahora().isoformat(timespec="seconds")
    sets = ", ".join(f"{k} = ?" for k in campos)
    pdb.ejecutar(f"UPDATE bloques_dia SET {sets} WHERE id = ?", (*campos.values(), bd_id))


ESTADO_TXT = {"pendiente": "⏳", "pospuesto": "⏰", "reprogramado": "🔄", "iniciado": "▶️", "hecho": "✅",
              "parcial": "🟡", "reemplazado": "↔️", "omitido": "✖️"}


def _visibles(bloques: list[dict]) -> list[dict]:
    return [b for b in bloques if b.get("tipo") != "lista" and b.get("clave") not in ("verificacion", "plan_semanal",
                                                                                       "revision")]


def horario_texto(fecha: date | None = None) -> str:
    bloques = _visibles(bloques_de(fecha))
    if not bloques:
        return "🗓️ No tienes bloques en el horario de hoy."
    lineas = ["🗓️ Horario de hoy:"]
    for b in bloques:
        extra = f" (planeado {_h12(b['hora_plan'])})" if b["hora"] != b["hora_plan"] else ""
        lineas.append(f"  {ESTADO_TXT.get(b['estado'], '•')} {_h12(b['hora'])} {b.get('emoji') or ''} {b['titulo']} · {b['duracion']} min{extra}")
    return "\n".join(lineas)


# ════════════════════════════════════════════════════════════
#  Botones
# ════════════════════════════════════════════════════════════

def _b(texto: str, bd_id: int, accion: str) -> dict:
    return {"texto": texto, "data": f"blq:{bd_id}:{accion}"}


def botones_inicio(bd_id: int) -> list:
    return [[_b("▶️ Empiezo", bd_id, "empezar"), _b("⏰ En 15 min", bd_id, "posponer")],
            [_b("🔄 Mover", bd_id, "mover"), _b("✖️ Omitir", bd_id, "omitir")]]


def botones_rescate(bd_id: int, corta: int) -> list:
    b = obtener_dia(bd_id) or {}
    if b.get("clave") == "gimnasio":
        return [[_b("🏃 Plan B: trote 30 min", bd_id, "planb"), _b("🕘 Mover", bd_id, "mover")],
                [_b("✖️ Omitir", bd_id, "omitir")]]
    return [[_b(f"⚡ Solo {corta} min", bd_id, "corta"), _b("🕘 Mover", bd_id, "mover")],
            [_b("↔️ Cambiar por otro", bd_id, "cambiar"), _b("✖️ Omitir", bd_id, "omitir")]]


def botones_motivo(bd_id: int) -> list:
    items = [_b(t, bd_id, f"omitir:{k}") for k, t in MOTIVOS.items()]
    return [items[:2], items[2:]]


def _corta(b: dict) -> int:
    return max(10, min(20, b["duracion"] // 3))


# ════════════════════════════════════════════════════════════
#  Revisión cada minuto (la llama el scheduler)
# ════════════════════════════════════════════════════════════

# Rutina y comidas: sin avisos (solo aparecen en el horario). La cicla sí avisa.
SILENCIOSOS = {"desayuno", "ducha", "biblia", "almuerzo_comer", "revision", "plan_semanal"}
# Actividades con alerta de procrastinación (10 min sin empezar → aviso · 25 min → bloqueo automático)
CON_ALERTA = {"ingles", "datacamp", "versatil", "gimnasio", "cicla_trote", "trabajo", "almuerzo", "aseo_sencillo",
              "aseo_general"}
# Solo lo que se hace en el computador se «bloquea» (modo estudio/trabajo). Gimnasio, cicla, aseo o ayudar a
# mamá reciben el recordatorio, pero nunca un modo de enfoque en el PC.
BLOQUEABLES = {"ingles", "datacamp", "versatil", "trabajo"}
# Cuando empieza una de estas, se acaba el modo de enfoque que esté activo (el horario manda)
INTERRUMPEN_TIPOS = {"comida", "ancla", "reunion", "rutina"}
INTERRUMPEN_CLAVES = {"almuerzo", "gimnasio", "cicla_trote"}
BLOQUEO_AUTOMATICO_MIN = 25
# Ajedrez: YouTube se permite solo con videos de ajedrez (por el título de la ventana)
AJEDREZ = (r"ajedrez|chess|lichess|apertura|gambito|siciliana|defensa|enroque|jaque|final de (?:torre|peones|alfil)|"
           r"tactica|táctica|carlsen|magnus|kasparov|fischer|hikaru|gotham|levy|naroditsky|grandmaster|\bgm\b|"
           r"opening|endgame|middlegame|puzzle|stockfish")


def es_ajedrez(b: dict | None) -> bool:
    from .music_service import norm
    # «Espacio libre: estudio (DataCamp o ajedrez)» es un hueco, no una sesión de ajedrez
    return bool(b) and b.get("tipo") != "hueco" and "ajedrez" in norm(b.get("titulo") or "")


def modo_para(b: dict) -> str | None:
    """Qué modo de enfoque usa un bloque: ajedrez (YouTube libre), trabajo o el del bloque."""
    if es_ajedrez(b):
        return "ajedrez"
    if b.get("clave") == "trabajo":
        return "trabajo"
    return b.get("modo")


def _palabras_ajedrez() -> str:
    extra = pdb.ajuste("ajedrez_palabras") or []
    return AJEDREZ + ("|" + "|".join(re.escape(x) for x in extra) if extra else "")
DISTRACCIONES = (r"youtube|netflix|facebook|instagram|tiktok|twitch|reddit|twitter|\bx\.com|steam|valorant|"
                 r"league of legends|epic games|9gag|disney\+|prime video|kick\.com|roblox|minecraft")
_distraccion = {"bloque": None, "minutos": 0, "avisos": 0}


def _h12(hhmm: str) -> str:
    from .planificador import h12
    return h12(hhmm)


def _m(hhmm: str) -> int:
    h, m = hhmm.split(":")[:2]
    return int(h) * 60 + int(m)


def ocupado_hasta(bloques: list[dict], ahora: datetime) -> tuple[int | None, int | None]:
    """¿El señor está ocupado ahora? → (minuto en que se libera, id del bloque que lo ocupa).
    Cuenta: «estoy en reunión», una reunión del calendario en curso, una actividad iniciada
    y la rutina de la mañana que va en este momento."""
    m = ahora.hour * 60 + ahora.minute
    fin, quien = None, None
    oh = pdb.ajuste("ocupado_hasta")
    if oh:
        if oh[:10] == ahora.date().isoformat() and _m(oh[11:16]) > m:
            fin = _m(oh[11:16])
        else:
            pdb.guardar_ajuste("ocupado_hasta", None)
    for b in bloques:
        if b["estado"] in ("hecho", "omitido", "reemplazado") or b.get("tipo") in ("lista", "hueco") \
                or b.get("clave") in ESPECIALES:
            continue
        ini = _m(b.get("inicio_real") or b["hora"]) if b["estado"] == "iniciado" else _m(b["hora"])
        f = ini + int(b["duracion"])
        actual = ini <= m < f and (b["estado"] == "iniciado" or b.get("tipo") == "reunion"
                                   or (b.get("clave") in SILENCIOSOS and b["estado"] != "pendiente"))
        if actual and (fin is None or f > fin):
            fin, quien = f, b["id"]
    return fin, quien


def _correr(b: dict, desde: int) -> None:
    """Lo que se cruza con algo en curso empieza cuando el señor queda libre (el trabajo conserva su fin)."""
    from . import horario_edicion as ed
    ini, dur = _m(b["hora"]), int(b["duracion"])
    if b.get("clave") == "trabajo":
        dur = ini + dur - desde
        if dur < 20:
            _actualizar(b["id"], estado="reemplazado", motivo="cruzado con reunión u otra actividad")
            return
    _actualizar(b["id"], hora=f"{desde // 60:02d}:{desde % 60:02d}", duracion=dur, avisos=0, preaviso=1,
                estado="reprogramado")
    try:
        ed._sync([b["id"]])
    except Exception:
        pass


async def revisar():
    ahora = pdb.ahora()
    from . import modes_service
    modo_activo = modes_service.estado()

    await _ofrecer_grabar_reunion(ahora)
    bloques = bloques_de(ahora.date())
    if modo_activo.get("activo"):
        if await _cortar_modo_si_toca(bloques, ahora, modo_activo):
            modo_activo = modes_service.estado()
    libre_en, ocupa = ocupado_hasta(bloques, ahora)
    for b in bloques:
        if b["estado"] not in ("pendiente", "pospuesto", "reprogramado") or b.get("tipo") in ("lista", "reunion", "hueco"):
            continue
        inicio = _dt(ahora.date(), b["hora"])
        fin = inicio + timedelta(minutes=max(b["duracion"], 15))
        clave = b.get("clave") or ""
        if clave in SILENCIOSOS:
            continue
        # Ocupado (reunión, otra actividad en marcha): no se avisa; se corre para cuando quede libre
        if (libre_en is not None and b["id"] != ocupa and clave not in ESPECIALES
                and _m(b["hora"]) < libre_en and ahora >= inicio - timedelta(minutes=PREAVISO_MIN)):
            if ahora >= inicio:
                _correr(b, libre_en)
            continue

        # Aviso 5 minutos antes (solo bloques con actividad, no anclas de sistema)
        if (clave not in SIN_PREAVISO and not b.get("preaviso") and b["avisos"] == 0
                and inicio - timedelta(minutes=PREAVISO_MIN) <= ahora < inicio):
            _actualizar(b["id"], preaviso=1)
            await _avisar(f"⏳ En {PREAVISO_MIN} min: {b.get('emoji') or ''} {b['titulo']} ({_h12(b['hora'])}).", [])
            continue
        if ahora < inicio or ahora > fin:
            continue      # aún no empieza, o ya pasó (backend apagado): no se insiste

        if clave in ESPECIALES:
            await _aviso_especial(b, ahora, inicio)
            continue

        # ¿Ya está en un modo compatible? Entonces cuenta como iniciado
        modo_b = modo_para(b)
        if modo_activo.get("activo") and modo_b and modo_activo.get("id") == modo_b:
            _actualizar(b["id"], estado="iniciado", inicio_real=_hhmm(ahora))
            continue

        if es_ajedrez(b) and b["avisos"] == 0 and ahora >= inicio and modo_activo.get("id") != "ajedrez":
            restante = max(15, int((fin - ahora).total_seconds() // 60))
            await _iniciar(b, restante, "horario")     # YouTube habilitado para ajedrez, en silencio
            modo_activo = modes_service.estado()
            continue
        if b["avisos"] == 0 and ahora >= fin - timedelta(minutes=5):
            continue                                  # ya casi termina: preguntar «¿arrancamos?» no sirve
        if b["avisos"] == 0:
            _actualizar(b["id"], avisos=1)
            extra = " (segunda vez que lo movemos, ¡ahora sí!)" if b["posposiciones"] >= 2 else ""
            await _avisar(f"🕗 Son las {_h12(b['hora'])}: {b.get('emoji') or ''} {b['titulo']} "
                          f"({b['duracion']} min){extra}. ¿Arrancamos? (o dígame «comenzaré con …»)",
                          botones_inicio(b["id"]))
        elif b["avisos"] == 1 and ahora >= inicio + timedelta(minutes=AVISO_RESCATE_MIN) and clave in CON_ALERTA:
            _actualizar(b["id"], avisos=2)
            cola = (" Si en un rato sigue sin arrancar, bloqueo las distracciones." if clave in BLOQUEABLES
                    else " ¿Lo hacemos ahora o lo muevo?")
            await _avisar(f"⚠️ Señor, «{b['titulo']}» debía empezar a las {_h12(b['hora'])} y ya van "
                          f"{AVISO_RESCATE_MIN} minutos.{cola}",
                          botones_procrastinacion(b["id"], clave in BLOQUEABLES), tipo="procrastinacion")
        elif (b["avisos"] == 2 and ahora >= inicio + timedelta(
                minutes=min(BLOQUEO_AUTOMATICO_MIN, max(AVISO_RESCATE_MIN + 5, b["duracion"] - 5)))
              and clave in BLOQUEABLES and not modo_activo.get("activo")):
            _actualizar(b["id"], avisos=3)
            r = await _bloquear(b, ahora)
            await _avisar(f"🔒 «{b['titulo']}» sigue sin arrancar. "
                          f"{r} Vamos, señor: lo difícil es empezar.", [], tipo="procrastinacion")

    await _vigilar_distracciones(ahora)


async def _cortar_modo_si_toca(bloques: list[dict], ahora: datetime, modo: dict) -> bool:
    """Si empezó el almuerzo, una reunión, el gimnasio, la misa… termina el modo de enfoque activo.
    (No corta el modo trabajo por una reunión: la reunión también es trabajo.)"""
    from . import modes_service
    m = ahora.hour * 60 + ahora.minute
    sesion_bloque = (modes_service._activo or {}).get("bloque_dia_id")
    for b in bloques:
        if b["estado"] not in ("pendiente", "reprogramado", "pospuesto", "iniciado") or b["id"] == sesion_bloque:
            continue
        clave, tipo = b.get("clave") or "", b.get("tipo") or ""
        if clave in ESPECIALES or not (tipo in INTERRUMPEN_TIPOS or clave in INTERRUMPEN_CLAVES):
            continue
        if modo.get("id") == "trabajo" and tipo == "reunion":
            continue
        ini = _m(b["hora"])
        if not (ini <= m < ini + 3):                     # recién empieza (los 3 primeros minutos)
            continue
        r = await modes_service.terminar(completado=False, silencioso=True)
        await _avisar(f"{b.get('emoji') or '🕗'} Son las {_h12(b['hora'])}: {b['titulo']}. Terminé el modo "
                      f"{modo.get('nombre', '').lower()} para que pueda ir tranquilo. {r.get('respuesta', '')}",
                      [[{"texto": f"🔁 Retomar {modo.get('nombre', 'el modo').lower()}",
                         "data": f"chat:modo {modo.get('id', 'estudio')}"}]])
        return True
    return False


async def _bloquear(b: dict, ahora: datetime) -> str:
    """Bloquea distracciones el resto del bloque (modo enfoque del tipo de actividad)."""
    from . import modes_service
    fin = _dt(ahora.date(), b["hora"]) + timedelta(minutes=b["duracion"])
    minutos = max(10, int((fin - ahora).total_seconds() // 60))
    modo = modo_para(b) or "estudio"
    r = await modes_service.iniciar(modo, "procrastinacion", minutos, objetivo_id=b.get("objetivo_id"),
                                    bloque_dia_id=b["id"])
    _actualizar(b["id"], estado="iniciado", inicio_real=_hhmm(ahora))
    return f"Activé el modo {modo} {minutos} min (distracciones bloqueadas)." if r else "Activé el bloqueo."


async def _vigilar_distracciones(ahora: datetime):
    """Durante un bloque de estudio o trabajo, mira la ventana activa del PC (vía agente).
    3 minutos en YouTube, redes o juegos → aviso. La segunda vez en el mismo bloque → bloqueo."""
    import re as _re
    from . import modes_service
    modo = modes_service.estado()
    actual = None
    for b in bloques_de(ahora.date()):
        if b.get("clave") not in ("ingles", "datacamp", "versatil", "trabajo") or b["estado"] in ("hecho", "omitido",
                                                                                                    "reemplazado"):
            continue
        ini = _dt(ahora.date(), b["hora"])
        if ini <= ahora < ini + timedelta(minutes=b["duracion"]):
            actual = b
            break
    en_ajedrez = modo.get("id") == "ajedrez" or es_ajedrez(actual)
    if not actual and modo.get("id") == "ajedrez":          # «estudiaré ajedrez» fuera del horario
        actual = {"id": -1, "titulo": "Ajedrez", "clave": "versatil"}
    if not actual:
        _distraccion.update(bloque=None, minutos=0, avisos=0)
        return
    if _distraccion["bloque"] != actual["id"]:
        _distraccion.update(bloque=actual["id"], minutos=0, avisos=0)
    try:
        from . import pc_control
        titulo = await asyncio.to_thread(pc_control.ventana_activa) or ""
    except Exception:
        return
    distraido = bool(_re.search(DISTRACCIONES, titulo, _re.I))
    if en_ajedrez and distraido and _re.search(r"youtube", titulo, _re.I) and _re.search(_palabras_ajedrez(), titulo, _re.I):
        distraido = False                                   # video de ajedrez: permitido
    if not distraido:
        _distraccion["minutos"] = 0
        return
    _distraccion["minutos"] += 1
    if _distraccion["minutos"] < 3:
        return
    _distraccion["minutos"] = 0
    _distraccion["avisos"] += 1
    if en_ajedrez and _distraccion["avisos"] >= 2 and _re.search(r"youtube", titulo, _re.I):
        # Segunda vez con un video que no es de ajedrez: se acaba el permiso de YouTube (modo estudio)
        if modo.get("id") == "ajedrez":
            restante = max(10, int(modo.get("restante_total_seg", 600) // 60))
            await modes_service.iniciar("estudio", "procrastinacion", restante,
                                        bloque_dia_id=actual["id"] if actual["id"] > 0 else None)
        await _avisar(f"🔒 Segunda vez fuera del ajedrez en YouTube («{titulo[:40]}»). Bloqueé YouTube lo que queda "
                      "de la sesión; Lichess sigue abierto.", [], tipo="procrastinacion")
        return
    if _distraccion["avisos"] == 1:
        botones = ([[_b("🔒 Bloquear ya", actual["id"], "bloquear"), _b("👍 Ya vuelvo", actual["id"], "nada")]]
                   if actual["id"] > 0 else [])
        aviso = (f"👀 Señor, «{titulo[:50]}» no parece de ajedrez. Volvamos al ajedrez; si se repite, bloqueo YouTube."
                 if en_ajedrez else
                 f"👀 Señor, lleva 3 minutos en «{titulo[:50]}» y ahora toca {actual['titulo'].lower()}. "
                 "Volvamos; si se repite, bloqueo las distracciones.")
        await _avisar(aviso, botones, tipo="procrastinacion")
    else:
        if not modes_service.estado().get("activo"):
            r = await _bloquear(actual, ahora)
            await _avisar(f"🔒 Segunda distracción en {actual['titulo'].lower()}. {r}", [], tipo="procrastinacion")


def botones_procrastinacion(bd_id: int, bloquear: bool = True) -> list:
    fila2 = [_b("🕘 Mover", bd_id, "mover"), _b("✖️ Omitir", bd_id, "omitir")]
    if bloquear:                                  # solo para lo que se hace en el computador
        fila2.insert(0, _b("🔒 Bloquear todo", bd_id, "bloquear"))
    return [[_b("▶️ Ya empecé", bd_id, "empezar"), _b("⏰ 15 min más", bd_id, "posponer")], fila2]


async def _ofrecer_grabar_reunion(ahora: datetime):
    """Cuando empieza una reunión del calendario del trabajo, ofrece grabarla para el acta."""
    from . import reunion_service
    if reunion_service.grabando():
        return
    m_ahora = ahora.hour * 60 + ahora.minute
    for ini, fin in pdb.ajuste(f"ocupado:{ahora.date().isoformat()}") or []:
        clave = f"reunion_ofrecida:{ahora.date().isoformat()}:{ini}"
        if -1 <= ini - m_ahora <= 1 and not pdb.ajuste(clave):
            pdb.guardar_ajuste(clave, True)
            await _avisar(f"🎙️ Señor, empieza su reunión de las {_h12(f'{ini // 60:02d}:{ini % 60:02d}')}. ¿La grabo para "
                          "hacer el acta? (o diga «Jarvis, reunión»)",
                          [[{"texto": "🔴 Grabar", "data": "reu:grabar"}, {"texto": "No", "data": "nada"}]],
                          tipo="checkin")


PREAVISO_MIN = 5
SIN_PREAVISO = {"despertar", "verificacion", "plan_semanal", "cama", "biblia", "trabajo", "loza", "revision"}
ESPECIALES = {"despertar", "verificacion", "plan_semanal", "cama", "revision"}


async def _aviso_especial(b: dict, ahora: datetime, inicio: datetime):
    """Despertar, verificación nocturna, hora de la cama y plan semanal tienen su propio mensaje."""
    from . import planificador as plan
    clave = b["clave"]
    if clave in ("plan_semanal", "revision"):
        _actualizar(b["id"], avisos=2, estado="hecho")          # los hacen los jobs (dom 8:30 p. m. y 8:00 p. m.)
        return
    if clave == "despertar":
        if b.get("verificado"):
            return
        if b["avisos"] == 0:
            _actualizar(b["id"], avisos=1)
            await _avisar(f"⏰ Buenos días, señor. Son las {_h12(b['hora'])}. Pies al piso, abra la cortina y tómese "
                          "el vaso de agua. ¿Ya está en pie? (o dígame «acabo de despertarme»)",
                          plan.botones_despertar(b["id"]), tipo="checkin")
        elif b["avisos"] == 1 and ahora >= inicio + timedelta(minutes=10):
            _actualizar(b["id"], avisos=2)
            await _avisar("⏰ Señor, siguen pasando los minutos. Levántese ya: la mañana que gane ahora es la "
                          "que le da el resto del día. 💪", plan.botones_despertar(b["id"]), tipo="checkin")
        return
    if clave == "verificacion":
        if b["avisos"] == 0:
            _actualizar(b["id"], avisos=1)
            c = plan.checklist(ahora.date())
            await _avisar(c["texto"], c["botones"], tipo="verificacion")
        elif b["avisos"] == 1 and ahora >= inicio + timedelta(minutes=40):
            _actualizar(b["id"], avisos=2, estado="hecho")
            c = plan.checklist(ahora.date())
            if not c["completo"]:
                await _avisar("⬜ Señor, quedó la verificación a medias. Toma un minuto y me ayuda a ajustar su "
                              "plan.", c["botones"], tipo="verificacion")
        return
    if clave == "cama":
        if b["avisos"] == 0:
            _actualizar(b["id"], avisos=2, estado="iniciado")
            await _avisar("🛏️ Son las 9:30 p. m., señor: hora de ir a la cama. Celular a cargar FUERA del cuarto y libro en "
                          "mano, aunque sea una página. La victoria de mañana empieza ahora.",
                          [[{"texto": "📵 Celular fuera, a leer", "data": "dormir"}]], tipo="checkin")


# ════════════════════════════════════════════════════════════
#  Acciones sobre un bloque
# ════════════════════════════════════════════════════════════

def _siguiente_hueco(fecha: date, duracion: int, excluir: int) -> str | None:
    ahora = pdb.ahora()
    t = (ahora + timedelta(minutes=15)).replace(second=0, microsecond=0)
    if 0 < t.minute <= 30:                       # redondea hacia arriba a :30 o :00
        t = t.replace(minute=30)
    elif t.minute > 30:
        t = (t + timedelta(hours=1)).replace(minute=0)
    limite = _dt(fecha, ULTIMA_HORA)
    ocupados = [(_dt(fecha, b["hora"]), _dt(fecha, b["hora"]) + timedelta(minutes=b["duracion"]))
                for b in bloques_de(fecha) if b["id"] != excluir and b["estado"] not in ("omitido", "reemplazado", "hecho")]
    while t + timedelta(minutes=duracion) <= limite:
        fin = t + timedelta(minutes=duracion)
        if all(fin <= a or t >= z for a, z in ocupados):
            return _hhmm(t)
        t += timedelta(minutes=30)
    return None


async def _iniciar(b: dict, minutos: int, origen: str, objetivo_id: int | None = None) -> dict:
    from . import modes_service
    objetivo_id = objetivo_id if objetivo_id is not None else b["objetivo_id"]
    _actualizar(b["id"], estado="iniciado", inicio_real=_hhmm(pdb.ahora()))
    modo = modo_para(b)
    if modo:
        r = await modes_service.iniciar(modo, origen, minutos, objetivo_id=objetivo_id, bloque_dia_id=b["id"])
        return r
    return {"respuesta": f"▶️ {b['titulo']} en marcha. Avísame cuando termines («terminé {b['titulo'].lower()}»).",
            "accion": None}


async def accion(bd_id: int, accion_: str, origen: str = "telegram", hora: str | None = None,
                 motivo: str | None = None) -> dict:
    b = obtener_dia(bd_id)
    if not b:
        return {"respuesta": "No encontré ese bloque.", "accion": None}
    if accion_.startswith("omitir:"):
        accion_, motivo = "omitir", accion_.split(":", 1)[1]
    if accion_.startswith("mover:"):                         # «mover:1030» desde un botón
        x = accion_.split(":", 1)[1]
        accion_, hora = "mover", f"{x[:2]}:{x[2:]}"

    if accion_ == "empezar":
        return await _iniciar(b, b["duracion"], origen)

    if accion_ == "bloquear":
        r = await _bloquear(b, pdb.ahora())
        return {"respuesta": f"🔒 {r} A darle con {b['titulo'].lower()}, señor.", "accion": None}

    if accion_ == "nada":
        return {"respuesta": "👍", "accion": None}

    if accion_ == "corta":
        corta = _corta(b)
        r = await _iniciar(b, corta, origen)
        r["respuesta"] = f"⚡ Solo {corta} minutos de {b['titulo'].lower()}. Si al terminar quieres seguir, sigues. " + r["respuesta"]
        return r

    if accion_ in ("posponer", "mover") and b["posposiciones"] >= 1 and not hora:
        minima = b.get("minima") or f"{_corta(b)} min de {b['titulo'].lower()}"
        return {"respuesta": f"Señor, {b['titulo'].lower()} ya se pospuso una vez. Es óptimo cumplir el objetivo, "
                             f"no aplazarlo de nuevo: hagamos la versión mínima ahora ({minima}).",
                "accion": {"tipo": "botones", "botones": [[_b("⚡ Versión mínima ya", bd_id, "corta")],
                                                          [_b("✖️ Hoy no (con motivo)", bd_id, "omitir")]]}}

    if accion_ == "planb":
        _actualizar(bd_id, estado="reemplazado", motivo="plan B: trote")
        trote = obj.buscar("trotar")
        nuevo_id = pdb.ejecutar(
            "INSERT INTO bloques_dia (bloque_id, fecha, titulo, objetivo_id, hora, hora_plan, duracion, modo, avisos, "
            "clave, tipo, emoji, origen) VALUES (NULL,?,?,?,?,?,?,?,2,'trote','flexible','🏃','plan')",
            (pdb.hoy().isoformat(), "Trote (plan B del gimnasio)", trote["id"] if trote else None,
             _hhmm(pdb.ahora()), _hhmm(pdb.ahora()), 30, "ejercicio"))
        r = await _iniciar(obtener_dia(nuevo_id), 30, origen)
        r["respuesta"] = "🏃 Plan B activado: 30 min de trote. El día de ejercicio no se pierde. " + r["respuesta"]
        return r

    if accion_ == "posponer":
        nueva = _hhmm(pdb.ahora() + timedelta(minutes=POSPONER_MIN))
        _actualizar(bd_id, estado="pospuesto", hora=nueva, avisos=0, posposiciones=b["posposiciones"] + 1)
        texto = f"⏰ Listo, le recuerdo a las {_h12(nueva)}."
        if b["posposiciones"] + 1 >= 2:
            texto += " Ojo: ya lo pospuso dos veces. ¿Y si a las " + _h12(nueva) + " hace solo la versión corta?"
        return {"respuesta": texto, "accion": None}

    if accion_ == "mover":
        nueva = hora or _siguiente_hueco(pdb.hoy(), b["duracion"], bd_id)
        if not nueva:
            return {"respuesta": "Hoy ya no queda un hueco libre antes de las 10 pm. ¿Lo hacemos versión corta "
                                 "ahora u omitimos?", "accion": None}
        _actualizar(bd_id, estado="reprogramado", hora=nueva, avisos=0, preaviso=0,
                    posposiciones=b["posposiciones"] + (0 if hora else 1))
        if b.get("evento_id"):
            from . import planificador
            asyncio.create_task(planificador.sincronizar_eventos([bd_id]))
        return {"respuesta": f"🔄 {b['titulo']} movido a las {_h12(nueva)}. Ahí le aviso.", "accion": None}

    if accion_ == "cambiar":
        candidatos = [p for p in obj.prioridades_hoy(limite=8)
                      if p["objetivo_id"] != b["objetivo_id"] and modo_para(obj.obtener(p["objetivo_id"]))]
        if not candidatos:
            return await accion(bd_id, "mover", origen)
        p = candidatos[0]
        o = obj.obtener(p["objetivo_id"])
        _actualizar(bd_id, estado="reemplazado", motivo=f"cambiado por {o['nombre']}")
        nuevo_id = pdb.ejecutar(
            "INSERT INTO bloques_dia (bloque_id, fecha, titulo, objetivo_id, hora, hora_plan, duracion, modo, avisos) "
            "VALUES (NULL,?,?,?,?,?,?,?,2)",
            (pdb.hoy().isoformat(), o["nombre"], o["id"], _hhmm(pdb.ahora()), _hhmm(pdb.ahora()),
             b["duracion"], modo_para(o)))
        r = await _iniciar(obtener_dia(nuevo_id), b["duracion"], origen)
        r["respuesta"] = f"↔️ Cambio de plan: {p['sugerencia']}, que va {p['estado'].replace('_', ' ')}. " + r["respuesta"]
        return r

    if accion_ == "omitir":
        if not motivo:
            return {"respuesta": f"¿Por qué omitimos {b['titulo'].lower()} hoy? Me sirve para ajustar la estrategia.",
                    "accion": {"tipo": "botones", "botones": botones_motivo(bd_id)}}
        _actualizar(bd_id, estado="omitido", motivo=motivo)
        consejo = {
            "cansancio": "Descansa sin culpa. Si se repite, movemos este bloque a una hora con más energía.",
            "distraccion": "Para la próxima: celular en otra habitación y modo concentración 5 min antes.",
            "tiempo": "Si pasa seguido, partimos el bloque en dos más cortos.",
            "imprevisto": "Pasa. Lo importante es retomar mañana.",
        }.get(motivo, "Anotado.")
        return {"respuesta": f"✖️ Omitido ({MOTIVOS.get(motivo, motivo)}). {consejo}", "accion": None}

    if accion_ == "hecho":
        _actualizar(bd_id, estado="hecho")
        if b["objetivo_id"]:
            o = obj.obtener(b["objetivo_id"])
            cant = {"horas": b["duracion"] / 60, "diario": b["duracion"], "veces": 1}[o["tipo"]]
            obj.registrar(o["id"], cant, origen="bloque")
        return {"respuesta": f"✅ {b['titulo']} completado. ¡Bien!", "accion": None}

    return {"respuesta": "No reconozco esa acción.", "accion": None}


def registrar_fin_de_modo(objetivo_id: int | None, bloque_dia_id: int | None, minutos: int, completado: bool) -> str:
    """La llama modes_service al terminar un modo. Devuelve texto para el resumen."""
    texto = ""
    if bloque_dia_id and obtener_dia(bloque_dia_id):
        _actualizar(bloque_dia_id, estado="hecho" if completado else ("parcial" if minutos >= 5 else "omitido"),
                    motivo="" if completado else "terminado antes")
    if objetivo_id and minutos >= 5:
        o = obj.obtener(objetivo_id)
        if o:
            cant = {"horas": round(minutos / 60, 2), "diario": minutos, "veces": 1 if minutos >= 15 else 0}[o["tipo"]]
            if cant:
                r = obj.registrar(objetivo_id, cant, origen="modo")
                texto = f"Sumé {minutos} min a {o['nombre']} ({r['progreso']['texto']})."
    return texto


# ════════════════════════════════════════════════════════════
#  Plan del día, check-ins y revisión semanal
# ════════════════════════════════════════════════════════════

def plan_del_dia_texto() -> str:
    partes = []
    prios = obj.prioridades_hoy()
    if prios:
        partes.append("🎯 Para no atrasarse, hoy conviene:\n" + "\n".join(f"  • {p['sugerencia']}" for p in prios))
    bloques = [b for b in _visibles(bloques_de()) if b["estado"] in ("pendiente", "pospuesto", "reprogramado")]
    if bloques:
        partes.append("🗓️ Su horario:\n" + "\n".join(f"  • {_h12(b['hora'])} {b['titulo']} ({b['duracion']} min)" for b in bloques))
    return "\n\n".join(partes)


async def checkin():
    """Check-in proactivo (15:00 y 19:30): solo escribe si hay algo concreto que hacer."""
    from . import modes_service
    if modes_service.estado().get("activo"):
        return
    prios = obj.prioridades_hoy(limite=3)
    if not prios:
        return
    top = prios[0]
    lista = "\n".join(f"  • {p['sugerencia']}" for p in prios)
    botones = []
    if modo_para(obj.obtener(top["objetivo_id"])):
        botones.append([{"texto": f"▶️ {top['sugerencia'][:30]} ahora", "data": f"obj:{top['objetivo_id']}:empezar"}])
    botones.append([{"texto": "✅ Ya lo hice", "data": f"obj:{top['objetivo_id']}:hecho"},
                    {"texto": "⏰ Más tarde", "data": "nada"}])
    await _avisar(f"🕒 Check-in rápido. Hoy aún te falta:\n{lista}\n\n¿Arrancamos con {top['sugerencia']}? "
                  "Con 20 minutos ya cuenta.", botones, tipo="checkin")


async def empezar_objetivo(objetivo_id: int, origen: str = "telegram", minutos: int | None = None) -> dict:
    from . import modes_service
    o = obj.obtener(objetivo_id)
    if not o:
        return {"respuesta": "No encontré ese objetivo.", "accion": None}
    modo = modo_para(o)
    if not modo:
        return {"respuesta": f"¡Vamos con {o['nombre'].lower()}! Avísame cuando termines.", "accion": None}
    if minutos is None:
        p = obj.progreso(o)
        minutos = int(p.get("faltante_hoy_min") or 0) or 30
        if o["tipo"] == "horas":
            minutos = 60
    return await modes_service.iniciar(modo, origen, minutos, objetivo_id=objetivo_id)


def estadisticas_semana(ref: date | None = None) -> dict:
    ref = ref or pdb.hoy()
    lunes, domingo = obj.semana(ref)
    bloques = pdb.filas("SELECT * FROM bloques_dia WHERE fecha BETWEEN ? AND ?", (lunes.isoformat(), domingo.isoformat()))
    estados = Counter(b["estado"] for b in bloques)
    motivos = Counter(b["motivo"] for b in bloques if b["estado"] == "omitido" and b["motivo"])
    retrasos = []
    for b in bloques:
        if b["inicio_real"]:
            d = (_dt(lunes, b["inicio_real"]) - _dt(lunes, b["hora_plan"])).total_seconds() / 60
            retrasos.append(max(0, d))
    progreso = obj.progreso_semana(ref)
    return {
        "desde": lunes.isoformat(), "hasta": domingo.isoformat(),
        "objetivos": [{"nombre": p["nombre"], "texto": p["texto"], "estado": p["estado"]} for p in progreso],
        "cumplidos": sum(1 for p in progreso if p["estado"] == "cumplido"),
        "total": len(progreso),
        "bloques": dict(estados),
        "no_iniciados": sum(1 for b in bloques if b["estado"] in ("pendiente",) and b["fecha"] < ref.isoformat()),
        "motivos_omision": dict(motivos),
        "posposiciones": sum(b["posposiciones"] for b in bloques),
        "retraso_promedio_min": round(sum(retrasos) / len(retrasos)) if retrasos else 0,
    }


def estrategias(est: dict) -> list[str]:
    """Reglas simples según lo que pasó en la semana."""
    tips = []
    m = est["motivos_omision"]
    if m.get("distraccion", 0) >= 2:
        tips.append("📱 Te ganó la distracción varias veces: deja el celular en otra habitación y activa el "
                    "Modo concentración de Android 5 minutos antes del bloque.")
    if m.get("cansancio", 0) >= 2:
        tips.append("😴 El cansancio se repite: mueve ese bloque a una hora con más energía, o empieza siempre "
                    "con la versión corta.")
    if m.get("tiempo", 0) >= 2:
        tips.append("⏰ No te alcanza el tiempo: parte los bloques largos en dos de 30 min.")
    if est["posposiciones"] >= 3:
        tips.append("⏳ Pospusiste varias veces: deja todo listo la noche anterior (material abierto, ropa del gym).")
    if est["retraso_promedio_min"] >= 10:
        tips.append(f"🐢 Empiezas en promedio {est['retraso_promedio_min']} min tarde: pon una alarma 5 min antes "
                    "y arranca con la versión corta.")
    if est["no_iniciados"] >= 2:
        tips.append("🔕 Varios bloques ni se iniciaron: revisa si el horario es realista para tu semana.")
    riesgo = [o["nombre"] for o in est["objetivos"] if o["estado"] == "en_riesgo"]
    if len(riesgo) >= 3:
        tips.append(f"🎯 Quedaron cortos: {', '.join(riesgo[:3])}. Mejor bajar la meta un poco y cumplirla, "
                    "que dejarla alta y frustrarte; o darles un bloque fijo en el horario.")
    return tips


def revision_texto(est: dict, sugerencias_ia: str = "") -> str:
    lineas = [f"📊 Revisión de la semana ({est['desde'][5:]} a {est['hasta'][5:]})",
              f"Cumpliste {est['cumplidos']} de {est['total']} objetivos.", ""]
    for o in est["objetivos"]:
        lineas.append(f"{obj.ICONO_ESTADO[o['estado']]} {o['nombre']}: {o['texto']}")
    b = est["bloques"]
    if b:
        lineas += ["", f"🗓️ Bloques: {b.get('hecho', 0)} hechos · {b.get('parcial', 0)} parciales · "
                       f"{b.get('omitido', 0)} omitidos · {est['posposiciones']} posposiciones"]
    tips = estrategias(est)
    if tips:
        lineas += ["", "💡 Ajustes para la próxima semana:"] + [f"  {t}" for t in tips]
    if sugerencias_ia:
        lineas += ["", sugerencias_ia]
    return "\n".join(lineas)


async def revision_semanal():
    est = estadisticas_semana()
    sugerencias = ""
    try:
        from .ai_service import sugerir_estrategias
        sugerencias = await sugerir_estrategias(est)
    except Exception as e:
        print(f"⚠️ Revisión semanal sin IA: {e}")
    await _avisar(revision_texto(est, sugerencias), tipo="notificacion")
