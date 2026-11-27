"""
backend/services/horario_edicion.py — Cambios al horario (por voz, Telegram o la herramienta de Claude)

  agregar(fecha, hora, minutos, título)   «mañana a las 3 p. m. llevo las sillas a arreglar»
  mover(id, fecha, hora) · renombrar(id, título) · quitar(id)
  quitar_trabajo(fecha, parte)            «reemplaza el bloque de trabajo de la mañana»
  sin_trabajo(fecha)                      «mañana no trabajo»
  gimnasio_temprano(fecha)
  programar(título, fecha, hora?, reemplaza?)   sin hora → propone opciones (hoy / en lugar de… / otro día)
  cambiar_plantilla(actividad, dia?, hora?, minutos?, titulo?, dias?)
                                          «la misa de los jueves pásala a las 5 p. m.» (cambio PERMANENTE)

Lo que el señor agrega o ajusta queda «fijo»: al replanear no se toca. Lo flexible que choca se reacomoda;
lo fijo (misa, aseo…) no se mueve y se avisa.
"""
import asyncio
import re
from datetime import date, datetime, timedelta

from . import planificador as pl
from . import productividad_db as pdb
from .music_service import norm

ALIAS = {
    "ingles": ["ingles", "english"],
    "datacamp": ["datacamp", "data camp"],
    "versatil": ["aprendizaje", "versatil", "aprender"],
    "gimnasio": ["gimnasio", "gym", "pesas"],
    "cicla_trote": ["cicla", "trote", "trotar", "bicicleta", "bici", "correr"],
    "trabajo": ["trabajo", "trabajar", "bloque de trabajo", "laboral", "gba"],
    "almuerzo": ["ayudar a mi mama", "ayudar a mama", "almuerzo con mi mama", "ayudar con el almuerzo",
                 "ayudarle a mi mama", "cocinar con mi mama"],
    "biblia": ["biblia", "oracion", "lectura biblica", "orar"],
    "loza": ["loza", "losa", "platos"],
    "aseo_sencillo": ["aseo", "limpiar", "limpieza"],
    "ducha": ["ducha", "banarme", "banar"],
    "desayuno": ["desayuno", "desayunar"],
}
NO_MOVIBLES = {"ancla", "rutina", "comida", "reunion", "lista"}


def clave_de(texto: str) -> str | None:
    t = norm(texto)
    tema = norm(pl.tema_aprendizaje())
    if tema and tema in t:
        return "versatil"
    for clave, palabras in ALIAS.items():
        if any(re.search(rf"\b{re.escape(p)}\b", t) for p in palabras):
            return clave
    return None


def _actividad(clave: str | None) -> dict:
    return next((a for a in pl.plantilla()["actividades"] if a["clave"] == clave), {}) if clave else {}


def _sync(ids: list[int], borrar: list[str] | None = None):
    """Al calendario solo si ese día ya está guardado (hoy, o mañana después de las 10 p. m.)."""
    ids = [i for i in ids if pl._toca_calendario(i)]
    if ids or borrar:
        try:
            asyncio.get_running_loop().create_task(pl.sincronizar_eventos(ids, borrar or []))
        except RuntimeError:
            pass


def _ocupa(f: dict) -> tuple[int, int]:
    return pl._m(f["hora"]), pl._m(f["hora"]) + f["duracion"]


def _choques(fecha: date, ini: int, fin: int, excluir: int | None = None) -> list[dict]:
    return [f for f in pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND estado IN ('pendiente', "
                                 "'reprogramado', 'pospuesto') AND tipo NOT IN ('lista', 'reunion') ORDER BY hora",
                                 (fecha.isoformat(),))
            if f["id"] != excluir and _ocupa(f)[0] < fin and _ocupa(f)[1] > ini
            and f["clave"] not in ("despertar", "revision", "verificacion", "plan_semanal")]


