"""
backend/services/horario_atajos.py — Órdenes rápidas del horario (sin pasar por la IA)

  «Acabo de despertarme»                → anota la hora; si es tarde, pregunta si reprograma el día
  «Reprograma mi día desde ahora»       → rutina de mañana desde ya; lo perdido se reacomoda o se propone
  «Comenzaré con inglés»                → arranca el bloque (modo enfoque si es estudio) y avisa al terminar
  «Voy a aprovechar para X [por 40 min]» → lo agrega al horario desde ya
  «Mañana no trabajo» · «el viernes no trabajo»
  «Gimnasio temprano mañana» · «Programa ayudar con el almuerzo mañana» · «programar X el AAAA-MM-DD a las HH:MM»
  «Horario de mañana» · «Horario de hoy»
  «El horario de mañana está bien» · «Quiero cambiar el horario de mañana»
Lo demás (renombrar, mover, agregar «mañana a las 3 llevo las sillas…») lo resuelve Claude con
la herramienta editar_horario.
"""
import asyncio
import re
from datetime import timedelta

from . import horario_edicion as ed
from . import planificador as pl
from . import productividad_db as pdb
from .music_service import norm

RUTINA = ("desayuno", "cicla_trote", "ducha", "biblia")


def _suave(texto: str) -> str:
    """minúsculas y sin tildes, pero conserva «:» y «-» (horas y fechas)."""
    import unicodedata
    t = unicodedata.normalize("NFD", texto.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[¿?¡!.,;«»\"']+", " ", t)).strip()


def _limpio(texto: str) -> str:
    return re.sub(r"^\s*(?:(?:oye|hey)\s+)?jarvis[,.\s]*", "", texto.strip(), flags=re.I)


# ── Despertar ─────────────────────────────────────────────────

def despertar() -> dict:
    hoy = pdb.hoy()
    ahora = pdb.ahora()
    b = pdb.fila("SELECT * FROM bloques_dia WHERE fecha = ? AND clave = 'despertar'", (hoy.isoformat(),))
    if b and not b.get("hora_real"):
        txt = pl.registrar_despertar(b["id"])
    else:
        txt = f"☀️ Buenos días, señor. Anoté que se levantó a las {pl.h12(ahora.strftime('%H:%M'))}."
    tarde = (ahora.hour * 60 + ahora.minute) - pl._m(b["hora"]) if b else 0
    perdido = [f for f in pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND estado IN ('pendiente', "
                                    "'reprogramado') AND tipo NOT IN ('lista', 'reunion', 'hueco') "
                                    "AND clave NOT IN ('despertar') AND hora < ? ORDER BY hora",
                                    (hoy.isoformat(), ahora.strftime("%H:%M")))]
    if tarde > 15 and perdido:
        nombres = ", ".join(f"{f['emoji']} {f['titulo'].lower()}" for f in perdido[:4])
        txt += (f"\n\nSegún el plan ya debían haber pasado: {nombres}. ¿Reprogramo el día desde ahora? "
                "(desayuno, " + ("cicla, " if any(f["clave"] == "cicla_trote" for f in perdido) else "") +
                "ducha y Biblia, y reacomodo lo demás)")
        return {"respuesta": txt, "accion": {"tipo": "botones", "botones": [[
            {"texto": "🔄 Sí, reprogramar", "data": "chat:reprograma mi dia desde ahora"},
            {"texto": "Dejarlo así", "data": "chat:deja el horario como esta"}]]}}
    return {"respuesta": txt + "\nA desayunar: 20 minutos y seguimos con la rutina.", "accion": None}


