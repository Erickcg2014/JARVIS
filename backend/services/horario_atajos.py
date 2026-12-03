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
from datetime import datetime, timedelta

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
        pdb.guardar_ajuste("pregunta_reprogramar", ahora.isoformat(timespec="seconds"))   # «sí…» la responde
        txt += (f"\n\nSegún el plan ya debían haber pasado: {nombres}. ¿Reprogramo el día desde ahora? "
                "(desayuno, " + ("cicla, " if any(f["clave"] == "cicla_trote" for f in perdido) else "") +
                "ducha y Biblia, y reacomodo lo demás)")
        return {"respuesta": txt.replace("m..", "m."), "accion": {"tipo": "botones", "botones": [[
            {"texto": "🔄 Sí, reprogramar", "data": "chat:reprograma mi dia desde ahora"},
            {"texto": "Dejarlo así", "data": "chat:deja el horario como esta"}]]}}
    return {"respuesta": (txt + "\nA desayunar: 20 minutos y seguimos con la rutina.").replace("m..", "m."),
            "accion": None}


async def reprogramar_desde_ahora() -> dict:
    pdb.guardar_ajuste("pregunta_reprogramar", None)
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
        else:                                    # no cabe hoy en su ventana: no se encima (antes quedaban
            from . import horario_reglas as rg       # todos «pospuestos» a la misma hora)
            c = rg.Cambios()
            rg.cancelar(f, "no cupo al reprogramar el día", False, c)
            c.sync()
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
    # Fase ESTUDIO: si ahora (±30 min) hay una franja de estudio de eso («comenzaré con DataCamp»), es esa
    t = norm(que)
    franja = [c for c in candidatos if c["clave"] == "trabajo" and c.get("franja_tipo") == "estudio"
              and abs(pl._m(c["hora"]) - ahora_m) <= 30
              and (norm(c["titulo"]).split(" ")[0] in t or clave == "datacamp" and "datacamp" in norm(c["titulo"])
                   or re.search(r"\bestudi", t))]
    if not franja:                                    # ¿ya está en marcha esa franja?
        corriendo = [c for c in pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND clave = 'trabajo' AND "
                                          "estado = 'iniciado' AND franja_tipo = 'estudio'", (hoy.isoformat(),))
                     if pl._m(c["hora"]) <= ahora_m < pl._m(c["hora"]) + int(c["duracion"])
                     and (norm(c["titulo"]).split(" ")[0] in t or re.search(r"\bestudi", t)
                          or clave == "datacamp" and "datacamp" in norm(c["titulo"]))]
        if corriendo:
            c = corriendo[0]
            return {"respuesta": f"▶️ {c['titulo']} ya está en marcha, señor (franja de {pl.h12(c['hora'])}). "
                                 "«¿En qué paso voy?» le dice el microbloque.", "accion": None}
    if franja:
        candidatos = franja
    elif clave:
        candidatos = [c for c in candidatos if c["clave"] == clave
                      and not (clave == "trabajo" and c.get("franja_tipo") == "estudio")] or \
            [c for c in candidatos if c["clave"] == clave]
    else:
        candidatos = [c for c in candidatos if norm(c["titulo"]) in t or t in norm(c["titulo"])]
    b = min(candidatos, key=lambda c: abs(pl._m(c["hora"]) - ahora_m)) if candidatos else None
    if metricas.es_prueba():
        nombre = b["titulo"] if b else (ed._actividad(clave).get("titulo") or que.strip().capitalize())
        nombre = nombre.replace("{tema}", pl.tema_aprendizaje())
        dur = minutos or (b["duracion"] if b else None)
        extra = f" ({pl.duracion_txt(dur)})" if dur else ""
        return {"respuesta": f"🧪 Arrancaría {nombre}{extra}.", "accion": None}
    confirma = None if franja and (modes_service_activo_id() not in (None, franja[0]["id"])) \
        else _confirmar_si_es_la_sesion(que, clave)
    if confirma:
        return confirma
    if not b:
        if not crear:
            return {"respuesta": "No tengo eso en el horario de hoy.", "accion": None}
        a = ed._actividad(clave)
        dur = minutos or (int(pl._valor(a["duracion"], hoy, pl.tipo_dia(hoy))) if a.get("duracion") else 45)
        nombre = (a.get("titulo") or que.strip().capitalize()).replace("{tema}", pl.tema_aprendizaje())
        r = ed.agregar(hoy, ahora.strftime("%H:%M"), dur, nombre, clave, forzar=True)   # ya lo está haciendo
        b = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (r["id"],))
    dur = minutos or b["duracion"]
    if b.get("clave") in ("trabajo", "cierre_estudio") and not minutos:     # la franja termina a su hora
        fin_f = pl._m(b["hora"]) + int(b["duracion"])
        dur = max(5, min(int(b["duracion"]), fin_f - ahora_m))
    pdb.ejecutar("UPDATE bloques_dia SET estado = 'iniciado', inicio_real = ?, hora_real = ?, verificado = "
                 "CASE WHEN COALESCE(verificado, '') = '' THEN 'si' ELSE verificado END WHERE id = ?",
                 (ahora.strftime("%H:%M"), ahora.strftime("%H:%M"), b["id"]))
    fin = pl.h12((ahora + timedelta(minutes=dur)).strftime("%H:%M"))
    if horario_service.es_ajedrez(b):                     # ajedrez: YouTube libre solo para ajedrez
        r = await horario_service._iniciar(b, dur, "voz")
        return {"respuesta": f"♟️ {b['titulo']} hasta las {fin}. YouTube habilitado para sus videos de ajedrez "
                             "(lo demás sigue bloqueado). Lichess también está libre." + _nota_pc(), "accion": None}
    if b.get("modo") == "estudio":                       # estudio: modo enfoque (bloquea distracciones)
        r = await horario_service._iniciar(b, dur, "voz")
        return {"respuesta": f"▶️ {b['titulo']} hasta las {fin}. Activé el modo enfoque. " + r.get("respuesta", ""),
                "accion": r.get("accion")}
    asyncio.get_running_loop().create_task(_avisar_al_terminar(b["id"], dur))
    return {"respuesta": f"▶️ {b['titulo']} en marcha hasta las {fin} ({pl.duracion_txt(dur)}). Le aviso 5 minutos "
                         "antes de terminar.", "accion": None}


