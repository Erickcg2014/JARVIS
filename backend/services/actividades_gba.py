"""
backend/services/actividades_gba.py — Registro de actividades de GBA, correo de los miércoles y atajos

Carpeta: GBA/ACTIVIDADES/AAAA-MM/
    AAAA-MM-DD.txt     lo anotado ese día («[10:42] Terminé la caracterización de AMAR»)
    correos/AAAA-MM-DD.txt   los reportes semanales (los que Jarvis redacta o los que el señor guarda)
    reportes/          reportes de sus agentes / Claude Code (cualquier .txt o .md)

Comandos (voz, app o Telegram):
  «Jarvis, anota en GBA: terminé de caracterizar la base AMAR»   · «GBA: reunión con Visionamos sobre NILO»
  «Hoy caractericé dos bases y ajusté permisos en Data SolidarIA» (justo después de la pregunta de cierre)
  «Guarda el correo semanal: Cordial saludo, …»                 · «Redacta el correo de los miércoles»
  «¿Qué anoté esta semana?»
  «Realiza la cuenta de cobro» [de noviembre] · «Actualiza el informe» · «Ya subí la cuenta de cobro»
  «Sin novedad en la cuenta de cobro» · «Hay novedad en la cuenta de cobro» · «Novedad: …»

Tareas programadas (solo días laborales y dentro del contrato):
  L-J 16:00 y V 14:00 → «¿Qué hizo hoy en GBA?»
  Viernes 14:05       → resumen de la semana y días sin registro
  Miércoles 07:30     → borrador del correo de reporte semanal (NO lo envía)
"""
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from . import productividad_db as pdb
from .cuentas_cobro import GBA_DIR, MESES, config, _d
from .music_service import norm

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def carpeta(d: date) -> Path:
    c = GBA_DIR / "ACTIVIDADES" / f"{d.year}-{d.month:02d}"
    (c / "correos").mkdir(parents=True, exist_ok=True)
    (c / "reportes").mkdir(parents=True, exist_ok=True)
    return c


def anotar(texto: str, cuando: datetime | None = None) -> Path:
    cuando = cuando or pdb.ahora()
    ruta = carpeta(cuando.date()) / f"{cuando.date().isoformat()}.txt"
    with open(ruta, "a", encoding="utf-8") as f:
        texto = texto.strip()
        f.write(f"[{cuando.strftime('%H:%M')}] {texto[:1].upper() + texto[1:]}\n")
    return ruta


def guardar_correo(texto: str, d: date | None = None) -> Path:
    d = d or pdb.hoy()
    ruta = carpeta(d) / "correos" / f"{d.isoformat()}.txt"
    ruta.write_text(texto.strip() + "\n", encoding="utf-8")
    return ruta


def _rango(desde: date, hasta: date):
    d = desde
    while d <= hasta:
        yield d
        d += timedelta(days=1)


def notas_periodo(desde: date, hasta: date) -> str:
    """Todo lo registrado entre dos fechas: notas diarias, correos semanales y reportes de agentes."""
    partes, vistos = [], set()
    for d in _rango(desde, hasta):
        base = GBA_DIR / "ACTIVIDADES" / f"{d.year}-{d.month:02d}"
        dia = base / f"{d.isoformat()}.txt"
        if dia.exists():
            partes.append(f"## {DIAS[d.weekday()]} {d.isoformat()}\n{dia.read_text(encoding='utf-8').strip()}")
        correo = base / "correos" / f"{d.isoformat()}.txt"
        if correo.exists():
            partes.append(f"## Correo semanal enviado el {d.isoformat()}\n{correo.read_text(encoding='utf-8').strip()}")
        if base not in vistos:
            vistos.add(base)
            for f in sorted((base / "reportes").glob("*")) if (base / "reportes").exists() else []:
                mod = date.fromtimestamp(f.stat().st_mtime)
                if f.suffix.lower() in (".txt", ".md") and desde <= mod <= hasta:
                    partes.append(f"## Reporte «{f.name}» ({mod.isoformat()})\n{f.read_text(encoding='utf-8')[:6000]}")
    return "\n\n".join(partes)