async def reprogramar_desde_ahora() -> dict:
    hoy = pdb.hoy()
    ahora = pdb.ahora()
    t = ahora.hour * 60 + ahora.minute
    t = t + (5 - t % 5) % 5                              # redondea a 5 min
    lineas, cambiados = [], []
    filas = pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND estado IN ('pendiente', 'reprogramado', "
                      "'pospuesto') AND tipo NOT IN ('lista', 'reunion') ORDER BY hora", (hoy.isoformat(),))
    for clave in RUTINA:
        f = next((x for x in filas if x["clave"] == clave), None)
        if not f:
            continue
        pdb.ejecutar("UPDATE bloques_dia SET hora = ?, avisos = 0, preaviso = 0, estado = 'reprogramado' WHERE id = ?",
                     (pl._hhmm(t), f["id"]))
        lineas.append((t, f"{pl.h12(t)} {f['emoji']} {f['titulo']}"))
        cambiados.append(f["id"])
        t += f["duracion"]
    fin_rutina = t
    propuestas = []
    for f in filas:
        if f["clave"] in RUTINA or f["clave"] in ("despertar", "revision", "verificacion"):
            continue
        ini, fin = pl._m(f["hora"]), pl._m(f["hora"]) + f["duracion"]
        if ini >= fin_rutina:
            continue
        if f["clave"] == "trabajo":                      # el trabajo arranca al terminar la rutina
            if fin > fin_rutina:
                pdb.ejecutar("UPDATE bloques_dia SET hora = ?, duracion = ? WHERE id = ?",
                             (pl._hhmm(fin_rutina), fin - fin_rutina, f["id"]))
                lineas.append((fin_rutina, f"{pl.h12(fin_rutina)} 💼 Trabajo (desde que termine la rutina)"))
                cambiados.append(f["id"])
            else:
                pdb.ejecutar("UPDATE bloques_dia SET estado = 'reemplazado' WHERE id = ?", (f["id"],))
            continue
        if f["tipo"] == "hueco":
            pdb.ejecutar("DELETE FROM bloques_dia WHERE id = ?", (f["id"],))
            continue
        prop = await asyncio.to_thread(pl.proponer, f["clave"], f["duracion"], hoy, f["id"])
        if prop["hoy"]:
            _, nt = prop["hoy"]
            pdb.ejecutar("UPDATE bloques_dia SET hora = ?, avisos = 0, preaviso = 0, estado = 'reprogramado' WHERE id = ?",
                         (pl._hhmm(nt), f["id"]))
            lineas.append((nt, f"{pl.h12(nt)} {f['emoji']} {f['titulo']} (reacomodado)"))
            cambiados.append(f["id"])
        else:
            pdb.ejecutar("UPDATE bloques_dia SET estado = 'pospuesto', hora = ? WHERE id = ?",
                         (pl._hhmm(fin_rutina), f["id"]))
            propuestas.append((f, prop))
    ed._sync(cambiados)
    texto = "🔄 Listo, día reprogramado desde ahora:\n" + "\n".join(x for _, x in sorted(lineas))
    botones = []
    for f, prop in propuestas[:2]:
        t_txt, b = pl.texto_propuesta(f["titulo"], prop)
        texto += "\n\n" + t_txt
        botones += b
    return {"respuesta": texto, "accion": {"tipo": "botones", "botones": botones} if botones else None}


# ── Comenzar una actividad ────────────────────────────────────

async def _avisar_al_terminar(bid: int, minutos: int):
    from . import horario_service
    try:
        if minutos > 10:
            await asyncio.sleep((minutos - 5) * 60)
            b = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bid,))
            if b and b["estado"] == "iniciado":
                await horario_service._avisar(f"⏳ Quedan 5 minutos de {b['titulo'].lower()}, señor.", [])
            await asyncio.sleep(5 * 60)
        else:
            await asyncio.sleep(minutos * 60)
        b = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bid,))
        if b and b["estado"] == "iniciado":
            pdb.ejecutar("UPDATE bloques_dia SET estado = 'hecho' WHERE id = ?", (bid,))
            sig = pdb.fila("SELECT * FROM bloques_dia WHERE fecha = ? AND hora >= ? AND estado = 'pendiente' AND tipo "
                           "NOT IN ('lista', 'reunion', 'hueco') ORDER BY hora LIMIT 1",
                           (b["fecha"], pdb.ahora().strftime("%H:%M")))
            extra = f" Lo siguiente: {sig['emoji']} {sig['titulo']} a las {pl.h12(sig['hora'])}." if sig else ""
            await horario_service._avisar(f"✅ Terminó el tiempo de {b['titulo'].lower()}. ¡Bien hecho!{extra}", [])
    except asyncio.CancelledError:
        pass