def _hora_evento(h: str, mi: str | None, p: str | None) -> int | None:
    """«5» sin a. m./p. m. → 5:00 p. m. (de 1 a 7 se entiende tarde); «9» → 9:00 a. m."""
    h_, m_ = int(h), int(mi or 0)
    if h_ > 23 or m_ > 59:
        return None
    p = (p or "").replace(" ", "")
    if p == "pm" and h_ < 12:
        h_ += 12
    elif p == "am" and h_ == 12:
        h_ = 0
    elif not p and 1 <= h_ <= 7:
        h_ += 12
    return h_ * 60 + m_


def modes_service_activo_id() -> int | None:
    from . import modes_service
    return (modes_service._activo or {}).get("bloque_dia_id")


def _confirmar_si_es_la_sesion(que: str, clave: str | None) -> dict | None:
    """Si ya hay un modo corriendo para ese bloque, «comenzaré con …» no lo reinicia ni duplica el bloque:
    si lo activó Jarvis solo, es la confirmación (desde ahora el tiempo cuenta); si ya contaba, se lo dice."""
    from . import horario_service, modes_service
    s = modes_service._activo or {}
    if not s or not s.get("bloque_dia_id"):
        return None
    bs = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (s["bloque_dia_id"],))
    if not bs or bs["fecha"] != pdb.hoy().isoformat():
        return None                       # sesión vieja (de otro día): no es la que está pidiendo
    if (modes_service.estado().get("restante_total_seg") or 0) <= 0:
        return None
    t = norm(que)
    if clave == "trabajo" and bs.get("franja_tipo") == "estudio":
        return None                       # pide trabajo y lo que corre es una franja de estudio: son distintas
    if ((clave and bs["clave"] == clave) or (t and (t in norm(bs["titulo"]) or norm(bs["titulo"]) in t))
            or (horario_service.es_ajedrez(bs) and "ajedrez" in t)):
        return modes_service.confirmar()
    return None


# ── Ajedrez ───────────────────────────────────────────────────

