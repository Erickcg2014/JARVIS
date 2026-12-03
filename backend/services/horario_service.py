"""
backend/services/horario_service.py — Horario y plan B contra la procrastinación (Fase 6.5)

Cada bloque del horario ("inglés todos los días a las 8:00, 60 min") genera cada día:
  1. Aviso al inicio con botones: ▶️ Empiezo · ⏰ En 15 min · 🔄 Mover · ✖️ Omitir
  2. Si a los 10 minutos no has empezado → PLAN B:
        ⚡ Versión corta (arrancar con poco) · 🕘 Mover al siguiente hueco libre
        ↔️ Cambiar por el objetivo más atrasado · ✖️ Omitir (con motivo)
  3. Al terminar el modo, el avance se suma al objetivo SOLO si el señor confirmó que estaba en eso
     (lo que Jarvis activa solo pregunta «¿Estuvo en eso?» antes de contar).
Además: check-ins proactivos (2:00 p. m. y, si no ha reportado, 12:30 y 5:30 p. m.), plan del día y revisión del domingo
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
ULTIMA_HORA = "19:30"           # desde las 7:30 p. m. es descanso: no se reprograma nada después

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
        return "🗓️ No tiene bloques en el horario de hoy."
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
SILENCIOSOS = {"desayuno", "ducha", "biblia", "almuerzo_comer", "revision", "plan_semanal",
               "recall"}           # el recall lo anuncia el mensaje de las 7:45 a. m. (Fase ESTUDIO)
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
        return "estudio" if b.get("franja_tipo") == "estudio" else "trabajo"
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


def _correr(b: dict, desde: int) -> bool:
    """Un bloque que debía empezar mientras el señor estaba ocupado arranca cuando quede libre, en cadena y
    dentro de su ventana (horario_reglas). El trabajo conserva su fin. Si ya no cabe en su horario, ese día
    no va (nunca se encima ni se amontona)."""
    from . import horario_reglas as rg
    c = rg.Cambios()
    if b.get("clave") == "trabajo":
        ini, dur = _m(b["hora"]), int(b["duracion"])
        dur = ini + dur - desde
        if dur < 20:
            _actualizar(b["id"], estado="reemplazado", motivo="cruzado con reunión u otra actividad")
            return True
        _actualizar(b["id"], hora=f"{desde // 60:02d}:{desde % 60:02d}", duracion=dur, avisos=0, preaviso=1,
                    estado="reprogramado")
        c.ids.append(b["id"])
        ok = True
    else:
        ok = rg.colocar(b, pdb.hoy(), desde, "estaba ocupado y ya no cupo en su horario", c)
        if ok:
            _actualizar(b["id"], preaviso=1)
    c.sync()
    return ok


# ── Interacción del señor y modo silencioso ─────────────────
#  Cada mensaje o botón del señor marca «última interacción» y reinicia el contador de avisos sin
#  respuesta. Con 2 avisos seguidos sin respuesta, Jarvis se queda callado (salvo despertar, verificación
#  y cama) hasta que el señor vuelva a escribir: seguramente no está frente al PC.
AVISOS_ANTES_DE_SILENCIO = 2
BLOQUEO_SOLO_SI_ACTIVO_MIN = 120      # el bloqueo automático solo si el señor interactuó hace menos de 2 h


def marcar_interaccion():
    ahora = pdb.ahora()
    pdb.guardar_ajuste("ultima_interaccion", ahora.isoformat(timespec="minutes"))
    pdb.guardar_ajuste("avisos_sin_respuesta", {"fecha": ahora.date().isoformat(), "n": 0})


def ultima_interaccion() -> datetime | None:
    v = pdb.ajuste("ultima_interaccion")
    try:
        return datetime.fromisoformat(v) if v else None
    except ValueError:
        return None


def minutos_sin_interaccion(ahora: datetime | None = None) -> int | None:
    ahora = ahora or pdb.ahora()
    u = ultima_interaccion()
    if not u or u.date() != ahora.date():
        return None                                     # hoy no ha escrito
    return int((ahora - u).total_seconds() // 60)


def _sin_respuesta(ahora: datetime) -> int:
    v = pdb.ajuste("avisos_sin_respuesta") or {}
    return int(v.get("n", 0)) if v.get("fecha") == ahora.date().isoformat() else 0


def en_silencio(ahora: datetime | None = None) -> bool:
    return _sin_respuesta(ahora or pdb.ahora()) >= AVISOS_ANTES_DE_SILENCIO


def _contar_aviso(ahora: datetime):
    pdb.guardar_ajuste("avisos_sin_respuesta", {"fecha": ahora.date().isoformat(), "n": _sin_respuesta(ahora) + 1})


def _primer_aviso(b: dict, ahora: datetime) -> datetime | None:
    h = pdb.ajuste(f"aviso1:{b['id']}")
    return _dt(ahora.date(), h) if h else None


def _puede_bloquear(ahora: datetime) -> bool:
    """Bloquear distracciones solo tiene sentido si el señor está al pie del PC (interactuó hace poco)."""
    m = minutos_sin_interaccion(ahora)
    return m is not None and m <= BLOQUEO_SOLO_SI_ACTIVO_MIN


async def _enviar_avisos(avisos: list[dict], ahora: datetime):
    """Un solo mensaje por minuto: si coinciden varios bloques, se agrupan."""
    if not avisos:
        return
    if en_silencio(ahora):
        return
    _contar_aviso(ahora)
    cola = ""
    if en_silencio(ahora):                      # este fue el segundo sin respuesta: se avisa que se calla
        cola = ("\n\n🤫 Como no me ha respondido, no le insisto más con avisos hasta que me escriba. Cuando "
                "pueda, cuénteme en un mensaje qué ha hecho y qué sigue, y yo acomodo el horario.")
    if len(avisos) == 1:
        a = avisos[0]
        await _avisar(a["texto"] + a.get("que", "") + cola, a["botones"], tipo=a["tipo"])
        return
    lineas = "\n".join(f"• {a['linea']}" for a in avisos)
    botones = [[_b(f"▶️ {a['b']['titulo'][:22]}", a["b"]["id"], "empezar"), _b("🔄 Mover", a["b"]["id"], "mover")]
               for a in avisos[:4]]
    tipo = "procrastinacion" if any(a["tipo"] == "procrastinacion" for a in avisos) else "bloque"
    await _avisar(f"🕗 Señor, ahora mismo tiene:\n{lineas}\n\n¿Con cuál arrancamos? Si ya hizo algo o va con "
                  f"otra cosa, cuénteme y reacomodo el resto.{cola}", botones, tipo=tipo)


async def revisar():
    ahora = pdb.ahora()
    from . import modes_service
    from . import planificador as plan_
    modo_activo = modes_service.estado()

    await _ofrecer_grabar_reunion(ahora)
    try:                                            # nunca dos bloques a la vez; plazos vencidos → incumplido
        from . import horario_reglas
        horario_reglas.ordenar_dia(ahora.date())
    except Exception as e:
        print(f"⚠️ No pude ordenar el horario: {e!r}")
    bloques = bloques_de(ahora.date())
    if modo_activo.get("activo"):
        if await _cortar_modo_si_toca(bloques, ahora, modo_activo):
            modo_activo = modes_service.estado()
    libre_en, ocupa = ocupado_hasta(bloques, ahora)
    avisos: list[dict] = []
    preavisos: list[dict] = []
    for b in bloques:
        if b["estado"] not in ("pendiente", "pospuesto", "reprogramado") or b.get("tipo") in ("lista", "reunion", "hueco"):
            continue
        b = obtener_dia(b["id"]) or b                 # puede haberse corrido en esta misma vuelta
        inicio = _dt(ahora.date(), b["hora"])
        fin = inicio + timedelta(minutes=max(b["duracion"], 15))
        clave = b.get("clave") or ""
        if clave in SILENCIOSOS or b.get("franja_tipo") == "descanso":
            continue
        # Fin de semana y festivos (días de descanso): solo lo fijo avisa, una vez y suave; lo demás, en silencio
        tranquilo = clave not in ESPECIALES and plan_.dia_tranquilo(ahora.date())
        if tranquilo and not (clave in plan_.FIJOS_FINDE or (b.get("tipo") == "evento" and clave != "tarde_familia")):
            continue
        # Ocupado (reunión, otra actividad en marcha): no se avisa. Solo se corre lo que empieza DURANTE lo que
        # lo ocupa y aún está en su hora (nunca lo que ya pasó ni lo que ya se le avisó y no respondió).
        if (libre_en is not None and b["id"] != ocupa and clave not in ESPECIALES
                and _m(b["hora"]) < libre_en and ahora >= inicio - timedelta(minutes=PREAVISO_MIN)):
            perdido = ahora - inicio >= timedelta(minutes=max(5, int(b["duracion"]) // 2))
            if inicio <= ahora < fin and b["avisos"] == 0 and not perdido:
                _correr(b, libre_en)
            if ahora <= fin:
                continue

        # Aviso 5 minutos antes (solo bloques con actividad, no anclas de sistema)
        if (clave not in SIN_PREAVISO and not b.get("preaviso") and b["avisos"] == 0 and not tranquilo
                and inicio - timedelta(minutes=PREAVISO_MIN) <= ahora < inicio):
            _actualizar(b["id"], preaviso=1)
            preavisos.append(b)
            continue
        if ahora < inicio or ahora > fin:
            continue      # aún no empieza, o ya pasó: no se insiste (queda para el reporte o la verificación)

        if clave in ESPECIALES:
            await _aviso_especial(b, ahora, inicio)
            continue

        # ¿Ya está en un modo compatible? Entonces cuenta como iniciado
        modo_b = modo_para(b)
        otra_franja = b.get("clave") == "trabajo" and (modes_service._activo or {}).get("bloque_dia_id") not in (None, b["id"])
        if modo_activo.get("activo") and modo_b and modo_activo.get("id") == modo_b and not otra_franja:
            _actualizar(b["id"], estado="iniciado", inicio_real=_hhmm(ahora))
            continue

        if tranquilo:                                 # lo fijo del fin de semana: un aviso suave y ya
            if b["avisos"] == 0 and not en_silencio(ahora):
                _actualizar(b["id"], avisos=2)
                avisos.append({"b": b, "tipo": "bloque", "botones": botones_inicio(b["id"]), "que": "",
                               "linea": f"{_h12(b['hora'])} {b.get('emoji') or ''} {b['titulo']}",
                               "texto": f"🌿 {_h12(b['hora'])}: {b.get('emoji') or ''} {b['titulo']}. "
                                        "Cuando esté listo, señor."})
            continue
        if es_ajedrez(b) and b["avisos"] == 0 and ahora >= inicio and modo_activo.get("id") != "ajedrez":
            restante = max(15, int((fin - ahora).total_seconds() // 60))
            await _iniciar(b, restante, "horario")     # YouTube habilitado para ajedrez; el tiempo cuenta solo si confirma
            modo_activo = modes_service.estado()
            continue
        if b["avisos"] == 0 and ahora >= fin - timedelta(minutes=5):
            continue                                  # ya casi termina: preguntar «¿arrancamos?» no sirve
        # Los tiempos del rescate y del bloqueo cuentan desde el PRIMER aviso (si se avisó tarde porque estaba
        # en silencio, no se le cae encima el segundo aviso un minuto después)
        base = max(inicio, _primer_aviso(b, ahora) or inicio)
        if b["avisos"] == 0:
            if en_silencio(ahora):
                continue                              # cuando vuelva a escribir, se le avisa lo que esté en curso
            _actualizar(b["id"], avisos=1)
            pdb.guardar_ajuste(f"aviso1:{b['id']}", _hhmm(ahora))
            extra = " (segunda vez que lo movemos, ¡ahora sí!)" if b["posposiciones"] >= 2 else ""
            tarde = ahora >= inicio + timedelta(minutes=PREAVISO_MIN)
            fin_txt = _hhmm(inicio + timedelta(minutes=int(b["duracion"])))
            que = f"\n📋 {b['descripcion']}" if b.get("descripcion") else ""
            try:
                from . import estudio_guia
                que += estudio_guia.linea_aviso(b)
            except Exception:
                pass
            ofrece = None
            try:                                       # 12 m.: ¿bloque o descanso antes del almuerzo?
                from . import estudio_franjas
                ofrece = None if tarde else estudio_franjas.oferta_descanso(b)
            except Exception as e:
                print(f"⚠️ Descanso antes del almuerzo: {e!r}")
            if ofrece:
                avisos.append({"b": b, "tipo": "bloque", "botones": ofrece["botones"], "que": "",
                               "linea": f"{_h12(b['hora'])} {b.get('emoji') or ''} {b['titulo']} ({b['duracion']} min)",
                               "texto": ofrece["texto"]})
                continue
            avisos.append({"b": b, "tipo": "bloque", "botones": botones_inicio(b["id"]), "que": que,
                           "linea": f"{_h12(b['hora'])} {b.get('emoji') or ''} {b['titulo']} ({b['duracion']} min)",
                           "texto": (f"🕗 Señor, desde las {_h12(b['hora'])} tocaba {b.get('emoji') or ''} {b['titulo']} "
                                     f"(hasta las {_h12(fin_txt)}). ¿Arrancamos con lo que queda? (o dígame «comenzaré "
                                     f"con …»)") if tarde else
                                    (f"🕗 Son las {_h12(b['hora'])}: {b.get('emoji') or ''} {b['titulo']} "
                                     f"({b['duracion']} min){extra}. ¿Arrancamos? (o dígame «comenzaré con …»)")})
        elif b["avisos"] == 1 and ahora >= base + timedelta(minutes=AVISO_RESCATE_MIN) and clave in CON_ALERTA:
            if en_silencio(ahora):
                continue                              # no respondió: no se insiste (ni se bloquea)
            _actualizar(b["id"], avisos=2)
            bloquea = clave in BLOQUEABLES and _puede_bloquear(ahora)
            cola = (" Si en un rato sigue sin arrancar, bloqueo las distracciones." if bloquea
                    else " ¿Lo hacemos ahora o lo muevo?")
            avisos.append({"b": b, "tipo": "procrastinacion",
                           "botones": botones_procrastinacion(b["id"], clave in BLOQUEABLES),
                           "linea": f"{b.get('emoji') or ''} {b['titulo']} (debía empezar a las {_h12(b['hora'])})",
                           "texto": f"⚠️ Señor, «{b['titulo']}» debía empezar a las {_h12(b['hora'])} y aún no "
                                    f"arranca.{cola}"})
        elif (b["avisos"] == 2 and ahora >= base + timedelta(
                minutes=min(BLOQUEO_AUTOMATICO_MIN, max(AVISO_RESCATE_MIN + 5, b["duracion"] - 5)))
              and clave in BLOQUEABLES and not modo_activo.get("activo")):
            _actualizar(b["id"], avisos=3)
            if not _puede_bloquear(ahora):
                continue                              # no ha escrito en 2 h: no está al pie del PC, bloquear no sirve
            r = await _bloquear(b, ahora)
            await _avisar(f"🔒 «{b['titulo']}» sigue sin arrancar. {r} Cuando arranque, toque «Ya estoy» para que "
                          f"el tiempo cuente. Vamos, señor: lo difícil es empezar.",
                          [[_b("✅ Ya estoy", b["id"], "confirmar"), _b("✖️ Hoy no", b["id"], "omitir")]],
                          tipo="procrastinacion")
            modo_activo = modes_service.estado()

    if preavisos and not en_silencio(ahora) and not avisos:
        texto = " · ".join(f"{p.get('emoji') or ''} {p['titulo']} ({_h12(p['hora'])})" for p in preavisos)
        await _avisar(f"⏳ En {PREAVISO_MIN} min: {texto}.", [])
    await _enviar_avisos(avisos, ahora)

    await _vigilar_distracciones(ahora)
    try:                                       # Fase ESTUDIO: guía de microbloques de la franja en curso
        from . import estudio_guia
        await estudio_guia.tic(ahora)
    except Exception as e:
        print(f"⚠️ Guía de la franja: {e!r}")
    try:                                       # recordatorios y tareas con hora · preguntas sin respuesta
        from . import agenda
        await agenda.tic(ahora)
    except Exception as e:
        print(f"⚠️ Agenda: {e!r}")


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
        sin_confirmar = not (modes_service._activo or {}).get("confirmado", True)
        r = await modes_service.terminar(completado=False, silencioso=True)
        if sin_confirmar and en_silencio(ahora):
            return True                               # no está: se corta el modo sin escribirle
        await _avisar(f"{b.get('emoji') or '🕗'} Son las {_h12(b['hora'])}: {b['titulo']}. Terminé el modo "
                      f"{modo.get('nombre', '').lower()} para que pueda ir tranquilo. {r.get('respuesta', '')}",
                      [[{"texto": f"🔁 Retomar {modo.get('nombre', 'el modo').lower()}",
                         "data": f"chat:modo {modo.get('id', 'estudio')}"}]]
                      + ((r.get("accion") or {}).get("botones") or []))
        return True
    return False


async def _bloquear(b: dict, ahora: datetime, origen: str = "procrastinacion") -> str:
    """Bloquea distracciones el resto del bloque (modo enfoque del tipo de actividad).
    Si lo activa Jarvis solo (origen «procrastinacion»), el tiempo cuenta únicamente cuando el señor confirme."""
    from . import modes_service
    fin = _dt(ahora.date(), b["hora"]) + timedelta(minutes=b["duracion"])
    minutos = max(10, int((fin - ahora).total_seconds() // 60))
    modo = modo_para(b) or "estudio"
    r = await modes_service.iniciar(modo, origen, minutos, objetivo_id=b.get("objetivo_id"),
                                    bloque_dia_id=b["id"])
    _actualizar(b["id"], estado="iniciado", inicio_real=_hhmm(ahora))
    total = ((r or {}).get("modo") or {}).get("restante_total_seg")
    minutos = -(-int(total) // 60) if total else minutos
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
                                                                                                    "reemplazado") \
                or b.get("franja_tipo") == "descanso":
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
            ya_confirmado = (modes_service._activo or {}).get("confirmado", True)
            await modes_service.iniciar("estudio", "procrastinacion", restante,
                                        bloque_dia_id=actual["id"] if actual["id"] > 0 else None,
                                        confirmado=ya_confirmado)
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
    """Primer espacio libre desde dentro de 15 min, sin encimar nada y antes de las 7:30 p. m."""
    from . import horario_reglas as rg
    b = obtener_dia(excluir) if excluir and excluir > 0 else None
    desde = pdb.ahora().hour * 60 + pdb.ahora().minute + 15
    t = rg.hueco(b, fecha, desde) if b else rg.primer_libre(fecha, duracion, desde)
    return _hhmm_m(t) if t is not None else None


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

    if origen != "horario":
        marcar_interaccion()

    from . import modes_service
    sesion = modes_service._activo or {}
    if accion_ in ("confirmar", "empezar") and sesion.get("bloque_dia_id") == bd_id:
        # El modo ya estaba corriendo para este bloque (lo activó Jarvis): «Ya empecé» = confirmación
        return modes_service.confirmar()
    if accion_ == "confirmar":
        return await _iniciar(b, b["duracion"], origen)

    if accion_.startswith("cuenta:") or accion_ == "nocuenta":
        return confirmar_sesion(bd_id, int(accion_.split(":")[1]) if accion_ != "nocuenta" else 0)

    if accion_ == "empezar":
        return await _iniciar(b, b["duracion"], origen)

    if accion_ == "bloquear":
        r = await _bloquear(b, pdb.ahora(), origen)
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
        from . import horario_reglas as rg
        ahora_m = pdb.ahora().hour * 60 + pdb.ahora().minute
        t = rg.hueco(b, pdb.hoy(), ahora_m + POSPONER_MIN)
        if t is None:
            c = rg.Cambios()
            rg.cancelar(b, "no quedó espacio en su horario", False, c)
            c.sync()
            return {"respuesta": f"Señor, ya no queda espacio para {b['titulo'].lower()} dentro de su horario de hoy "
                                 "(sin encimar nada y antes de las 7:30 p. m.). Queda como incumplido.",
                    "accion": None}
        nueva = _hhmm_m(t)
        c = rg.Cambios()
        rg.limpiar_huecos(pdb.hoy(), t, t + int(b["duracion"]), c, bd_id)
        c.sync()
        _actualizar(bd_id, estado="pospuesto", hora=nueva, avisos=0, preaviso=1,
                    posposiciones=b["posposiciones"] + 1)
        if b.get("evento_id"):
            from . import planificador
            asyncio.create_task(planificador.sincronizar_eventos([bd_id]))
        texto = f"⏰ Listo, le recuerdo a las {_h12(nueva)}."
        if b["posposiciones"] + 1 >= 2:
            texto += " Ojo: ya lo pospuso dos veces. ¿Y si a las " + _h12(nueva) + " hace solo la versión corta?"
        return {"respuesta": texto, "accion": None}

    if accion_ == "mover":
        from . import horario_reglas as rg
        if hora:                                    # hora que pidió el señor: se respeta sin encimar nada fijo
            from . import horario_edicion as ed
            r = ed.mover(bd_id, pdb.hoy(), hora)
            if not r["texto"].startswith("⚠️"):
                _actualizar(bd_id, estado="reprogramado")
            return {"respuesta": r["texto"], "accion": None}
        ahora_m = pdb.ahora().hour * 60 + pdb.ahora().minute
        t = rg.hueco(b, pdb.hoy(), ahora_m + 15)
        if t is None:
            return {"respuesta": f"Hoy ya no queda espacio para {b['titulo'].lower()} dentro de su horario (antes de "
                                 "las 7:30 p. m. y sin encimar nada). ¿Hacemos la versión corta ahora u omitimos?",
                    "accion": {"tipo": "botones", "botones": [[_b("⚡ Versión corta ya", bd_id, "corta"),
                                                               _b("✖️ Omitir", bd_id, "omitir")]]}}
        nueva = _hhmm_m(t)
        c = rg.Cambios()
        rg.limpiar_huecos(pdb.hoy(), t, t + int(b["duracion"]), c, bd_id)
        c.sync()
        _actualizar(bd_id, estado="reprogramado", hora=nueva, avisos=0, preaviso=0,
                    posposiciones=b["posposiciones"] + 1)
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


def _sumar(objetivo_id: int | None, minutos: int) -> str:
    if not objetivo_id or minutos < 5:
        return ""
    o = obj.obtener(objetivo_id)
    if not o:
        return ""
    cant = {"horas": round(minutos / 60, 2), "diario": minutos, "veces": 1 if minutos >= 15 else 0}[o["tipo"]]
    if not cant:
        return ""
    r = obj.registrar(objetivo_id, cant, origen="modo")
    que = "1 vez" if o["tipo"] == "veces" else f"{minutos} min"
    return f"Sumé {que} a {o['nombre']} ({r['progreso']['texto']})."


def registrar_sin_confirmar(bloque_dia_id: int | None, minutos: int) -> str:
    """Modo que activó Jarvis solo y el señor nunca confirmó: no se suma nada; queda la pregunta."""
    b = obtener_dia(bloque_dia_id) if bloque_dia_id else None
    if not b:
        return ""
    _actualizar(bloque_dia_id, estado="omitido", motivo="sin confirmar")
    return f"No sumé tiempo a {b['titulo'].lower()} porque no me confirmó que estaba en eso."


def confirmar_sesion(bd_id: int, minutos: int) -> dict:
    """Respuesta a «¿Estuvo estudiando…?» al final de un modo sin confirmar."""
    b = obtener_dia(bd_id)
    if not b:
        return {"respuesta": "No encontré ese bloque.", "accion": None}
    if not minutos:
        _actualizar(bd_id, estado="omitido", motivo="no lo hizo")
        return {"respuesta": f"Entendido, señor: {b['titulo'].lower()} no cuenta hoy. Si quiere, lo reacomodo "
                             "(«muévelo a las …»).", "accion": None}
    completo = minutos >= int(b["duracion"]) - 5
    _actualizar(bd_id, estado="hecho" if completo else "parcial", motivo="" if completo else "confirmado a medias")
    texto = _sumar(b.get("objetivo_id"), minutos)
    return {"respuesta": f"✅ Anotado: {minutos} min de {b['titulo'].lower()}. {texto}".strip(), "accion": None}


def registrar_fin_de_modo(objetivo_id: int | None, bloque_dia_id: int | None, minutos: int, completado: bool) -> str:
    """La llama modes_service al terminar un modo CONFIRMADO por el señor. Devuelve texto para el resumen."""
    texto = ""
    if bloque_dia_id and obtener_dia(bloque_dia_id):
        _actualizar(bloque_dia_id, estado="hecho" if completado else ("parcial" if minutos >= 5 else "omitido"),
                    motivo="" if completado else "terminado antes")
    return _sumar(objetivo_id, minutos) or texto


# ════════════════════════════════════════════════════════════
#  Reporte del día («hoy me levanté a las 9, hice inglés de 10 a 11, DataCamp no…»)
# ════════════════════════════════════════════════════════════

def _hora_ok(h: str | None) -> str | None:
    m = re.match(r"^\s*(\d{1,2})(?::(\d{2}))?\s*$", h or "")
    if not m or int(m.group(1)) > 23 or int(m.group(2) or 0) > 59:
        return None
    return f"{int(m.group(1)):02d}:{int(m.group(2) or 0):02d}"


def _buscar_bloque(fecha: date, actividad: str, usados: set, cerca: str | None = None) -> dict | None:
    from . import horario_edicion as ed
    from .music_service import norm
    clave, t = ed.clave_de(actividad), norm(actividad)
    cands = [b for b in bloques_de(fecha) if b["id"] not in usados and b.get("tipo") not in ("lista", "hueco")
             and b["estado"] != "reemplazado"]
    por_titulo = [b for b in cands if len(t) >= 3 and (norm(b["titulo"]) in t or t in norm(b["titulo"]))]
    if clave and any(b.get("clave") == clave for b in cands):
        cands = [b for b in cands if b.get("clave") == clave]
    else:
        cands = por_titulo
    if not cands:
        return None
    ref = _m(cerca) if cerca else pdb.ahora().hour * 60 + pdb.ahora().minute
    # Primero lo que aún no está hecho; entre esos, el más cercano a la hora que dijo
    return min(cands, key=lambda b: (b["estado"] == "hecho", abs(_m(b["hora"]) - ref)))


def _objetivo_de(actividad: str) -> int | None:
    from . import horario_edicion as ed
    from . import planificador as pl
    clave = ed.clave_de(actividad)
    oid = pl._objetivo_id(ed._actividad(clave).get("objetivo")) if clave else None
    if not oid:
        o = obj.buscar(actividad)
        oid = o["id"] if o else None
    return oid


async def reportar_dia(despertar: str | None = None, hechas: list | None = None, ahora_hace: dict | None = None,
                       despues: list | None = None, eventos: list | None = None,
                       resto_descanso: bool = False) -> dict:
    """Aplica un reporte libre del señor: marca lo hecho/omitido (y SOLO eso suma tiempo: él lo confirmó),
    arranca lo que está haciendo ahora, acomoda lo que sigue y pregunta por lo que no mencionó."""
    from . import horario_atajos, horario_edicion as ed
    marcar_interaccion()
    hoy, ahora = pdb.hoy(), pdb.ahora()
    usados: set = set()
    omitidos: set = set()                 # lo que no hizo puede volver a aparecer en «después» (se mueve, no se duplica)
    lineas: list[str] = []
    cap = lambda x: x[:1].upper() + x[1:]
    botones: list = []

    if _hora_ok(despertar):
        d = next((b for b in bloques_de(hoy) if b.get("clave") == "despertar"), None)
        if d:
            _actualizar(d["id"], estado="hecho", inicio_real=_hora_ok(despertar), avisos=2)
            usados.add(d["id"])
        lineas.append(f"⏰ Se levantó a las {_h12(_hora_ok(despertar))}")

    for it in hechas or []:
        actividad = (it.get("actividad") or "").strip()
        if not actividad:
            continue
        estado = it.get("estado") if it.get("estado") in ("hecho", "parcial", "omitido") else "hecho"
        desde, hasta = _hora_ok(it.get("desde")), _hora_ok(it.get("hasta"))
        minutos = int(it.get("minutos") or 0) or ((_m(hasta) - _m(desde)) if desde and hasta and hasta > desde else 0)
        b = _buscar_bloque(hoy, actividad, usados, desde)
        if b:
            usados.add(b["id"])
        if estado == "omitido":
            if b:
                _actualizar(b["id"], estado="omitido", motivo=it.get("motivo") or "reportado: no lo hizo")
                omitidos.add(b["id"])
            lineas.append(f"✖️ {b['titulo'] if b else actividad}: no se hizo.")
            continue
        if b and b["estado"] == "hecho":
            lineas.append(f"✅ {b['titulo']}: ya estaba registrado (no lo sumo dos veces).")
            continue
        if not minutos and estado == "hecho" and b:
            minutos = int(b["duracion"])
        if b:
            _actualizar(b["id"], estado=estado, motivo="reportado" if estado == "hecho" else "reportado a medias",
                        **({"inicio_real": desde} if desde else {}))
            oid = b.get("objetivo_id")
            nombre = b["titulo"]
        else:
            hora = desde or _hhmm(ahora - timedelta(minutes=minutos or 30))
            nid = pdb.ejecutar(
                "INSERT INTO bloques_dia (bloque_id, fecha, titulo, objetivo_id, hora, hora_plan, duracion, avisos, "
                "estado, clave, tipo, emoji, origen, fijo) VALUES (NULL,?,?,?,?,?,?,3,?, 'extra', 'extra', '📝', "
                "'reporte', 1)",
                (hoy.isoformat(), cap(actividad[:80]), _objetivo_de(actividad), hora, hora, minutos or 30,
                 estado))
            usados.add(nid)
            oid, nombre = _objetivo_de(actividad), cap(actividad)
        rango = f" ({_h12(desde)}–{_h12(hasta)})" if desde and hasta else (f" ({minutos} min)" if minutos else "")
        suma = _sumar(oid, minutos) if minutos else ""
        if estado == "parcial" and not minutos:
            suma = "¿Cuántos minutos fueron, más o menos? Así lo sumo."
        lineas.append(f"{'✅' if estado == 'hecho' else '🟡'} {nombre}{rango}. {suma}".strip())

    if ahora_hace and (ahora_hace.get("actividad") or "").strip():
        r = await horario_atajos.comenzar(ahora_hace["actividad"], int(ahora_hace.get("minutos") or 0) or None)
        lineas.append(f"▶️ Ahora: {r.get('respuesta', '')}")
        b = _buscar_bloque(hoy, ahora_hace["actividad"], set())
        if b:
            usados.add(b["id"])

    from . import horario_reglas as rg
    ahora_m = ahora.hour * 60 + ahora.minute

    # Eventos («voy a un evento de la iglesia de 5 a 7»): fijos, cancelan lo que había en ese rato
    for ev in eventos or []:
        desde, hasta = _hora_ok(ev.get("desde")), _hora_ok(ev.get("hasta"))
        if not desde:
            continue
        fin = _m(hasta) if hasta and _m(hasta) > _m(desde) else _m(desde) + int(ev.get("minutos") or 60)
        r = rg.insertar_evento(hoy, _m(desde), fin, cap((ev.get("titulo") or "Evento").strip()))
        if r.get("id"):
            usados.add(r["id"])
        lineas.append(r["texto"])

    for it in despues or []:
        actividad = (it.get("actividad") or "").strip()
        if not actividad:
            continue
        hora, minutos = _hora_ok(it.get("hora")), int(it.get("minutos") or 0)
        b = _buscar_bloque(hoy, actividad, usados - omitidos, hora)
        if b and b["estado"] in ("pendiente", "reprogramado", "pospuesto", "omitido", "parcial"):
            usados.add(b["id"])
            if not hora and b["estado"] in ("omitido", "parcial"):
                t = rg.hueco(b, hoy, ahora_m)
                hora = _hhmm_m(t) if t is not None else None
                if not hora:
                    lineas.append(f"⚠️ {b['titulo']}: ya no cabe hoy en su horario (sin encimar nada, antes de las "
                                  "7:30 p. m.).")
                    continue
            if hora and (hora != b["hora"] or b["estado"] in ("omitido", "parcial")):
                lineas.append(ed.mover(b["id"], hoy, hora)["texto"])
            else:
                lineas.append(f"👍 {b['titulo']} sigue a las {_h12(b['hora'])}.")
        else:
            if not hora:
                t = rg.primer_libre(hoy, minutos or 60, ahora_m)
                hora = _hhmm_m(t) if t is not None else None
            if not hora:
                lineas.append(f"⚠️ {actividad}: ya no cabe hoy en su horario (antes de las 7:30 p. m.).")
                continue
            r = ed.agregar(hoy, hora, minutos or 60, cap(actividad))
            if r.get("id"):
                usados.add(r["id"])
            lineas.append(r["texto"])

    if resto_descanso:
        quitados = []
        c = rg.Cambios()
        for b in rg.activos(hoy):
            i_, _f = rg.intervalo(b)
            if (i_ >= ahora_m and b["id"] not in usados and b["estado"] != "iniciado" and not rg.es_fijo(b)
                    and rg.prioridad(b, hoy) < 80):
                rg.cancelar(b, "el resto del día es descanso", True, c)
                quitados.append(b["titulo"])
        c.sync()
        lineas.append("😌 El resto del día es descanso" + (f": quité {', '.join(quitados)}." if quitados else "."))

    rg.ordenar_dia(hoy)

    # Lo que no mencionó: no se asume nada. Se pregunta y se ofrece hueco (dentro de su ventana).
    faltan = [b for b in _sin_reportar(ahora) + _pendientes_de_confirmar(hoy) if b["id"] not in usados]
    if faltan:
        lineas.append("\n❓ No me contó de: " + ", ".join(f"{b['titulo']} ({_h12(b['hora'])})" for b in faltan[:6])
                      + ". No lo doy por hecho; si lo hizo, dígame y lo sumo.")
        for b in faltan[:3]:
            fila = [_b(f"✅ {b['titulo'][:18]}: sí", b["id"], "hecho"), _b("✖️ No", b["id"], "omitir:tiempo")]
            t = None if resto_descanso else rg.hueco(b, hoy, ahora_m)
            if t is not None:
                fila.insert(1, _b(f"🔄 A las {_h12(_hhmm_m(t))}", b["id"], f"mover:{_hhmm_m(t).replace(':', '')}"))
            botones.append(fila)
    restante = [b for b in _visibles(bloques_de(hoy)) if b["estado"] in ("pendiente", "reprogramado", "pospuesto",
                                                                          "iniciado")
                and _m(b.get("inicio_real") or b["hora"]) + int(b["duracion"]) > ahora.hour * 60 + ahora.minute]
    restante.sort(key=lambda b: _m(b.get("inicio_real") or b["hora"]) if b["estado"] == "iniciado" else _m(b["hora"]))
    plan = "\n".join(f"  • {_h12(b.get('inicio_real') or b['hora']) if b['estado'] == 'iniciado' else _h12(b['hora'])} "
                     f"{b.get('emoji') or ''} {b['titulo']} ({b['duracion']} min)"
                     f"{' ← ahora' if b['estado'] == 'iniciado' else ''}" for b in restante) or "  (nada más por hoy)"
    return {"texto": "\n".join(lineas), "lo_que_sigue": plan, "botones": botones}


def _hhmm_m(t: int) -> str:
    return f"{t // 60:02d}:{t % 60:02d}"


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


CHECKIN_SIN_INTERACCION_MIN = 180


def _pendientes_de_confirmar(fecha: date) -> list[dict]:
    return [b for b in bloques_de(fecha) if b["estado"] == "omitido" and b.get("motivo") == "sin confirmar"]


def _sin_reportar(ahora: datetime) -> list[dict]:
    """Bloques con alerta cuya hora ya pasó y siguen pendientes (nadie dijo si se hicieron)."""
    return [b for b in bloques_de(ahora.date())
            if (b["estado"] in ("pendiente", "pospuesto", "reprogramado")
                or (b["estado"] == "omitido" and (b.get("motivo") or "").startswith("incumplido: pasó")
                    and not b.get("verificado")))
            and (b.get("clave") or "") in CON_ALERTA
            and _dt(ahora.date(), b["hora"]) + timedelta(minutes=int(b["duracion"])) <= ahora]


async def checkin_reporte():
    """12:30 p. m. y 5:30 p. m.: si el señor lleva ~3 h sin escribir (o no ha escrito hoy), un solo mensaje
    para que cuente cómo va el día; con eso se reacomoda el horario (herramienta reportar_dia).
    Va aunque Jarvis esté en silencio: es la puerta de vuelta, sin insistir."""
    from . import modes_service
    ahora = pdb.ahora()
    m = minutos_sin_interaccion(ahora)
    if m is not None and m < CHECKIN_SIN_INTERACCION_MIN:
        return
    sesion = modes_service._activo or {}
    if sesion and sesion.get("confirmado", True):
        return                                          # está en algo que él mismo confirmó: no se interrumpe
    pasados = _sin_reportar(ahora)
    dudas = _pendientes_de_confirmar(ahora.date())
    if not pasados and not dudas and m is not None:
        return
    lineas = [f"  • {_h12(b['hora'])} {b['titulo']}" for b in pasados[:6]]
    lineas += [f"  • {_h12(b['hora'])} {b['titulo']} (el modo estuvo activo, sin confirmar)" for b in dudas[:4]]
    detalle = ("\n\nNo sé cómo le fue con:\n" + "\n".join(lineas)) if lineas else ""
    await _avisar("👋 Señor, ¿cómo va el día? Cuénteme en un mensaje lo que ha hecho y lo que sigue (por ejemplo: "
                  "«me levanté a las 9, hice inglés de 10 a 11, DataCamp no, ahora voy a almorzar»), y yo acomodo "
                  f"el horario.{detalle}", [], tipo="checkin")


async def checkin():
    """Check-in proactivo (2:00 p. m.): solo escribe si hay algo concreto que hacer y el señor no está en
    silencio (si no ha respondido los avisos, no se le insiste)."""
    from . import modes_service
    if modes_service.estado().get("activo") or en_silencio():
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
    await _avisar(f"🕒 Check-in rápido, señor. Hoy aún le falta:\n{lista}\n\n¿Arrancamos con {top['sugerencia']}? "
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