def dias_sin_registro(desde: date, hasta: date) -> list[date]:
    from .planificador import tipo_dia
    faltan = []
    for d in _rango(desde, hasta):
        if tipo_dia(d) == "laboral":
            if not (GBA_DIR / "ACTIVIDADES" / f"{d.year}-{d.month:02d}" / f"{d.isoformat()}.txt").exists():
                faltan.append(d)
    return faltan


def _en_contrato(d: date) -> bool:
    c = config()["contrato"]
    return _d(c["inicio"]) <= d <= _d(c["fin"])


def _fecha_correo(d: date) -> str:
    return f"{DIAS[d.weekday()]} {d.day:02d} de {MESES[d.month - 1]}"


# ════════════════════════════════════════════════════════════
#  Correo de los miércoles
# ════════════════════════════════════════════════════════════

FORMATO_CORREO = """Cordial saludo,
Hago envío del reporte de actividades de la semana desde el {desde} hasta el {hasta}.

QUE HICE:

* …

QUE VOY HACER:

* …

BLOQUEANTES:

* …"""


async def redactar_correo(hasta: date | None = None) -> str:
    from . import ai_service
    hasta = hasta or pdb.hoy()
    desde = hasta - timedelta(days=7)
    notas = notas_periodo(desde + timedelta(days=1), hasta)
    anterior = GBA_DIR / "ACTIVIDADES" / f"{desde.year}-{desde.month:02d}" / "correos" / f"{desde.isoformat()}.txt"
    previo = anterior.read_text(encoding="utf-8") if anterior.exists() else "(no hay)"
    encabezado = FORMATO_CORREO.format(desde=_fecha_correo(desde), hasta=_fecha_correo(hasta))
    if not notas.strip():
        return ("No tengo actividades registradas desde el " + _fecha_correo(desde) + ". Cuénteme qué hizo esta "
                "semana y le redacto el correo.")
    pedido = f"""Redacta el correo semanal de reporte de actividades de un Ingeniero de Datos Junior (GBA / \
proyecto de Gobierno de Datos de Visionamos). Copia EXACTAMENTE este formato (mismas mayúsculas, viñetas «* » y \
espacios), cambiando solo las viñetas:

{encabezado}

Correo de la semana anterior (para continuidad de pendientes y bloqueantes):
{previo}

Actividades registradas esta semana (única fuente de verdad, no inventes nada):
{notas}

Reglas: 2 a 5 viñetas por sección, frases cortas en tono formal. «QUE VOY HACER» = pendientes reales y \
siguientes pasos. «BLOQUEANTES» = solo bloqueos reales (si no hay, escribe «* Ninguno.»). Responde solo con el \
correo, sin comentarios."""
    resp = await ai_service._claude_llamar(max_tokens=900, timeout=60, messages=[{"role": "user", "content": pedido}])
    return "".join(b.text for b in resp.content if b.type == "text").strip()


# ════════════════════════════════════════════════════════════
#  Atajos
# ════════════════════════════════════════════════════════════

def _limpio(texto: str) -> str:
    return re.sub(r"^\s*(?:(?:oye|hey)\s+)?jarvis[,.\s]*", "", texto.strip(), flags=re.I)


def _mes_en(t: str) -> tuple[int, int]:
    hoy = pdb.hoy()
    for i, m in enumerate(MESES, 1):
        if re.search(rf"\b{m}\b", t):
            anio = hoy.year if i <= hoy.month + 1 else hoy.year - 1
            return anio, i
    return hoy.year, hoy.month