def _nota_pc() -> str:
    """Con el PC apagado, el modo se registra igual, pero no hay nada que bloquear ni desbloquear."""
    from .seguridad import ROL
    if ROL == "servidor":
        from . import pc_puente
        if not pc_puente.en_linea():
            return " (Su PC está apagado: queda registrado; el desbloqueo aplica cuando lo encienda.)"
    return ""


async def ajedrez(n: str | None = None, unidad: str | None = None) -> dict:
    """Si en el horario de hoy hay ajedrez (ahora o pronto), arranca ese bloque; si no, 1 hora de modo ajedrez."""
    from . import horario_service, modes_service
    minutos = 60
    if n:
        valor = 1 if n == "una" else 0.5 if n == "media" else int(n)
        minutos = int(valor * 60) if unidad and unidad.startswith("hora") else int(valor)
    s = modes_service._activo or {}
    if s.get("id") == "ajedrez" and not s.get("confirmado", True):
        return modes_service.confirmar()                   # ya estaba activo por el horario: ahora cuenta
    hoy, ahora = pdb.hoy(), pdb.ahora()
    ahora_m = ahora.hour * 60 + ahora.minute
    b = next((f for f in pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND estado IN ('pendiente', "
                                   "'reprogramado', 'pospuesto') ORDER BY hora", (hoy.isoformat(),))
              if horario_service.es_ajedrez(f) and pl._m(f["hora"]) - 60 <= ahora_m < pl._m(f["hora"]) + f["duracion"]),
             None)
    if b:
        return await comenzar("ajedrez", None if not n else minutos, crear=False)
    r = await modes_service.iniciar("ajedrez", "voz", minutos)
    fin = pl.h12((ahora + timedelta(minutes=minutos)).strftime("%H:%M"))
    return {"respuesta": f"♟️ Listo, señor: YouTube habilitado para ajedrez hasta las {fin} ({pl.duracion_txt(minutos)}). "
                         "Si se va a otro video, le aviso; a la segunda, lo bloqueo." + _nota_pc(),
            "accion": r.get("accion")}


# ── Terminar una actividad · reuniones · lo que sigue ─────────

NO_CADENA = ("lista", "hueco", "reunion")
SISTEMA = ("despertar", "revision", "verificacion", "plan_semanal", "cama")


def _fin(b: dict) -> int:
    return pl._m(b.get("inicio_real") or b["hora"]) + int(b["duracion"])


def _siguiente(hoy, ahora_m: int, excluir: int | None = None) -> dict | None:
    """Lo próximo por hacer: primero lo atrasado (debía empezar y no ha empezado), luego lo que viene."""
    filas = [f for f in pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND estado IN ('pendiente', "
                                  "'reprogramado', 'pospuesto') ORDER BY hora", (hoy.isoformat(),))
             if f["id"] != excluir and f.get("tipo") not in NO_CADENA and f.get("clave") not in SISTEMA]
    atrasados = [f for f in filas if pl._m(f["hora"]) <= ahora_m < pl._m(f["hora"]) + f["duracion"]
                 or (pl._m(f["hora"]) < ahora_m and f["clave"] in RUTINA)]
    if atrasados:
        return atrasados[0]
    return next((f for f in filas if pl._m(f["hora"]) > ahora_m), None)


def _traer_a_ahora(f: dict, ahora_m: int) -> dict:
    """Si lo siguiente ya debía haber empezado, lo pone desde ahora (el trabajo conserva su hora de fin)."""
    ini = pl._m(f["hora"])
    if ini >= ahora_m:
        return f
    t = ahora_m + (5 - ahora_m % 5) % 5 if ahora_m % 5 else ahora_m
    if f["clave"] == "trabajo" or f.get("tipo") == "trabajo":
        dur = ini + f["duracion"] - t
        if dur < 20:
            pdb.ejecutar("UPDATE bloques_dia SET estado = 'reemplazado' WHERE id = ?", (f["id"],))
            return {**f, "estado": "reemplazado"}
    else:
        dur = f["duracion"]
        # Sin encimar lo que viene: el primer hueco desde ahora dentro de su ventana; si no hay, hoy no va
        from . import horario_reglas as rg
        hueco = rg.hueco(f, pdb.hoy(), t)
        if hueco is None:
            c = rg.Cambios()
            rg.cancelar(f, "ya no cupo en su horario", False, c)
            c.sync()
            return {**f, "estado": "omitido"}
        t = hueco
    # avisos = 1: sin el «¿arrancamos?» repetido; la alerta de los 10 min cuenta desde ahora
    pdb.ejecutar("UPDATE bloques_dia SET hora = ?, duracion = ?, avisos = 1, preaviso = 1, estado = 'reprogramado' "
                 "WHERE id = ?", (pl._hhmm(t), dur, f["id"]))
    ed._sync([f["id"]])
    return {**f, "hora": pl._hhmm(t), "duracion": dur}


