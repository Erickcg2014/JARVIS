"""Tarde para compartir con la familia (mamá, papá, hermano…), solo cuando el señor la pide.

«Jarvis, mañana en la tarde comparto con mi mamá» · «hoy en la tarde con mi hermano» · «el sábado tarde en familia»
(«de 3 a 7» opcional). También el botón «🏡 Mañana: tarde en familia» de la revisión de las 8 p. m.

· Entre semana: va desde que termina la jornada (trabajo / cierre de estudio) hasta las 7:30 p. m. Lo que estaba
  en ese rato pasa a la tarde del día siguiente si cabe en su ventana; si no, se cancela (justificado). Le aviso
  todo en un solo mensaje.
· Si el día siguiente es fin de semana o festivo (p. ej. la tarde en familia es un viernes), no muevo nada solo:
  le OFREZCO pasar esas actividades a la tarde de ese día, con un botón por actividad. Solo en ese caso se
  ofrece DataCamp un fin de semana. Lo repuesto dice de dónde viene y es tranquilo (sin avisos).
· Sábado, domingo o festivo: lo de esa tarde se cancela, sin pasar nada.
· La misa y las anclas del sistema no se tocan (la tarde termina cuando empieza la misa).
· Cuenta para el objetivo «Familia y amigos».
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from . import productividad_db as pdb

HASTA = "19:30"
NO_SE_TOCAN = {"despertar", "revision", "verificacion", "plan_semanal", "cama", "misa_jueves", "misa_domingo",
               "trabajo", "cierre_estudio", "recall", "almuerzo_comer", "loza", "tarde_familia"}
DIAS = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
DIAS_TXT = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _m(h: str) -> int:
    return int(h[:2]) * 60 + int(h[3:5])


def _h(t: int) -> str:
    return f"{t // 60:02d}:{t % 60:02d}"


def _inicio_por_defecto(d: date) -> int:
    from . import planificador as pl
    if pl.tipo_dia(d) == "laboral":
        fin = pdb.fila("SELECT MAX(CAST(substr(hora, 1, 2) AS INTEGER) * 60 + CAST(substr(hora, 4, 2) AS INTEGER) "
                       "+ duracion) AS f FROM bloques_dia WHERE fecha = ? AND clave IN ('trabajo', 'cierre_estudio') "
                       "AND estado NOT IN ('omitido', 'reemplazado')", (d.isoformat(),))
        return int(fin["f"]) if fin and fin["f"] else _m(pl.plantilla()["trabajo"]["fin"].get(str(d.weekday()), "16:00"))
    return _m("14:00")


def _fin_con_misa(d: date, a: int, z: int) -> int:
    misa = pdb.fila("SELECT hora FROM bloques_dia WHERE fecha = ? AND clave IN ('misa_jueves', 'misa_domingo') AND "
                    "estado NOT IN ('omitido', 'reemplazado') ORDER BY hora LIMIT 1", (d.isoformat(),))
    if misa and a < _m(misa["hora"]) < z:
        return _m(misa["hora"])
    return z


def _ventana_siguiente(b: dict, dia: date) -> list[list[str]]:
    from . import planificador as pl
    v = pl.ventanas_para(b["clave"], dia) if b.get("clave") else []
    return v or []


def _hueco_en(dia: date, dur: int, ventanas: list[list[str]]) -> int | None:
    from . import horario_reglas as rg
    ocupado = [rg.intervalo(x) for x in rg.activos(dia) if x.get("tipo") != "hueco"]
    for a, z in ventanas:
        t, fin = _m(a), _m(z)
        t = (t + 4) // 5 * 5
        while t + dur <= fin:
            choque = next((f for i, f in ocupado if i < t + dur and t < f), None)
            if choque is None:
                return t
            t = (choque + 4) // 5 * 5
    return None


def programar(d: date, con: str = "familia", a: int | None = None, z: int | None = None) -> dict:
    """Crea la tarde en familia y reacomoda lo que estaba. Devuelve {"texto", "botones"}."""
    from . import horario_reglas as rg
    from . import planificador as pl
    a = a if a is not None else _inicio_por_defecto(d)
    z = _fin_con_misa(d, a, z if z is not None else _m(HASTA))
    if z - a < 30:
        return {"texto": "Ese día ya no queda tarde libre para compartir, señor.", "botones": []}
    previo = pdb.fila("SELECT id FROM bloques_dia WHERE fecha = ? AND clave = 'tarde_familia' AND estado NOT IN "
                      "('omitido', 'reemplazado')", (d.isoformat(),))
    if previo:
        pdb.ejecutar("UPDATE bloques_dia SET estado = 'reemplazado' WHERE id = ?", (previo["id"],))
    quien = con.strip() or "familia"
    titulo = "Tarde en familia" if quien in ("familia", "la familia") else f"Tarde con {quien}"
    obj = pdb.fila("SELECT id FROM objetivos WHERE nombre = 'Familia y amigos' AND activo = 1")
    nid = pdb.ejecutar(
        "INSERT INTO bloques_dia (bloque_id, fecha, titulo, objetivo_id, hora, hora_plan, duracion, clave, tipo, emoji, "
        "color, origen, verificado, verificar, fijo, estado) VALUES (NULL,?,?,?,?,?,?, 'tarde_familia', 'evento', "
        "'👨‍👩‍👦', 'familia', 'extra', '', 'noche', 1, 'pendiente')",
        (d.isoformat(), titulo[:80], obj["id"] if obj else None, _h(a), _h(a), z - a))

    # Lo que estaba en ese rato
    afectados = []
    for b in rg.activos(d):
        if b["id"] == nid or b["estado"] == "iniciado" or b.get("clave") in NO_SE_TOCAN:
            continue
        i, f = rg.intervalo(b)
        if i < z and a < f:
            afectados.append(b)
    c = rg.Cambios()
    c.ids.append(nid)
    huecos = [b for b in afectados if b.get("tipo") == "hueco"]
    reales = [b for b in afectados if b.get("tipo") != "hueco"]
    for b in huecos:
        rg.cancelar(b, "tarde en familia", True, c)

    siguiente = d + timedelta(days=1)
    tipo_hoy, tipo_sig = pl.tipo_dia(d), pl.tipo_dia(siguiente)
    movidos, cancelados, ofrecer = [], [], []
    for b in reales:
        rg.cancelar(b, "tarde en familia", True, c)
        if pl.dia_tranquilo(d):
            cancelados.append(b)                       # fin de semana / festivo: solo se cancela
        elif tipo_sig == "laboral":
            ya = pdb.fila("SELECT id FROM bloques_dia WHERE fecha = ? AND clave = ? AND estado NOT IN ('omitido', "
                          "'reemplazado') AND ? NOT IN ('datacamp', 'extra', 'evento')",
                          (siguiente.isoformat(), b["clave"], b["clave"]))
            t = None if ya else _hueco_en(siguiente, int(b["duracion"]), _ventana_siguiente(b, siguiente))
            if t is None:
                cancelados.append(b)
                continue
            _copiar(b, siguiente, t, f"{b['titulo']} (de la tarde en familia del {DIAS_TXT[d.weekday()]})", c)
            movidos.append((b, t))
        else:
            ofrecer.append(b)                          # mañana es fin de semana / festivo: se le pregunta
    rg.ordenar_dia(d, c)
    c.sync()

    from .planificador import h12, fecha_txt
    lineas = [f"👨‍👩‍👦 Listo, señor: {titulo.lower() if titulo.startswith('Tarde en') else titulo} el "
              f"{fecha_txt(d)}, de {h12(_h(a))} a {h12(_h(z))}".rstrip(".") + ". ¡Disfrútela!"]
    if movidos:
        lineas.append(f"➡️ Pasé al {DIAS_TXT[siguiente.weekday()]}: " + " · ".join(
            f"{b.get('emoji') or ''} {b['titulo']} {h12(_h(t))}" for b, t in movidos))
    if cancelados:
        lineas.append(("🌿 Esta tarde se libera: " if pl.dia_tranquilo(d) else "✖️ No va (no hubo espacio): ") + " · ".join(f"{b.get('emoji') or ''} {b['titulo']}"
                                                                  for b in cancelados))
    botones = []
    if ofrecer:
        dia_txt = DIAS_TXT[siguiente.weekday()]
        festivo = " (festivo)" if tipo_sig == "festivo" else ""
        lineas.append(f"¿Desea pasar algo de esta tarde al {dia_txt}{festivo} en la tarde? Es su día de descanso: "
                      "solo lo que usted elija y sin avisos.")
        lineas.append("De esta tarde: " + " · ".join(f"{b.get('emoji') or ''} {b['titulo']}" for b in ofrecer))
        botones = [[{"texto": f"➕ {b.get('emoji') or ''} {b['titulo'][:24]} el {dia_txt}", "data": f"fam:{b['id']}"}]
                   for b in ofrecer[:5]]
        botones.append([{"texto": "No, gracias", "data": "fam:no"}])
    return {"texto": "\n".join(lineas), "botones": botones, "id": nid}


def _copiar(b: dict, dia: date, t: int, titulo: str, c) -> int:
    """Copia el bloque a otro día (fijo: el replaneo lo respeta)."""
    from . import horario_reglas as rg
    nid = pdb.ejecutar(
        "INSERT INTO bloques_dia (bloque_id, fecha, titulo, objetivo_id, hora, hora_plan, duracion, modo, clave, tipo, "
        "emoji, color, minima, origen, verificado, verificar, fijo, estado) VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?,?, "
        "'extra', '', ?, 1, 'pendiente')",
        (dia.isoformat(), titulo[:80], b.get("objetivo_id"), _h(t), _h(t), int(b["duracion"]), b.get("modo"),
         b.get("clave"), b.get("tipo"), b.get("emoji"), b.get("color"), b.get("minima") or "", b.get("verificar")))
    rg.limpiar_huecos(dia, t, t + int(b["duracion"]), c, nid)
    c.ids.append(nid)
    return nid


def reponer(bid: int) -> str:
    """Botón «➕ … el sábado»: pasa esa actividad de la tarde en familia a la tarde del día siguiente (fin de semana).
    Única excepción: aquí SÍ se ofrece DataCamp un fin de semana."""
    from . import horario_reglas as rg
    from .planificador import h12
    b = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bid,))
    if not b or not (b.get("motivo") or "").endswith("tarde en familia"):
        return "No encontré esa actividad de la tarde en familia."
    d = date.fromisoformat(b["fecha"])
    dia = d + timedelta(days=1)
    if pdb.fila("SELECT id FROM bloques_dia WHERE fecha = ? AND titulo LIKE ? AND estado NOT IN ('omitido', "
                "'reemplazado')", (dia.isoformat(), f"{b['titulo']} (repuesto%")):
        return f"{b['titulo']} ya está en el {DIAS_TXT[dia.weekday()]}. 👍"
    t = _hueco_en(dia, int(b["duracion"]), [["14:00", HASTA]])
    if t is None:
        return f"El {DIAS_TXT[dia.weekday()]} en la tarde ya no hay espacio para {b['titulo']}."
    c = rg.Cambios()
    _copiar(b, dia, t, f"{b['titulo']} (repuesto de la tarde en familia del {DIAS_TXT[d.weekday()]})", c)
    c.sync()
    return f"✅ {b.get('emoji') or ''} {b['titulo']}: el {DIAS_TXT[dia.weekday()]} a las {h12(_h(t))}, sin avisos."


# ── Frases ────────────────────────────────────────────────

def _fecha(t: str) -> date | None:
    hoy = pdb.hoy()
    if re.search(r"\bpasado manana\b", t):
        return hoy + timedelta(days=2)
    if re.search(r"\bmanana\b", t):
        return hoy + timedelta(days=1)
    if re.search(r"\b(?:hoy|esta tarde)\b", t):
        return hoy
    m = re.search(r"\b(?:el |este |el proximo )?(lunes|martes|miercoles|jueves|viernes|sabado|domingo)\b", t)
    if m:
        dif = (DIAS.index(m.group(1)) - hoy.weekday()) % 7
        return hoy + timedelta(days=dif or 7)
    return None


def _horas(t: str) -> tuple[int | None, int | None]:
    m = re.search(r"de (?:las )?(\d{1,2})(?::(\d{2}))? (?:a|hasta) (?:las )?(\d{1,2})(?::(\d{2}))?", t)
    if not m:
        return None, None
    def hh(h, mm):
        h = int(h)
        h = h + 12 if h < 12 and h <= 9 else h            # «de 3 a 7» en la tarde
        return h * 60 + int(mm or 0)
    return hh(m.group(1), m.group(2)), hh(m.group(3), m.group(4))


async def manejar(texto: str, origen: str = "") -> dict | None:
    from .estudio_service import _norm
    t = re.sub(r"^(?:jarvis )+", "", _norm(texto))
    if not re.search(r"\btarde\b", t):
        return None
    m = re.search(r"(?:comparto|compartir|compartire|voy a compartir|paso la tarde|pasare la tarde|estare|salgo|"
                  r"saldre|tarde) (?:en familia|con (?:mi |mis )?([a-zñ ]+?))(?: de (?:las )?\d| hasta|$)", t)
    if not m and not re.search(r"tarde (?:en|de) familia", t):
        return None
    d = _fecha(t) or pdb.hoy()
    quien = "familia"
    if m and m.group(1):
        quien = m.group(1).strip()
        quien = re.sub(r"\b(?:hoy|manana|el|este|en|la|tarde|lunes|martes|miercoles|jueves|viernes|sabado|domingo)\b",
                       "", quien).strip() or "familia"
        quien = {"mama": "mi mamá", "papa": "mi papá", "papas": "mis papás", "hermano": "mi hermano",
                 "hermana": "mi hermana", "hermanos": "mis hermanos"}.get(quien, quien)
    a, z = _horas(t)
    r = programar(d, quien, a, z)
    acc = {"tipo": "botones", "botones": r["botones"]} if r["botones"] else None
    return {"respuesta": r["texto"], "accion": acc}