async def manejar(texto: str, origen: str = "pc") -> dict | None:
    from . import cuentas_cobro as cc
    original = _limpio(texto)
    t = norm(original)

    # Anotar una actividad
    m = re.match(r"^(?:anota|registra|apunta|agrega|guarda)(?:me)?\s+(?:en|a|para)?\s*(?:gba|el trabajo|trabajo|"
                 r"actividades(?: de gba)?)\s*[:,.\-–]?\s*(?P<a>.+)$", original, re.I | re.S) \
        or re.match(r"^gba\s*[:,\-–]\s*(?P<a>.+)$", original, re.I | re.S)
    if m and len(m.group("a").strip()) > 3:
        anotar(m.group("a"))
        return {"respuesta": "Anotado en sus actividades de GBA, señor.", "accion": None}

    # Respuesta a «¿Qué hizo hoy en GBA?»
    espera = pdb.ajuste("gba_espera") or {}
    if espera.get("hasta", "") > pdb.ahora().isoformat():
        if re.match(r"^hoy\b", t) or re.fullmatch(r"(?:nada|no trabaje|no hice nada|dia libre|estuve libre)(?: \w+)*", t):
            pdb.guardar_ajuste("gba_espera", None)
            if re.match(r"^hoy\b", t):
                anotar(re.sub(r"^hoy[,:\s]+", "", original, flags=re.I))
                return {"respuesta": "Perfecto, señor. Quedó en el registro de hoy.", "accion": None}
            anotar("(Sin actividades reportadas)")
            return {"respuesta": "Entendido, señor. Lo dejé registrado.", "accion": None}

    # Guardar el correo semanal que envió
    m = re.match(r"^(?:guarda|registra|anota)\s+(?:el\s+)?correo\s+(?:semanal|de los mi[eé]rcoles|de actividades)"
                 r"\s*[:,]?\s*(?P<c>.+)$", original, re.I | re.S)
    if m:
        guardar_correo(m.group("c"))
        return {"respuesta": "Listo, señor. Guardé el correo semanal en sus actividades de GBA.", "accion": None}

    if re.search(r"(?:redacta|haz|hazme|prepara|escribe)(?:me)? (?:el )?(?:correo|reporte) (?:semanal|de los miercoles|"
                 r"de actividades|de la semana)", t):
        correo = await redactar_correo()
        return {"respuesta": correo, "accion": None}

    if re.search(r"que (?:anote|he anotado|registre|tengo registrado)(?: (?:hoy|esta semana|en gba))*", t):
        hoy = pdb.hoy()
        desde = hoy - timedelta(days=hoy.weekday())
        notas = notas_periodo(desde, hoy)
        return {"respuesta": notas or "Esta semana no tiene actividades anotadas, señor.", "accion": None}

    # Cuenta de cobro
    nov = pdb.ajuste("gba_novedad") or {}
    if re.fullmatch(r"(?:sin novedad(?:es)?|no hay novedad(?:es)?|ninguna novedad)(?: (?:en|para) la cuenta de cobro)?", t):
        if nov:
            pdb.guardar_ajuste("gba_novedad", {**nov, "estado": "sin_novedad"})
        return {"respuesta": "Perfecto, señor. Mañana a primera hora le genero la cuenta de cobro y el informe.",
                "accion": None}
    if re.fullmatch(r"(?:hay|tengo) (?:una )?novedad(?:es)?(?: (?:en|para) la cuenta de cobro)?", t):
        hoy = pdb.hoy()
        pdb.guardar_ajuste("gba_novedad", {"mes": f"{hoy.year}-{hoy.month:02d}", "estado": "hay_novedad"})
        return {"respuesta": "Cuénteme la novedad, señor, empezando con «novedad:» (por ejemplo «novedad: trabajé 2 "
                             "días extra» o «novedad: me prorrogaron el contrato hasta el 31 de enero»).",
                "accion": None}
    m = re.match(r"^novedad\s*[:,]\s*(?P<n>.+)$", original, re.I | re.S)
    if m:
        pdb.guardar_ajuste("gba_novedad", {**nov, "estado": "hay_novedad", "detalle": m.group("n").strip()})
        return {"respuesta": "Anotada la novedad, señor. Como cambia la cuenta, no la genero sola: ajustamos los datos "
                             "y luego me dice «realiza la cuenta de cobro».", "accion": None}

    if re.search(r"(?:realiza|haz|hazme|genera|prepara|elabora)(?:me)? (?:la |las )?cuentas? de cobro", t):
        anio, mes = _mes_en(t)
        r = await cc.generar(anio, mes)
        if r.get("archivos"):
            from . import telegram_bot
            for a in r["archivos"]:
                if a.endswith(".pdf") or not any(x.endswith(".pdf") for x in r["archivos"]):
                    await telegram_bot.send_document_to_owner(a, Path(a).name)
        return {"respuesta": r["texto"], "accion": None}

    if re.search(r"actualiza (?:el )?informe(?: de gestion)?|regenera (?:la )?cuenta de cobro", t):
        anio, mes = _mes_en(t)
        borrador = cc.borrador_guardado(anio, mes)
        if not borrador:
            return {"respuesta": "No encuentro el borrador de ese informe, señor. Dígame «realiza la cuenta de cobro» "
                                 "para generarlo de nuevo.", "accion": None}
        r = await cc.generar(anio, mes, obligaciones=borrador, forzar=True)
        return {"respuesta": r["texto"], "accion": None}

    if re.search(r"ya (?:subi|cargue|monte) (?:la |las )?(?:cuentas? de cobro|documentos|cuenta)(?: al drive)?", t):
        pdb.guardar_ajuste("gba_drive_pendiente", None)
        return {"respuesta": "Excelente, señor. Ya no le recuerdo más lo del Drive este mes.", "accion": None}
    return None