def _texto_siguiente(hoy, ahora_m: int, excluir: int | None = None) -> str:
    sig = _siguiente(hoy, ahora_m, excluir)
    if sig:
        sig = _traer_a_ahora(sig, ahora_m)
        if sig.get("estado") in ("reemplazado", "omitido"):
            sig = _siguiente(hoy, ahora_m, sig["id"])
    if not sig:
        return "No queda nada más en el horario de hoy."
    fin = pl.h12(pl._hhmm(pl._m(sig["hora"]) + sig["duracion"]))
    if pl._m(sig["hora"]) <= ahora_m:
        palabra = sig["titulo"].lower().split()[0] if sig["clave"] in RUTINA else sig["titulo"].lower()
        return (f"Ahora sigue {sig['emoji']} {sig['titulo']} ({pl.duracion_txt(sig['duracion'])}, hasta las {fin}). "
                f"Cuando termine, dígame «terminé {palabra}».")
    return f"Lo siguiente: {sig['emoji']} {sig['titulo']} a las {pl.h12(sig['hora'])} (hasta las {fin})."


async def terminar(que: str) -> dict:
    """«Terminé desayuno / ducha / Biblia / la reunión / trabajo» → lo marca hecho y dice qué sigue."""
    from . import horario_service, metricas
    hoy, ahora = pdb.hoy(), pdb.ahora()
    ahora_m = ahora.hour * 60 + ahora.minute
    t = norm(que)
    filas = pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND estado IN ('iniciado', 'pendiente', "
                      "'reprogramado', 'pospuesto') AND tipo NOT IN ('lista', 'hueco') ORDER BY hora", (hoy.isoformat(),))
    if re.search(r"\breunion", t):
        cands = [f for f in filas if f.get("tipo") == "reunion"]
    else:
        clave = ed.clave_de(que)
        cands = [f for f in filas if f["clave"] == clave] if clave else \
            [f for f in filas if t and (norm(f["titulo"]) in t or t in norm(f["titulo"]))]
    if not cands:
        return {"respuesta": (f"No tengo «{que.strip()}» pendiente en el horario de hoy, señor. "
                              + _texto_siguiente(hoy, ahora_m)).replace("m..", "m."), "accion": None}
    iniciados = [f for f in cands if f["estado"] == "iniciado"]
    b = iniciados[0] if iniciados else min(cands, key=lambda f: abs(pl._m(f["hora"]) - ahora_m))
    if metricas.es_prueba():
        return {"respuesta": f"🧪 Marcaría {b['titulo']} como hecho.", "accion": None}
    if b.get("tipo") == "reunion":
        pdb.ejecutar("UPDATE bloques_dia SET estado = 'hecho' WHERE id = ?", (b["id"],))
        pdb.guardar_ajuste("ocupado_hasta", None)
        txt = f"✅ Reunión terminada a las {pl.h12(ahora.strftime('%H:%M'))}."
    else:
        r = await horario_service.accion(b["id"], "hecho", "voz")
        pdb.ejecutar("UPDATE bloques_dia SET verificado = CASE WHEN COALESCE(verificado, '') = '' THEN 'si' "
                     "ELSE verificado END WHERE id = ?", (b["id"],))
        txt = f"✅ Listo: {b.get('emoji') or ''} {b['titulo']}.".replace("  ", " ")
    texto = f"{txt} {_texto_siguiente(hoy, ahora_m, b['id'])}"
    return {"respuesta": texto.replace("m..", "m."), "accion": None}