def _resolver_choques(fecha: date, ini: int, fin: int, nuevo_id: int) -> tuple[list[str], list[str], list[int]]:
    """Lo flexible se reacomoda, los huecos desaparecen, el trabajo se recorta; lo fijo solo se avisa."""
    movidos, avisos, cambiados = [], [], []
    borrar = []
    for f in _choques(fecha, ini, fin, excluir=nuevo_id):
        a, b = _ocupa(f)
        if f["tipo"] == "hueco":
            pdb.ejecutar("DELETE FROM bloques_dia WHERE id = ?", (f["id"],))
            if f.get("evento_id"):
                borrar.append(f["evento_id"])
            continue
        if f["clave"] == "trabajo":
            if ini <= a and fin >= b:                                   # lo cubre entero
                pdb.ejecutar("UPDATE bloques_dia SET estado = 'reemplazado' WHERE id = ?", (f["id"],))
                if f.get("evento_id"):
                    borrar.append(f["evento_id"])
            elif ini <= a:                                              # recorta el inicio
                pdb.ejecutar("UPDATE bloques_dia SET hora = ?, duracion = ? WHERE id = ?",
                             (pl._hhmm(fin), b - fin, f["id"]))
                cambiados.append(f["id"])
            elif fin >= b:                                              # recorta el final
                pdb.ejecutar("UPDATE bloques_dia SET duracion = ? WHERE id = ?", (ini - a, f["id"]))
                cambiados.append(f["id"])
            else:                                                       # queda en medio: se parte en dos
                pdb.ejecutar("UPDATE bloques_dia SET duracion = ? WHERE id = ?", (ini - a, f["id"]))
                nid = pdb.ejecutar(
                    "INSERT INTO bloques_dia (bloque_id, fecha, titulo, objetivo_id, hora, hora_plan, duracion, modo, "
                    "clave, tipo, emoji, color, origen, verificado, verificar, fijo) "
                    "SELECT NULL, fecha, titulo, objetivo_id, ?, ?, ?, modo, clave, tipo, emoji, color, origen, '', "
                    "NULL, fijo FROM bloques_dia WHERE id = ?", (pl._hhmm(fin), pl._hhmm(fin), b - fin, f["id"]))
                cambiados += [f["id"], nid]
            movidos.append(f"💼 El bloque de trabajo se ajustó alrededor de {pl.h12(ini)}–{pl.h12(fin)}")
            continue
        if f["tipo"] in NO_MOVIBLES:
            avisos.append(f"{f['emoji']} {f['titulo']} ({pl.h12(f['hora'])}) se cruza; esa no la muevo")
            continue
        prop = pl.proponer(f["clave"], f["duracion"], fecha, excluir=f["id"])
        destino = prop["hoy"] or prop["otro_dia"]
        if destino:
            d, t = destino
            pdb.ejecutar("UPDATE bloques_dia SET fecha = ?, hora = ?, hora_plan = ?, avisos = 0, preaviso = 0, "
                         "fijo = 1, estado = 'pendiente' WHERE id = ?", (d.isoformat(), pl._hhmm(t), pl._hhmm(t), f["id"]))
            cuando = "" if d == fecha else f" del {pl.DIAS_NOMBRE[d.weekday()]}"
            movidos.append(f"{f['emoji']} {f['titulo']} → {pl.h12(t)}{cuando}")
            cambiados.append(f["id"])
        else:
            avisos.append(f"{f['emoji']} {f['titulo']} no cupo en otro lado esta semana")
    _sync(cambiados, borrar)
    return movidos, avisos, cambiados


def _respuesta(base: str, movidos: list[str], avisos: list[str]) -> str:
    movidos = list(dict.fromkeys(movidos))
    if movidos:
        base += "\nReacomodé: " + " · ".join(movidos)
    if avisos:
        base += "\n⚠️ " + " · ".join(avisos)
    return base


# ════════════════════════════════════════════════════════════
#  Operaciones
# ════════════════════════════════════════════════════════════

def ver(fecha: date) -> list[dict]:
    return [{"id": f["id"], "hora": pl.h12(f["hora"]), "hora_24": f["hora"], "minutos": f["duracion"],
             "titulo": f["titulo"], "tipo": f["tipo"], "estado": f["estado"], "clave": f["clave"]}
            for f in pl.bloques_del_dia(fecha) if f["tipo"] != "lista"]