# ════════════════════════════════════════════════════════════
#  Tareas programadas
# ════════════════════════════════════════════════════════════

def _notify():
    from .scheduler import notify_dict
    return notify_dict


def _laboral_en_contrato(d: date) -> bool:
    from .planificador import tipo_dia
    return tipo_dia(d) == "laboral" and _en_contrato(d)


async def preguntar_jornada():
    d = pdb.hoy()
    if not _laboral_en_contrato(d):
        return
    hoy_txt = GBA_DIR / "ACTIVIDADES" / f"{d.year}-{d.month:02d}" / f"{d.isoformat()}.txt"
    pdb.guardar_ajuste("gba_espera", {"hasta": (pdb.ahora() + timedelta(hours=4)).isoformat()})
    extra = " Ya tengo algo anotado de hoy; dígame lo que falte." if hoy_txt.exists() else ""
    await _notify()({"tipo": "notificacion", "mensaje":
        f"💼 ¿Qué hizo hoy en GBA, señor?{extra} Respóndame empezando con «Hoy…» "
        "(ej. «Hoy terminé la caracterización de AMAR y tuve reunión con Visionamos»)."})


async def resumen_viernes():
    d = pdb.hoy()
    if not _en_contrato(d):
        return
    lunes = d - timedelta(days=d.weekday())
    from .planificador import tipo_dia
    laborables = [x for x in (lunes + timedelta(days=i) for i in range(d.weekday() + 1)) if tipo_dia(x) == "laboral"]
    faltan = [x for x in dias_sin_registro(lunes, d) if x != d]
    registrados = len(laborables) - len(dias_sin_registro(lunes, d))
    msg = "📋 Informe de actividades de la semana (GBA).\n"
    msg += (f"Tengo registro de {registrados} de {len(laborables)} días laborales." if registrados else
            "Esta semana no tengo nada anotado.")
    if faltan:
        msg += "\nFaltan: " + ", ".join(f"{DIAS[x.weekday()]} {x.day}" for x in faltan) + \
               ". Complételos hoy (ej. «Jarvis, anota en GBA: el martes …»): el informe de gestión sale de aquí."
    else:
        msg += "\nTodo al día. 👏"
    await _notify()({"tipo": "notificacion", "mensaje": msg})


async def correo_miercoles():
    d = pdb.hoy()
    if not _laboral_en_contrato(d):
        return
    correo = await redactar_correo(d)
    await _notify()({"tipo": "notificacion", "mensaje":
        "✉️ Borrador del reporte semanal para GBA (revíselo y envíelo usted):\n\n" + correo +
        "\n\nCuando lo envíe, si le cambió algo, dígame «guarda el correo semanal: …» con la versión final."})
    if not correo.startswith("No tengo"):
        guardar_correo(correo, d)