def en_reunion(que: str = "") -> dict:
    """«Estoy en la reunión (de GBA de las 10)» → pausa los avisos hasta que termine."""
    hoy, ahora = pdb.hoy(), pdb.ahora()
    ahora_m = ahora.hour * 60 + ahora.minute
    reus = pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND tipo = 'reunion' AND estado NOT IN "
                     "('hecho', 'omitido') ORDER BY hora", (hoy.isoformat(),))
    b = next((r for r in reus if pl._m(r["hora"]) - 20 <= ahora_m < pl._m(r["hora"]) + r["duracion"]), None)
    if b:
        fin_m = max(pl._m(b["hora"]) + b["duracion"], ahora_m + 15)
        pdb.ejecutar("UPDATE bloques_dia SET estado = 'iniciado', inicio_real = ? WHERE id = ?",
                     (ahora.strftime("%H:%M"), b["id"]))
    else:
        fin_m = ahora_m + 60                       # no está en el calendario: 1 hora por defecto
    pdb.guardar_ajuste("ocupado_hasta", f"{hoy.isoformat()}T{pl._hhmm(fin_m)}")
    hasta = pl.h12(pl._hhmm(fin_m))
    txt = (f"📞 Entendido, señor: en la reunión hasta las {hasta}. No le mando avisos mientras tanto y corro lo "
           f"que se cruce para después.") if b else \
          (f"📞 Entendido, señor. No la tengo en el calendario: pauso los avisos hasta las {hasta}.")
    return {"respuesta": (txt + " Al salir, dígame «terminé la reunión».").replace("m..", "m."), "accion": None}


# ── Colores en Google Calendar ────────────────────────────────

COLORES_ES = {
    "lavanda": "1", "lila": "1", "morado claro": "1",
    "salvia": "2", "verde claro": "2",
    "uva": "3", "morado": "3", "violeta": "3",
    "flamenco": "4", "rosado": "4", "rosa": "4",
    "platano": "5", "amarillo": "5",
    "mandarina": "6", "naranja": "6",
    "pavo real": "7", "turquesa": "7", "azul claro": "7", "cian": "7", "celeste": "7",
    "grafito": "8", "gris": "8",
    "arandano": "9", "azul": "9", "azul oscuro": "9",
    "albahaca": "10", "verde": "10", "verde oscuro": "10",
    "tomate": "11", "rojo": "11",
}


def _color_id(texto: str) -> str | None:
    return COLORES_ES.get(texto.strip())