async def comenzar(que: str, minutos: int | None = None, crear: bool = True) -> dict:
    from . import horario_service, metricas
    hoy = pdb.hoy()
    ahora = pdb.ahora()
    ahora_m = ahora.hour * 60 + ahora.minute
    clave = ed.clave_de(que)
    candidatos = pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND estado IN ('pendiente', 'reprogramado', "
                           "'pospuesto') AND tipo NOT IN ('lista', 'reunion') ORDER BY hora", (hoy.isoformat(),))
    if clave:
        candidatos = [c for c in candidatos if c["clave"] == clave]
    else:
        t = norm(que)
        candidatos = [c for c in candidatos if norm(c["titulo"]) in t or t in norm(c["titulo"])]
    b = min(candidatos, key=lambda c: abs(pl._m(c["hora"]) - ahora_m)) if candidatos else None
    if metricas.es_prueba():
        nombre = b["titulo"] if b else (ed._actividad(clave).get("titulo") or que.strip().capitalize())
        nombre = nombre.replace("{tema}", pl.tema_aprendizaje())
        dur = minutos or (b["duracion"] if b else None)
        extra = f" ({pl.duracion_txt(dur)})" if dur else ""
        return {"respuesta": f"🧪 Arrancaría {nombre}{extra}.", "accion": None}
    if not b:
        if not crear:
            return {"respuesta": "No tengo eso en el horario de hoy.", "accion": None}
        a = ed._actividad(clave)
        dur = minutos or (int(pl._valor(a["duracion"], hoy, pl.tipo_dia(hoy))) if a.get("duracion") else 45)
        nombre = (a.get("titulo") or que.strip().capitalize()).replace("{tema}", pl.tema_aprendizaje())
        r = ed.agregar(hoy, ahora.strftime("%H:%M"), dur, nombre, clave)
        b = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (r["id"],))
    dur = minutos or b["duracion"]
    pdb.ejecutar("UPDATE bloques_dia SET estado = 'iniciado', inicio_real = ?, hora_real = ?, verificado = "
                 "CASE WHEN COALESCE(verificado, '') = '' THEN 'si' ELSE verificado END WHERE id = ?",
                 (ahora.strftime("%H:%M"), ahora.strftime("%H:%M"), b["id"]))
    fin = pl.h12((ahora + timedelta(minutes=dur)).strftime("%H:%M"))
    if b.get("modo") == "estudio":                       # estudio: modo enfoque (bloquea distracciones)
        r = await horario_service._iniciar(b, dur, "voz")
        return {"respuesta": f"▶️ {b['titulo']} hasta las {fin}. Activé el modo enfoque. " + r.get("respuesta", ""),
                "accion": r.get("accion")}
    asyncio.get_running_loop().create_task(_avisar_al_terminar(b["id"], dur))
    return {"respuesta": f"▶️ {b['titulo']} en marcha hasta las {fin} ({pl.duracion_txt(dur)}). Le aviso 5 minutos "
                         "antes de terminar.", "accion": None}


# ── Atajos ────────────────────────────────────────────────────

def _minutos(t: str) -> int | None:
    m = re.search(r"(?:por|durante|unos?)\s+(\d{1,3})\s*(?:min|minutos)", t)
    if m:
        return int(m.group(1))
    m = re.search(r"(?:por|durante)\s+(una|1|dos|2)\s+horas?", t)
    if m:
        return 60 if m.group(1) in ("una", "1") else 120
    return None


