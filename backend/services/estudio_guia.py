"""Fase ESTUDIO · Etapa 4: modos guiados (microbloques) dentro de cada franja.

Tres protocolos (pensados para una franja de 75 min; si la franja es más corta se escalan):
  · CONCEPTOS (Servidores, cursos teóricos): K1 exploración · K2 mapa · K3 resumen · K4 recall.
  · CÓDIGO (Backend en Java/Python, DataCamp con código): C0 recall en código · C1 ver con pausa activa ·
    C2 reescribir sin copiar · C3 variar · C4 commit + resumen.
  · TRABAJO CON IA (franjas de trabajo), según el nivel de la tarea:
      A aprender · B entender · C trámite → T1 plan · T2 primero usted · T3 con la IA · T4 revisar · T5 cerrar.

Cuando una franja arranca (estado «iniciado») Jarvis manda la guía; cada vez que cambia el microbloque avisa
(si el señor no está en silencio y los avisos de pasos están activos). «siguiente paso» adelanta al siguiente.
La tarjeta «Ahora» del frontend (etapa 7) usa `ahora()`.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from . import productividad_db as pdb
from . import estudio_service as es

BASE_MIN = 75

PROTOCOLOS = {
    "conceptos": {
        "nombre": "Conceptos",
        "emoji": "🗺️",
        "pasos": [
            ("K1", "Exploración", 10, "Hojee el material (títulos, diagramas, preguntas) y anote qué cree que va a "
                                      "aprender. Todavía no profundice."),
            ("K2", "Mapa", 30, "Vea o lea el contenido con pausas y arme a mano un mapa de conceptos con flechas "
                               "(qué es, de qué depende, qué produce)."),
            ("K3", "Resumen", 20, "Cierre el material. Escriba un resumen con sus palabras: qué es, cómo funciona "
                                  "paso a paso y para qué sirve."),
            ("K4", "Recall", 15, "Sin mirar, responda las preguntas. Luego compare con el material y anote lo que "
                                 "falló («refuerzo: …»)."),
        ],
    },
    "codigo": {
        "nombre": "Código",
        "emoji": "💻",
        "pasos": [
            ("C0", "Recall en código", 10, "Sin mirar nada, escriba en código lo de la sesión anterior (lo que "
                                           "recuerde, aunque quede incompleto)."),
            ("C1", "Ver con pausa activa", 25, "Vea la lección o haga el ejercicio; pause cada 3–5 min y escriba "
                                               "el código usted mismo antes de seguir."),
            ("C2", "Reescribir sin copiar", 20, "Cierre el video o la lección y reescriba el ejercicio desde cero. "
                                                "Si se traba, mire solo la línea que falta."),
            ("C3", "Variar", 15, "Cambie el ejercicio: otra entrada, otro caso límite o un error a propósito, y "
                                 "explique qué pasa."),
            ("C4", "Commit + resumen", 5, "Haga commit con un mensaje claro y escriba 3 líneas de lo que aprendió."),
        ],
    },
}

PROTOCOLOS["cierre"] = {
    "nombre": "Cierre semanal",
    "emoji": "📝",
    "pasos": [
        ("W1", "Conceptos pendientes", 25, "Aclare los conceptos pendientes (busque, pregunte a la IA en nivel A) y "
                                           "dígame «ya entendí …» por cada uno."),
        ("W2", "Refuerzos", 20, "Repase lo que falló en los recall de la semana; vuelva a responder sin mirar."),
        ("W3", "Mapa de la semana", 20, "Sin mirar, haga un mapa de todo lo que vio esta semana y cómo se conecta."),
        ("W4", "Plan de la próxima", 15, "Revise lo que sigue en cada ruta y las fechas estimadas; ajuste la "
                                         "intensidad o las franjas si hace falta."),
        ("W5", "Bitácora", 10, "Tres líneas en la bitácora: qué funcionó, qué no y qué cambia («bitácora: …»)."),
    ],
}

NIVELES = {"A": "aprender", "B": "entender", "C": "trámite"}
# minutos por paso según el nivel (T1…T5), sobre 75 min
TRABAJO_IA = {
    "A": [5, 20, 20, 20, 10],
    "B": [5, 10, 30, 20, 10],
    "C": [5, 0, 55, 10, 5],
}
PASOS_IA = [
    ("T1", "Plan", "Defina la tarea en una frase y su nivel: A aprender · B entender · C trámite."),
    ("T2", "Primero usted", "Sin IA: esboce la solución, el pseudocódigo o el borrador."),
    ("T3", "Con la IA", {"A": "Pida pistas y explicaciones, no la solución completa.",
                         "B": "Pida la solución y que le explique cada parte.",
                         "C": "Delegue: pida la solución directa."}),
    ("T4", "Revisar", {"A": "Explique cada línea y reescriba la parte clave sin mirar.",
                       "B": "Lea y entienda qué hace cada parte; pruébelo.",
                       "C": "Verifique que funcione (pruebas o una revisión rápida)."}),
    ("T5", "Cerrar", "Commit y una nota: qué aprendió o qué quedó pendiente."),
]

_TEORICOS = re.compile(r"concepts|understanding|getting started|preparing|journey|governance|introduction to data "
                       r"security|data warehousing|streaming concepts|modern data architecture|cloud computing", re.I)


def init():
    try:
        pdb.ejecutar("ALTER TABLE bloques_dia ADD COLUMN nivel_ia TEXT DEFAULT ''")
    except Exception:
        pass


# ── Qué protocolo usa una franja ──────────────────────────

def _bloque_id(bid) -> dict | None:
    return pdb.fila("SELECT * FROM estudio_bloques WHERE id = ?", (bid,)) if bid else None


def _bloque(f: dict) -> dict | None:
    bid = f.get("estudio_bloque_id")
    return pdb.fila("SELECT * FROM estudio_bloques WHERE id = ?", (bid,)) if bid else None


def tipo_protocolo(f: dict) -> str:
    """conceptos | codigo | trabajo_ia | cierre"""
    if f.get("clave") == "cierre_estudio":
        return "cierre"
    if f.get("franja_tipo") != "estudio":
        return "trabajo_ia"
    b = _bloque(f) or {}
    ruta = es._norm((pdb.fila("SELECT nombre FROM estudio_rutas WHERE id = ?", (f.get("ruta_id"),)) or {})
                    .get("nombre", ""))
    if ruta.startswith("servidores"):
        return "conceptos"
    if b.get("tipo") == "proyecto" or (b.get("lenguaje") or "").lower() in ("java", "python", "sql"):
        return "codigo"
    if (b.get("lenguaje") or "").lower() == "general":
        return "conceptos"
    if ruta.startswith("datacamp") and _TEORICOS.search(b.get("modulo") or ""):
        return "conceptos"
    return "codigo"


def _escalar(minutos: list[int], dur: int) -> list[int]:
    """Ajusta los minutos a la duración real de la franja (el último paso absorbe la diferencia)."""
    total = sum(minutos)
    if not total:
        return minutos
    out = [max(3, round(m * dur / total)) if m else 0 for m in minutos]
    ult = max(i for i, m in enumerate(out) if m)
    out[ult] = max(2, out[ult] + dur - sum(out))
    return out


def pasos(f: dict) -> dict:
    """{"tipo", "nombre", "emoji", "nivel", "pasos": [{codigo, nombre, min, instruccion}]}"""
    if f.get("franja_tipo") == "descanso":
        return {"tipo": "descanso", "nombre": "Descanso antes del almuerzo", "emoji": "☕", "nivel": "", "pasos": []}
    dur = int(f.get("duracion") or BASE_MIN)
    if f.get("inicio_real") and f.get("hora") and f["inicio_real"][:5] > f["hora"]:   # arrancó tarde: la franja
        h, m = map(int, f["hora"].split(":"))                                        # termina a su hora
        hr, mr = map(int, f["inicio_real"][:5].split(":"))
        dur = max(15, dur - ((hr * 60 + mr) - (h * 60 + m)))
    tipo = tipo_protocolo(f)
    if tipo == "trabajo_ia":
        nivel = (f.get("nivel_ia") or "").upper()
        n = nivel if nivel in NIVELES else "B"
        mins = _escalar(TRABAJO_IA[n], dur)
        lista = []
        for (cod, nom, ins), m in zip(PASOS_IA, mins):
            if m:
                lista.append({"codigo": cod, "nombre": nom, "min": m,
                              "instruccion": ins[n] if isinstance(ins, dict) else ins})
        return {"tipo": tipo, "nombre": f"Con IA · nivel {n} ({NIVELES[n]})", "emoji": "🤖",
                "nivel": nivel, "pasos": lista}
    p = PROTOCOLOS[tipo]
    mins = _escalar([x[2] for x in p["pasos"]], dur)
    lista = [{"codigo": c, "nombre": n, "min": m, "instruccion": i} for (c, n, _, i), m in zip(p["pasos"], mins)]
    if tipo == "conceptos":                           # el recall usa las preguntas del CSV
        from .estudio_franjas import preguntas
        qs = preguntas([b for b in [_bloque(f)] if b])
        if qs:
            lista[-1]["instruccion"] += "\n" + "\n".join(f"{i}. {q}" for i, q in enumerate(qs, 1))
    return {"tipo": tipo, "nombre": f"Protocolo {p['nombre']}", "emoji": p["emoji"], "nivel": "", "pasos": lista}


# ── Estado de la guía de una franja ───────────────────────

def _clave(bd_id: int) -> str:
    return f"guia:{bd_id}"


def _base(f: dict) -> datetime:
    g = pdb.ajuste(_clave(f["id"])) or {}
    if g.get("base"):
        return datetime.fromisoformat(g["base"])
    hhmm = f.get("inicio_real") or f["hora"]
    return datetime.combine(datetime.fromisoformat(f["fecha"]).date(),
                            datetime.strptime(hhmm[:5], "%H:%M").time(), tzinfo=pdb.TZ)


def estado(f: dict, ahora: datetime | None = None) -> dict:
    """Paso actual, segundos que le quedan y lo que sigue."""
    ahora = ahora or pdb.ahora()
    p = pasos(f)
    t = _base(f)
    actual, lista, fin_actual = None, [], None
    for i, x in enumerate(p["pasos"]):
        ini, fin = t, t + timedelta(minutes=x["min"])
        st = "hecho" if ahora >= fin else ("actual" if ahora >= ini else "pendiente")
        if st == "actual":
            actual, fin_actual = i, fin
        lista.append({**x, "inicio": ini.strftime("%H:%M"), "fin": fin.strftime("%H:%M"), "estado": st})
        t = fin
    restante = int((fin_actual - ahora).total_seconds()) if fin_actual else 0
    return {**p, "pasos": lista, "actual": actual, "segundos_restantes": max(0, restante),
            "terminado": all(x["estado"] == "hecho" for x in lista)}


def siguiente_paso(f: dict) -> str:
    """Salta al siguiente microbloque desde ya."""
    ahora = pdb.ahora()
    e = estado(f, ahora)
    if e["actual"] is None:
        return ("La franja aún no empieza, señor." if not e["terminado"] else "Los pasos de esa franja ya terminaron.")
    if e["actual"] >= len(e["pasos"]) - 1:
        return "Ya está en el último paso de la franja, señor."
    antes = sum(x["min"] for x in e["pasos"][:e["actual"] + 1])
    g = pdb.ajuste(_clave(f["id"])) or {}
    g["base"] = (ahora - timedelta(minutes=antes)).isoformat(timespec="seconds")
    g["paso"] = e["actual"] + 1
    pdb.guardar_ajuste(_clave(f["id"]), g)
    x = e["pasos"][e["actual"] + 1]
    return f"⏭️ {x['codigo']} · {x['nombre']} ({x['min']} min): {x['instruccion']}"


def poner_nivel(f: dict, nivel: str) -> str:
    nivel = nivel.upper()
    if nivel not in NIVELES:
        return "Los niveles son A (aprender), B (entender) o C (trámite)."
    if f.get("franja_tipo") == "estudio" or f.get("clave") != "trabajo":
        return "El nivel A/B/C es para las franjas de trabajo con IA; esta franja es de estudio."
    pdb.ejecutar("UPDATE bloques_dia SET nivel_ia = ? WHERE id = ?", (nivel, f["id"]))
    f = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (f["id"],))
    e = estado(f)
    cuerpo = "\n".join(f"{x['codigo']} {x['nombre']} · {x['min']} min" for x in e["pasos"])
    return f"🤖 Nivel {nivel} ({NIVELES[nivel]}). Así queda la franja:\n{cuerpo}"


# ── Mensajes ──────────────────────────────────────────────

def linea_aviso(b: dict) -> str:
    """Una línea para el aviso de inicio de la franja."""
    if b.get("clave") not in ("trabajo", "cierre_estudio") or b.get("franja_tipo") == "descanso":
        return ""
    if b.get("franja_tipo") == "estudio" or b.get("clave") == "cierre_estudio":
        p = pasos(b)
        return f"\n{p['emoji']} {p['nombre']}: " + " → ".join(f"{x['codigo']} {x['min']}′" for x in p["pasos"])
    return "\n🤖 Si va a usar IA: ¿la tarea es nivel A (aprender), B (entender) o C (trámite)?"


def botones(f: dict) -> list:
    out = [[{"texto": "⏭️ Siguiente paso", "data": f"guia:sig:{f['id']}"}]]
    if f.get("clave") == "cierre_estudio":
        return out
    if f.get("franja_tipo") != "estudio":
        out.insert(0, [{"texto": f"{n} · {NIVELES[n]}", "data": f"guia:niv:{f['id']}:{n}"} for n in NIVELES])
        out.append([{"texto": "✅ Terminé", "data": f"guia:fin:{f['id']}"}])
    else:                                              # etapa 5: el avance solo con confirmación
        out.append([{"texto": "✅ Terminé el capítulo", "data": f"guia:term:{f['id']}"},
                    {"texto": "📍 Avancé hasta…", "data": f"guia:av:{f['id']}"}])
    return out


def mensaje_inicio(f: dict) -> str:
    e = estado(f)
    emo = f.get("emoji") or ""
    cab = f"{e['emoji']} {'' if emo == e['emoji'] else emo} {f['titulo']} · {e['nombre']} ({f['duracion']} min)"
    cab = re.sub(r"\s{2,}", " ", cab)
    if e["tipo"] == "trabajo_ia" and not e["nivel"]:
        cab += "\nRecuerde: A aprender · B entender · C trámite. Le dejo el B mientras me dice."
    lineas = [f"{x['codigo']} {x['nombre']} · {x['min']} min (hasta {_h12(x['fin'])})" for x in e["pasos"]]
    ahora_txt = ""
    if e["actual"] is not None:
        x = e["pasos"][e["actual"]]
        ahora_txt = f"\n\n▶️ Ahora {x['codigo']}: {x['instruccion']}"
    return cab + "\n" + "\n".join(lineas) + ahora_txt


def _h12(hhmm: str) -> str:
    from .planificador import h12
    return h12(hhmm)


def avisos_activos() -> bool:
    return pdb.ajuste("guia_avisos") is not False


async def tic(ahora: datetime | None = None):
    """Cada minuto (desde horario_service.revisar): guía al arrancar la franja y aviso al cambiar de paso."""
    from . import horario_service as hs
    ahora = ahora or pdb.ahora()
    for f in pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND clave IN ('trabajo', 'cierre_estudio') AND "
                       "estado = 'iniciado'",
                       (ahora.date().isoformat(),)):
        g = pdb.ajuste(_clave(f["id"])) or {}
        e = estado(f, ahora)
        if e["terminado"]:
            continue
        if not g.get("enviada"):
            if hs.en_silencio(ahora):
                continue                              # se la mando cuando vuelva a escribir
            g.update({"enviada": True, "paso": e["actual"]})
            pdb.guardar_ajuste(_clave(f["id"]), g)
            await hs._avisar(mensaje_inicio(f), botones(f), tipo="notificacion")
            continue
        if e["actual"] is not None and e["actual"] != g.get("paso"):
            g["paso"] = e["actual"]
            pdb.guardar_ajuste(_clave(f["id"]), g)
            trabajo = e["tipo"] == "trabajo_ia"           # en el trabajo solo la guía inicial (salvo que la pida)
            if avisos_activos() and not hs.en_silencio(ahora) and (not trabajo or pdb.ajuste("guia_avisos_trabajo")):
                x = e["pasos"][e["actual"]]
                sig = e["pasos"][e["actual"] + 1] if e["actual"] + 1 < len(e["pasos"]) else None
                cola = f"\nDespués: {sig['codigo']} {sig['nombre']}." if sig else "\nEs el último paso de la franja."
                await hs._avisar(f"⏭️ {x['codigo']} · {x['nombre']} ({x['min']} min, hasta {_h12(x['fin'])}): "
                                 f"{x['instruccion']}{cola}", [[{"texto": "⏭️ Siguiente paso",
                                                                 "data": f"guia:sig:{f['id']}"}]],
                                 tipo="notificacion")


# ── «Ahora» (para la tarjeta del frontend y «en qué paso voy») ─────

def franja_ahora(ahora: datetime | None = None) -> dict | None:
    """La franja en curso (o la próxima de hoy)."""
    ahora = ahora or pdb.ahora()
    hhmm = ahora.strftime("%H:%M")
    filas = pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND clave IN ('trabajo', 'cierre_estudio') AND "
                      "estado NOT IN ('omitido', 'reemplazado') ORDER BY hora", (ahora.date().isoformat(),))
    from .estudio_franjas import _fin
    dentro = [f for f in filas if f["hora"] <= hhmm < _fin(f["hora"], f["duracion"])]
    if dentro:                                        # la que va por la hora (aunque otra siga «iniciada»)
        return dentro[0]
    seguidas = [f for f in filas if f["estado"] == "iniciado" and estado(f, ahora)["actual"] is not None]
    if seguidas:                                      # empezó tarde y su guía aún corre
        return seguidas[-1]
    return next((f for f in filas if f["hora"] > hhmm and f["estado"] in ("pendiente", "pospuesto", "reprogramado")),
                None)


def ahora(momento: datetime | None = None) -> dict:
    momento = momento or pdb.ahora()
    f = franja_ahora(momento)
    if not f:
        return {"franja": None, "texto": "No hay franjas de trabajo o estudio por ahora."}
    from .estudio_franjas import _fin
    en_curso = f["estado"] == "iniciado" or f["hora"] <= momento.strftime("%H:%M") < _fin(f["hora"], f["duracion"])
    e = estado(f, momento) if en_curso else {**pasos(f), "actual": None, "segundos_restantes": 0, "terminado": False}
    if f.get("franja_tipo") == "descanso":
        texto = (f"☕ Descanso antes del almuerzo hasta las {_h12(_fin(f['hora'], f['duracion']))}." if en_curso
                 else f"Próxima: {_h12(f['hora'])} ☕ Descanso antes del almuerzo.")
        return {"franja": f, "en_curso": en_curso, "guia": e, "capitulo": None, "items": [], "texto": texto,
                "botones": []}
    if not en_curso:
        texto = f"Próxima franja: {_h12(f['hora'])} {f.get('emoji') or ''} {f['titulo']}."
    elif e["actual"] is not None:
        x = e["pasos"][e["actual"]]
        m, s = divmod(e["segundos_restantes"], 60)
        texto = (f"{f.get('emoji') or ''} {f['titulo']} · {x['codigo']} {x['nombre']} — le quedan {m} min {s:02d} s.\n"
                 f"{x['instruccion']}")
        sig = e["pasos"][e["actual"] + 1:]
        if sig:
            texto += "\nDespués: " + " → ".join(f"{y['codigo']} {y['nombre']}" for y in sig)
    else:
        texto = f"{f.get('emoji') or ''} {f['titulo']}: los pasos de la guía ya terminaron."
    capitulo, items = None, []
    if f.get("franja_tipo") == "estudio":
        import json
        for it in json.loads(f.get("estudio_items") or "[]"):
            b = _bloque_id(it.get("id"))
            if b:
                items.append({"id": b["id"], "modulo": b["modulo"], "bloque": b["bloque"], "min": it.get("min"),
                              "sesion": it.get("sesion"), "de": it.get("de"), "hecho": b["estado"] == "hecho",
                              "avance": b.get("avance") or ""})
        from .estudio_avance import contexto
        _, _, capitulo = contexto(franja_id=f["id"])
        if capitulo and en_curso:
            texto += f"\n📘 Capítulo: {capitulo['modulo']} → {capitulo['bloque']}" + \
                (f" ({capitulo['avance']})" if capitulo.get("avance") else "")
    return {"franja": f, "en_curso": en_curso, "guia": e, "capitulo": capitulo, "items": items, "texto": texto,
            "botones": botones(f) if en_curso else []}


# ── Frases ────────────────────────────────────────────────

def manejar(texto: str) -> str | None:
    init()
    t = es._norm(texto)
    t = re.sub(r"^(?:jarvis )+", "", t)
    from . import estudio_avance                      # etapa 5: «terminé el capítulo», «avancé hasta…», conceptos
    r = estudio_avance.manejar(texto)
    if r:
        return r
    from . import estudio_cierre, notas_voz            # etapa 6: fechas estimadas, cierre semanal y notas de voz
    r = estudio_cierre.manejar(texto) or notas_voz.manejar(texto)
    if r:
        return r
    if re.fullmatch(r"(?:siguiente paso|paso siguiente|pasa al siguiente paso|termine (?:este|el) paso|"
                    r"siguiente microbloque|ya termine el paso)", t):
        f = franja_ahora()
        return siguiente_paso(f) if f else "No hay una franja en curso, señor."
    if re.fullmatch(r"(?:en )?(?:que|cual) (?:paso|microbloque) (?:voy|estoy|sigue|toca)(?: ahora)?|"
                    r"como voy en (?:la|esta) franja|que hago ahora(?: en la franja)?", t):
        return ahora()["texto"]
    m = re.fullmatch(r"(?:esta tarea |la tarea |esto )?(?:es )?(?:de )?nivel ([abc])|(?:es|esta tarea es) (?:de )?"
                     r"(aprender|entender|tramite)", t)
    if m:
        nivel = (m.group(1) or {"aprender": "a", "entender": "b", "tramite": "c"}[m.group(2)]).upper()
        f = franja_ahora()
        if not f or f.get("franja_tipo") == "estudio":
            return f"Anotado, nivel {nivel} ({NIVELES[nivel]}). Lo uso en su próxima franja de trabajo." \
                if _nivel_proxima(nivel) else "No hay una franja de trabajo en curso, señor."
        return poner_nivel(f, nivel)
    m = re.fullmatch(r"(con|sin) avisos de (?:pasos|microbloques) (?:tambien )?en (?:el|las franjas de) trabajo", t)
    if m:
        pdb.guardar_ajuste("guia_avisos_trabajo", m.group(1) == "con")
        return ("Listo: en las franjas de trabajo también le aviso cada paso (T1–T5)." if m.group(1) == "con" else
                "Listo: en las franjas de trabajo solo le mando la guía al empezar.")
    if re.fullmatch(r"(?:sin|quita(?:r)?(?: los)?|desactiva(?:r)?(?: los)?) avisos de (?:pasos|microbloques)", t):
        pdb.guardar_ajuste("guia_avisos", False)
        return "Listo: no le aviso cada cambio de paso. La guía sigue en la tarjeta «Ahora» y con «¿en qué paso voy?»."
    if re.fullmatch(r"(?:con|activa(?:r)?(?: los)?|pon(?: los)?) avisos de (?:pasos|microbloques)", t):
        pdb.guardar_ajuste("guia_avisos", True)
        return "Listo: le aviso cada vez que cambie el paso de la franja."
    return None


def _nivel_proxima(nivel: str) -> bool:
    ahora_ = pdb.ahora()
    f = pdb.fila("SELECT * FROM bloques_dia WHERE fecha = ? AND clave = 'trabajo' AND COALESCE(franja_tipo, "
                 "'trabajo') = 'trabajo' AND hora > ? AND estado IN ('pendiente', 'pospuesto', 'reprogramado') "
                 "ORDER BY hora LIMIT 1", (ahora_.date().isoformat(), ahora_.strftime("%H:%M")))
    if not f:
        return False
    pdb.ejecutar("UPDATE bloques_dia SET nivel_ia = ? WHERE id = ?", (nivel, f["id"]))
    return True