async def cambiar_color(actividad: str, color_id: str) -> dict:
    """«Pon el trabajo en color azul»: cambia el color de esa actividad y repinta lo que ya está en el calendario."""
    from . import gcal
    t = norm(actividad)
    clave = ed.clave_de(actividad) or ("reunion" if "reunion" in t else None)
    if not clave:
        acts = pl.plantilla()["actividades"]
        a = next((a for a in acts if t in norm(a["titulo"]) or norm(a["titulo"]) in t), None)
        clave = a["clave"] if a else None
    if not clave:
        return {"respuesta": f"No encontré «{actividad}» en su horario, señor.", "accion": None}
    gcal.guardar_color_actividad(clave, color_id)
    ids = [f["id"] for f in pdb.filas("SELECT id FROM bloques_dia WHERE fecha >= ? AND clave = ? AND "
                                      "COALESCE(evento_id, '') != ''", (pdb.hoy().isoformat(), clave))]
    if ids:
        await pl.sincronizar_eventos(ids)
    return {"respuesta": f"🎨 Listo, señor: «{actividad.strip()}» queda en {gcal.NOMBRES_COLOR[color_id]} en Google "
                         f"Calendar ({len(ids)} eventos repintados).", "accion": None}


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

    # «Estudiaré ajedrez» · «voy a estudiar ajedrez 40 minutos» · «modo ajedrez»
    m = re.fullmatch(r"(?:jarvis )?(?:estudiare|voy a estudiar|voy a practicar|practicare|vamos con|modo|empiezo|"
                     r"comenzare con|comienzo con|inicio|iniciare)(?: con)? (?:el )?ajedrez"
                     r"(?: (?:por |durante )?(?P<n>\d+|una|media) (?P<u>hora|horas|minutos|min))?", t)
    if m:
        return simulado("Activaría el modo ajedrez") if prueba else await ajedrez(m.group("n"), m.group("u"))
    m = re.fullmatch(r"(?:permite|agrega|habilita) (?:la palabra |el canal )?(?P<p>[a-z0-9 ]{3,30}) (?:para|en) (?:el )?ajedrez", t)
    if m:
        lista = pdb.ajuste("ajedrez_palabras") or []
        if m.group("p") not in lista:
            lista.append(m.group("p"))
            pdb.guardar_ajuste("ajedrez_palabras", lista)
        return {"respuesta": f"♟️ Listo: los videos con «{m.group('p')}» en el título cuentan como ajedrez.",
                "accion": None}

    # «Tengo un evento de 5 a 7» · «tengo una cita de 3:30 a 4:30 pm» → fijo, despeja ese rato
    m = re.fullmatch(r"(?:jarvis )?(?:hoy )?(?:tengo|voy a ir a|voy a) (?:un |una )?(?P<que>evento|compromiso|cita|"
                     r"reunion|misa|actividad|celebracion|cumpleanos|grupo|retiro)(?P<de> [a-z ]{2,40}?)? "
                     r"(?:de|desde) (?:las |la )?(?P<h1>\d{1,2})(?::(?P<m1>\d{2}))? ?(?P<p1>am|pm|a m|p m)? "
                     r"(?:a|hasta) (?:las |la )?(?P<h2>\d{1,2})(?::(?P<m2>\d{2}))? ?(?P<p2>am|pm|a m|p m)?"
                     r"(?: (?:hoy|de hoy|esta tarde|esta noche))?", t)
    if m:
        a_, z_ = _hora_evento(m.group("h1"), m.group("m1"), m.group("p1") or m.group("p2")), \
            _hora_evento(m.group("h2"), m.group("m2"), m.group("p2") or m.group("p1"))
        if a_ is not None and z_ is not None and z_ <= a_ and z_ + 720 > a_:
            z_ += 720                                    # «de 11 a 1» → 11 a. m. a 1 p. m.
        if a_ is not None and z_ is not None and z_ > a_:
            if prueba:
                return simulado(f"Agendaría el evento de {pl.h12(a_)} a {pl.h12(z_)}")
            from . import horario_reglas as rg
            titulo = (m.group("que") + (m.group("de") or "")).strip().capitalize()
            return {"respuesta": rg.insertar_evento(pdb.hoy(), a_, z_, titulo)["texto"], "accion": None}

    # Respuesta a «¿Reprogramo el día desde ahora?» (hasta 60 min después de preguntarla)
    pregunta = pdb.ajuste("pregunta_reprogramar")
    if pregunta and not prueba:
        try:
            vigente = (pdb.ahora() - datetime.fromisoformat(pregunta)).total_seconds() < 3600
        except Exception:
            vigente = False
        if not vigente:
            pdb.guardar_ajuste("pregunta_reprogramar", None)
        elif re.match(r"^(?:si|dale|ok|okey|listo|claro|de una|hagale|hagamosle|bueno|perfecto|por favor|"
                      r"reprograma\w*|hazlo)\b", t):
            r = await reprogramar_desde_ahora()
            m = re.search(r"(?:voy a|vamos a|empiezo (?:con|a)|arranco (?:con|a)|ya estoy) (?:el |la |a )?"
                          r"(?P<q>desayun\w*|duch\w*|banar\w*|biblia|orar|trot\w*|cicla\w*)", t)
            if m:
                c = await comenzar(m.group("q"), None, crear=False)
                r["respuesta"] += "\n\n" + c["respuesta"]
            return r
        elif re.match(r"^(?:no|dejalo|deja asi|asi esta bien)\b", t):
            pdb.guardar_ajuste("pregunta_reprogramar", None)
            return {"respuesta": "Entendido, señor. El horario queda como está.", "accion": None}

    # Solo la primera frase: «Terminé Biblia, ¿sigo con inglés o con trabajo?» → «termine biblia»
    primera = norm(re.split(r"[,.;:?¿!¡]| y (?:ahora|luego|sigo)\b", original)[0])
    m = re.match(r"^(?:ya )?(?:termine|acabe|finalice|listo con|ya hice|complete)(?: con| de)? (?:el |la |los |las |mi )?"
                 r"(?P<q>.{3,60})$", primera)
    if m and not re.search(r"\bgrabacion\b", t):
        return await terminar(m.group("q"))

    m = re.fullmatch(r"(?:pon|ponle|cambia|cambiale)(?: el color de| el color a| color a)? (?:el |la |los |las |mis )?"
                     r"(?P<act>.+?) (?:en|a|de) (?:color )?(?P<col>" + "|".join(sorted(COLORES_ES, key=len, reverse=True)) +
                     r")(?: en el calendario)?", t)
    if m and (cid := _color_id(m.group("col"))):
        return simulado("Cambiaría el color") if prueba else await cambiar_color(m.group("act"), cid)
    if re.fullmatch(r"(?:que|cuales) colores (?:hay|tiene|puedo usar)(?: en el calendario)?", t):
        from . import gcal
        return {"respuesta": "🎨 Colores de Google Calendar: " + ", ".join(gcal.NOMBRES_COLOR.values()) +
                ".\nDígame, por ejemplo, «pon el trabajo en color azul».", "accion": None}

    if re.fullmatch(r"(?:(?:como )?(?:esta|va) (?:el )?(?:google )?calendar(?:io)?|estado del (?:google )?calendar(?:io)?|"
                    r"revisa (?:el )?(?:google )?calendar(?:io)?)", t):
        return {"respuesta": await asyncio.to_thread(pl.estado_calendario), "accion": None}
    if re.fullmatch(r"(?:sincroniza|actualiza|guarda|pasa|escribe) (?:el horario (?:de hoy )?(?:en|a|al) )?(?:el |mi )?"
                    r"(?:google )?calendar(?:io)?(?: de hoy)?|(?:guarda|pasa) el horario (?:de hoy )?(?:en|a|al) (?:el )?calendario", t):
        return simulado("Escribiría el horario de hoy en Google Calendar") if prueba else \
            {"respuesta": await pl.sincronizar_hoy(), "accion": None}

    if re.match(r"^(?:estoy|ya estoy|entre|ya entre|me meti|estoy entrando)(?: en| a)? (?:la |una |mi )?reunion\b", t):
        return simulado("Pausaría los avisos durante la reunión") if prueba else en_reunion(t)

    if re.match(r"^(?:ya )?(?:me )?(?:acabo de (?:despertar|levantar)(?:me)?|me acabo de (?:despertar|levantar)|"
                r"ya me (?:desperte|levante)|me desperte|desperte|me levante|ya estoy despierto)\b", t):
        return simulado("Anotaría la hora de despertar") if prueba else despertar()

    if re.fullmatch(r"reprograma(?:r)? (?:mi |el )?dia(?: desde ahora)?|reorganiza (?:mi |el )?dia", t):
        return simulado("Reprogramaría el día desde ahora") if prueba else await reprogramar_desde_ahora()

    if re.fullmatch(r"deja(?:r)? el horario como esta|dejalo asi", t):
        return {"respuesta": "Entendido, señor. El horario queda como está.", "accion": None}

    m = re.match(r"^(?:comenzare|voy a comenzar|voy a empezar|empezare|empiezo|arranco|inicio|voy a iniciar|"
                 r"iniciare|comienzo|ya empece|empece|ya inicie|inicie|sigo|seguire|voy con|voy a seguir)"
                 r"(?: con| a| el| la)? (?P<q>.+)$", t)
    if m and ("?" in original or re.search(r"\bo (?:con |el |la )?", m.group("q"))):
        m = None                                  # es una pregunta («¿sigo con inglés o con trabajo?»): la IA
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
                    r"que (?:actividades |tareas |cosas )?(?:tengo|hay|me toca) (?:para |programad[oa]s? (?:para )?)?"
                    r"(?:hoy|manana)|que me toca (?:hacer )?(?:hoy|manana)|(?:dime |muestrame )?(?:mi )?agenda (?:de|para) "
                    r"(?:hoy|manana)|que tengo (?:para )?manana", t):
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