def agregar(fecha: date, hora: str, minutos: int, titulo: str, clave: str | None = None,
            reemplaza: int | None = None) -> dict:
    clave = clave or clave_de(titulo) or "extra"
    a = _actividad(clave)
    if reemplaza:
        r = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (reemplaza,))
        if r:
            pdb.ejecutar("UPDATE bloques_dia SET estado = 'reemplazado' WHERE id = ?", (reemplaza,))
            if r.get("evento_id"):
                _sync([], [r["evento_id"]])
    # Si ya estaba planeada esa actividad ese día (p. ej. inglés), se mueve en vez de duplicarla
    previo = pdb.fila("SELECT * FROM bloques_dia WHERE fecha = ? AND clave = ? AND estado IN ('pendiente', "
                      "'reprogramado') AND ? NOT IN ('extra', 'trabajo')", (fecha.isoformat(), clave, clave))
    ini = pl._m(hora)
    if previo:
        pdb.ejecutar("UPDATE bloques_dia SET hora = ?, hora_plan = ?, duracion = ?, fijo = 1, avisos = 0, "
                     "preaviso = 0 WHERE id = ?", (hora, hora, minutos, previo["id"]))
        nid = previo["id"]
    else:
        nid = pdb.ejecutar(
            "INSERT INTO bloques_dia (bloque_id, fecha, titulo, objetivo_id, hora, hora_plan, duracion, modo, clave, "
            "tipo, emoji, color, minima, origen, verificado, verificar, fijo) "
            "VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?,?, 'extra', '', ?, 1)",
            (fecha.isoformat(), titulo[:80], pl._objetivo_id(a.get("objetivo")), hora, hora, minutos, a.get("modo"),
             clave, a.get("tipo", "extra") if clave != "extra" else "extra", a.get("emoji", "📌"),
             a.get("color", "familia"), a.get("minima", ""), a.get("verificar")))
    movidos, avisos, _ = _resolver_choques(fecha, ini, ini + minutos, nid)
    _sync([nid])
    return {"id": nid, "texto": _respuesta(f"📌 Listo: {titulo} el {pl.fecha_txt(fecha)} a las {pl.h12(hora)} "
                                           f"({pl.duracion_txt(minutos)}).", movidos, avisos)}


def mover(bid: int, fecha: date | None, hora: str) -> dict:
    f = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bid,))
    if not f:
        return {"texto": "No encontré esa actividad."}
    fecha = fecha or date.fromisoformat(f["fecha"])
    pdb.ejecutar("UPDATE bloques_dia SET fecha = ?, hora = ?, hora_plan = ?, fijo = 1, avisos = 0, preaviso = 0, "
                 "estado = 'pendiente' WHERE id = ?", (fecha.isoformat(), hora, hora, bid))
    movidos, avisos, _ = _resolver_choques(fecha, pl._m(hora), pl._m(hora) + f["duracion"], bid)
    _sync([bid])
    return {"texto": _respuesta(f"🔄 {f['titulo']} quedó el {pl.fecha_txt(fecha)} a las {pl.h12(hora)}.", movidos, avisos)}


def renombrar(bid: int, titulo: str) -> dict:
    f = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bid,))
    if not f:
        return {"texto": "No encontré esa actividad."}
    pdb.ejecutar("UPDATE bloques_dia SET titulo = ?, fijo = 1 WHERE id = ?", (titulo[:80], bid))
    _sync([bid])
    return {"texto": f"✏️ «{f['titulo']}» ahora se llama «{titulo}»."}


def quitar(bid: int) -> dict:
    f = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bid,))
    if not f:
        return {"texto": "No encontré esa actividad."}
    pdb.ejecutar("UPDATE bloques_dia SET estado = 'omitido', motivo = 'quitado del horario', fijo = 1 WHERE id = ?",
                 (bid,))
    _sync([], [f["evento_id"]] if f.get("evento_id") else [])
    return {"texto": f"🗑️ Quité {f['titulo']} ({pl.h12(f['hora'])}) del {pl.fecha_txt(date.fromisoformat(f['fecha']))}."}