async def manejar(texto: str, origen: str = "pc") -> dict | None:
    from . import metricas
    prueba = metricas.es_prueba()
    original = _limpio(texto)
    t = re.sub(r"[¿?¡!.,;]+", " ", norm(original))
    t = re.sub(r"\s+", " ", t).strip()

    def simulado(que: str) -> dict:
        return {"respuesta": f"🧪 {que} (modo prueba: no cambié nada).", "accion": None}

    if re.match(r"^(?:ya )?(?:me )?(?:acabo de (?:despertar|levantar)(?:me)?|me acabo de (?:despertar|levantar)|"
                r"ya me (?:desperte|levante)|me desperte|desperte|me levante|ya estoy despierto)\b", t):
        return simulado("Anotaría la hora de despertar") if prueba else despertar()

    if re.fullmatch(r"reprograma(?:r)? (?:mi |el )?dia(?: desde ahora)?|reorganiza (?:mi |el )?dia", t):
        return simulado("Reprogramaría el día desde ahora") if prueba else await reprogramar_desde_ahora()

    if re.fullmatch(r"deja(?:r)? el horario como esta|dejalo asi", t):
        return {"respuesta": "Entendido, señor. El horario queda como está.", "accion": None}

    m = re.match(r"^(?:comenzare|comenzaré|voy a comenzar|voy a empezar|empezare|empiezo|arranco|inicio|voy a iniciar|"
                 r"comienzo|ya empece|empece)(?: con| a| el| la)? (?P<q>.+)$", t)
    if m and len(m.group("q")) > 2:
        return await comenzar(m.group("q"), _minutos(t))

    m = re.match(r"^(?:voy a aprovechar|aprovechare|aprovecho)(?: (?:este|el) (?:rato|tiempo|espacio|hueco))?"
                 r"(?: para| y| a)? (?P<q>.+)$", t) or \
        re.match(r"^en este (?:rato|tiempo|espacio|hueco) voy a (?P<q>.+)$", t)
    if m and len(m.group("q")) > 2:
        q = re.sub(r"\s+(?:por|durante)\s+.*$", "", m.group("q"))
        return await comenzar(q, _minutos(t))

    m = re.match(r"^(?P<d>manana|pasado manana|hoy|el lunes|el martes|el miercoles|el jueves|el viernes) no "
                 r"(?:voy a )?trabaj(?:o|ar)\b", t) or re.match(r"^no (?:voy a )?trabaj(?:o|ar) (?P<d>manana|hoy|el \w+)", t)
    if m:
        fecha = ed.parsear_fecha(m.group("d"))
        if fecha:
            if prueba:
                return simulado(f"Quitaría el trabajo del {pl.fecha_txt(fecha)}")
            r = await ed.sin_trabajo(fecha)
            return {"respuesta": r["texto"], "accion": None}

    if re.fullmatch(r"gimnasio temprano(?: manana)?|gym temprano(?: manana)?", t):
        if prueba:
            return simulado("Pondría el gimnasio temprano mañana")
        r = await ed.gimnasio_temprano(pdb.hoy() + timedelta(days=1))
        return {"respuesta": r["texto"], "accion": None}

    # «programar X el 2026-12-04 a las 11:30 [reemplazando 123]» (botones) · «programa X mañana»
    m = re.match(r"^programa(?:r|me)? (?P<q>.+?)(?: (?:el|para el|para) (?P<f>\d{4}-\d{2}-\d{2}|manana|hoy|pasado "
                 r"manana|lunes|martes|miercoles|jueves|viernes|sabado|domingo))?(?: a las (?P<h>\d{1,2}:\d{2}))?"
                 r"(?: reemplazando (?P<r>\d+))?$", _suave(original))
    if m and ed.clave_de(m.group("q")):
        fecha = ed.parsear_fecha(m.group("f") or "") or pdb.hoy() + timedelta(days=1)
        if prueba and m.group("h"):
            return simulado(f"Programaría {m.group('q')} a las {pl.h12(m.group('h'))}")
        r = await ed.programar(m.group("q"), fecha, m.group("h"), int(m.group("r")) if m.group("r") else None)
        acc = {"tipo": "botones", "botones": r["botones"]} if r.get("botones") else None
        return {"respuesta": r["texto"], "accion": acc}

    if re.fullmatch(r"(?:cual es |como es |dime |muestrame )?(?:el |mi )?horario (?:de|para) (?P<d>manana|hoy)|"
                    r"que tengo (?:para )?manana", t):
        fecha = pdb.hoy() + timedelta(days=0 if "hoy" in t else 1)
        return {"respuesta": pl.horario_dia_texto(fecha), "accion": None}

    if re.fullmatch(r"el horario de manana esta bien|esta bien el horario(?: de manana)?", t):
        return {"respuesta": "Perfecto, señor. A las 10:00 p. m. lo guardo en su calendario. Que descanse.",
                "accion": None}
    if re.fullmatch(r"quiero cambiar el horario de manana|cambiar (?:algo|el horario)", t):
        return {"respuesta": "Claro. Dígame qué cambio, por ejemplo: «mañana a las 3 p. m. llevo las sillas a arreglar», "
                             "«quita el bloque de trabajo de la mañana», «cámbiale el nombre al almuerzo a 'Ayudar a "
                             "mamá'» o «mueve el inglés a las 5 p. m.».", "accion": None}
    return None