async def _replanear(fecha: date) -> str:
    await pl.armar_semana(fecha)
    return pl.horario_dia_texto(fecha, f"🗓️ Así quedó el {pl.fecha_txt(fecha)}:")


async def quitar_trabajo(fecha: date, parte: str = "manana") -> dict:
    parte = {"mañana": "manana", "am": "manana", "pm": "tarde"}.get(parte, parte)
    if parte not in ("manana", "tarde", "todo"):
        parte = "manana"
    pdb.guardar_ajuste(f"trabajo_quitar:{fecha.isoformat()}", parte)
    texto = await _replanear(fecha)
    que = {"manana": "de la mañana", "tarde": "de la tarde", "todo": "del día"}[parte]
    return {"texto": f"Listo, quité el trabajo {que}. Reacomodé ese espacio (estudio, pendientes de la semana o "
                     f"descanso):\n\n{texto}"}


async def sin_trabajo(fecha: date) -> dict:
    pdb.guardar_ajuste(f"sin_trabajo:{fecha.isoformat()}", True)
    texto = await _replanear(fecha)
    return {"texto": f"🌴 Anotado: el {pl.fecha_txt(fecha)} no trabaja. Le armé el día así:\n\n{texto}"}


async def gimnasio_temprano(fecha: date) -> dict:
    pdb.guardar_ajuste(f"gym_manana:{fecha.isoformat()}", True)
    texto = await _replanear(fecha)
    return {"texto": f"🏋️ Hecho: gimnasio temprano y el trabajo después.\n\n{texto}"}


async def programar(titulo: str, fecha: date, hora: str | None = None, reemplaza: int | None = None,
                    minutos: int | None = None) -> dict:
    clave = clave_de(titulo)
    a = _actividad(clave)
    dur = minutos or (int(pl._valor(a.get("duracion", 60), fecha, pl.tipo_dia(fecha))) if a.get("duracion") else 60)
    nombre = a.get("titulo", titulo).replace("{tema}", pl.tema_aprendizaje()) if a else titulo
    if hora:
        return agregar(fecha, hora, dur, nombre, clave, reemplaza)
    prop = await asyncio.to_thread(pl.proponer, clave or "extra", dur, fecha)
    texto, botones = pl.texto_propuesta(nombre, prop)
    return {"texto": texto, "botones": botones}


def parsear_fecha(texto: str) -> date | None:
    """«hoy» · «mañana» · «pasado mañana» · «el viernes» · «2026-12-04»."""
    t = norm(texto)
    hoy = pdb.hoy()
    if m := re.search(r"(\d{4}-\d{2}-\d{2})", texto):
        return date.fromisoformat(m.group(1))
    if "pasado manana" in t:
        return hoy + timedelta(days=2)
    if re.search(r"\bmanana\b", t) and not re.search(r"de la manana|en la manana|por la manana", t):
        return hoy + timedelta(days=1)
    if re.search(r"\bhoy\b", t):
        return hoy
    for i, dia in enumerate(["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]):
        if re.search(rf"\b{dia}\b", t):
            delta = (i - hoy.weekday()) % 7 or 7
            return hoy + timedelta(days=delta)
    return None


def parsear_hora(texto: str) -> str | None:
    """«3 p. m.» · «3:30 pm» · «15:30» · «a las 3 de la tarde» → «15:30»."""
    t = norm(texto).replace(".", "")
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a m|p m|de la manana|de la tarde|de la noche|m\b)?", t)
    if not m:
        return None
    h, mi, suf = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(" ", "")
    if suf in ("pm", "delatarde", "delanoche") and h < 12:
        h += 12
    elif suf in ("am", "delamanana") and h == 12:
        h = 0
    elif not suf and 1 <= h <= 6:
        h += 12                                   # «a las 3» casi siempre es de la tarde
    if not (0 <= h < 24 and 0 <= mi < 60):
        return None
    return f"{h:02d}:{mi:02d}"


DIAS_TXT = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _buscar_en_plantilla(texto: str, dia: int | None) -> tuple[list[dict], list[dict]]:
    """Actividades de la plantilla que coinciden con el texto (y con el día, si lo dio)."""
    acts = pl.plantilla()["actividades"]
    t = norm(texto)
    clave = clave_de(texto)
    cands = [a for a in acts if a["clave"] == clave] if clave else []
    if clave and clave.startswith("aseo"):
        cands = [a for a in acts if a["clave"].startswith("aseo")]
    if not cands:
        cands = [a for a in acts if t and (t in norm(a["titulo"]) or norm(a["titulo"]) in t
                                            or t.replace(" ", "_") in a["clave"])]
    if not cands:                                      # palabra por palabra («misa», «sacha», «cama»…)
        palabras = [w for w in t.split() if len(w) > 3]
        cands = [a for a in acts if any(w in norm(a["titulo"]) or w in a["clave"] for w in palabras)]
    con_dia = [a for a in cands if dia is None or dia in (a.get("dias") or [])]
    return cands, con_dia


async def cambiar_plantilla(actividad: str, dia: int | None = None, hora: str | None = None,
                            minutos: int | None = None, titulo: str | None = None,
                            dias: list[int] | None = None) -> dict:
    """Cambio PERMANENTE en la plantilla semanal (todas las semanas). Rehace desde mañana."""
    import json
    cands, con_dia = _buscar_en_plantilla(actividad, dia)
    if not cands:
        return {"texto": f"No encontré «{actividad}» en la plantilla del horario."}
    if not con_dia:
        cuando = ", ".join(f"{a['titulo']} ({'/'.join(DIAS_TXT[d] for d in a.get('dias', []))})" for a in cands)
        return {"texto": f"«{actividad}» no está los {DIAS_TXT[dia]}. En la plantilla tengo: {cuando}."}
    if len(con_dia) > 1:
        cuando = "; ".join(f"{a['titulo']}: {'/'.join(DIAS_TXT[d] for d in a.get('dias', []))}"
                           f"{' ' + pl.h12(a['hora']) if a.get('hora') else ''}" for a in con_dia)
        return {"texto": f"Hay varias actividades así ({cuando}). ¿Cuál cambio? Indique el día."}
    a = con_dia[0]
    if hora and not a.get("hora"):
        return {"texto": f"{a['titulo']} es flexible (Jarvis le busca espacio cada semana), no tiene hora fija. "
                         "Puedo programarla un día concreto a esa hora con «programar» o «agregar»."}
    P = pl.plantilla()
    obj = next(x for x in P["actividades"] if x["clave"] == a["clave"])
    cambios = []
    if hora:
        cambios.append(f"hora {pl.h12(obj['hora'])} → {pl.h12(hora)}")
        obj["hora"] = hora
    if minutos:
        cambios.append(f"duración {obj.get('duracion')} → {minutos} min")
        obj["duracion"] = int(minutos)
    if titulo:
        cambios.append(f"nombre «{obj['titulo']}» → «{titulo}»")
        obj["titulo"] = titulo
    if dias is not None:
        dias = sorted({int(d) for d in dias if 0 <= int(d) <= 6})
        if dias:
            cambios.append(f"días {'/'.join(DIAS_TXT[d] for d in obj.get('dias', []))} → "
                           f"{'/'.join(DIAS_TXT[d] for d in dias)}")
            obj["dias"] = dias
    if not cambios:
        return {"texto": "No me dijo qué cambiar (hora, duración, nombre o días)."}
    pl.ARCHIVO_PLANTILLA.write_text(json.dumps(P, ensure_ascii=False, indent=2), encoding="utf-8")
    manana = pdb.hoy() + timedelta(days=1)
    await pl.armar_semana(manana)
    return {"texto": f"✅ Cambio permanente en {obj['titulo']}: " + "; ".join(cambios) +
                     ". Ya rehice el horario desde mañana; las próximas semanas salen así.".replace("m..", "m.")}
