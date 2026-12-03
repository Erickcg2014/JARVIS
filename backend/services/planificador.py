"""
backend/services/planificador.py — Horario automático de Jarvis (Fase 12 · horario v3, nov 2026)

Cómo funciona
  1. PLANTILLA (backend/data/plantilla_horario.json): el día completo, desde que se levanta hasta que se acuesta:
     despertar → desayuno → cicla o trote (mar–jue) → ducha → Biblia → inglés → bloques de trabajo (con las
     reuniones de GBA adentro) → almuerzo 1 p. m. (12 m. si hay reunión a la 1) y loza → gimnasio (L/Mi/V
     4:15 p. m.) → DataCamp / aprendizaje → huecos (descanso o estudio) → noche.
  2. Cada noche:  8:00 p. m. horario de mañana para revisarlo (y objetivos de la semana, gimnasio temprano…)
                  9:00 p. m. cumplimiento del día (SÍ / NO por objetivo, con rachas)
                 10:00 p. m. lo guarda en Google Calendar (calendario «Jarvis»).
  3. Durante el día: «acabo de despertarme», «comenzaré con inglés», «voy a aprovechar para…»,
     «mañana no trabajo»; y lo demás por voz/Telegram con la herramienta editar_horario.
  4. Cada 5 minutos revisa el calendario del trabajo: si aparece una reunión encima de un bloque, lo
     mueve; si se cancela una, propone adelantar algo.
  5. NIVELES: inglés, DataCamp y aprendizaje suben o bajan según el cumplimiento de cada semana.
  6. PERIODOS: vacaciones, descanso, festivos, días sin trabajo y, al terminar el contrato con GBA, vacaciones.
  Todas las horas se muestran en formato 12 h (h12).
"""
import asyncio
import json
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path

from . import objetivos_service as obj
from . import productividad_db as pdb

DATA = Path(__file__).resolve().parents[1] / "data"
ARCHIVO_PLANTILLA = DATA / "plantilla_horario.json"
VERSION_PLANTILLA = 3
PASO = 15                         # minutos entre intentos al buscar hueco
COLCHON = 10                      # minutos libres antes y después de una reunión

# ════════════════════════════════════════════════════════════
#  Niveles (arrancan en ~60 % de la meta y suben con datos)
# ════════════════════════════════════════════════════════════

NIVELES_INICIALES = {"despertar": "07:30", "ingles": 30, "datacamp": 3, "versatil": 2, "trote": 2, "libro": 30}
REGLAS_NIVEL = {
    # clave: (paso, límite al subir, límite al bajar). En despertar "subir" = madrugar más.
    "despertar": (-15, "06:30", "08:00"),
    "ingles": (15, 60, 15),
    "datacamp": (1, 5, 2),
    "versatil": (1, 3, 1),
    "trote": (1, 3, 1),
    "libro": (0, 30, 30),
}

# ════════════════════════════════════════════════════════════
#  Plantilla
# ════════════════════════════════════════════════════════════
# dias: 0 = lunes … 6 = domingo
# tipo: ancla (hora fija) · flexible (busca hueco en sus ventanas) · semanal (N veces en la semana)
#       · lista (sin hora: solo aparece en la verificación nocturna)
# verificar: noche · manana (al día siguiente) · inicio (botón al empezar) · null

PLANTILLA = {
    "version": VERSION_PLANTILLA,
    # Rutina de la mañana (en orden, desde que se levanta). Martes a jueves lleva cicla o trote.
    "manana": ["desayuno", "cicla_trote", "ducha", "biblia"],
    # Jornada laboral (disponibilidad del contrato con GBA)
    "trabajo": {"inicio": "08:00", "fin": {"0": "16:00", "1": "16:00", "2": "16:00", "3": "16:00", "4": "14:00"},
                "bloque_max": 120, "pausa": 10},
    "almuerzo": {"hora": "13:00", "alterna": "12:00", "duracion": 30},
    "actividades": [
        {"clave": "despertar", "titulo": "Despertar", "emoji": "⏰", "tipo": "ancla", "dias": [0, 1, 2, 3, 4, 5, 6],
         "duracion": 5, "objetivo": "Despertar a la hora", "verificar": "inicio", "color": "salud", "esencial": True},
        {"clave": "desayuno", "titulo": "Desayuno", "emoji": "🍳", "tipo": "rutina", "duracion": 20,
         "color": "salud", "esencial": True},
        {"clave": "cicla_trote", "titulo": "Cicla o trote", "emoji": "🚴", "tipo": "rutina", "dias": [1, 2, 3],
         "duracion": 20, "objetivo": "Trote o cicla", "verificar": "noche", "color": "ejercicio",
         "modo": "ejercicio", "minima": "10 min de cicla"},
        {"clave": "ducha", "titulo": "Ducha", "emoji": "🚿", "tipo": "rutina", "duracion": 15, "color": "salud",
         "esencial": True},
        {"clave": "biblia", "titulo": "Biblia y oración", "emoji": "📖", "tipo": "rutina", "duracion": 10,
         "objetivo": "Lectura bíblica / oración", "verificar": "noche", "color": "fe", "esencial": True,
         "minima": "Un versículo y un padrenuestro"},
        {"clave": "trabajo", "titulo": "Bloque de trabajo", "emoji": "💼", "tipo": "trabajo", "color": "sistema",
         "verificar": "noche", "objetivo": None},
        {"clave": "almuerzo_comer", "titulo": "Almuerzo", "emoji": "🍽️", "tipo": "comida", "color": "familia",
         "esencial": True},
        {"clave": "loza", "titulo": "Lavar la loza", "emoji": "🧽", "tipo": "comida", "duracion": 30,
         "objetivo": "Lavar la losa", "verificar": "noche", "color": "hogar"},
        {"clave": "ingles", "titulo": "Inglés", "emoji": "🇬🇧", "tipo": "flexible", "dias": [0, 1, 2, 3, 4, 5, 6],
         "duracion": "nivel:ingles", "objetivo": "Inglés", "verificar": "noche", "color": "estudio", "modo": "estudio",
         "minima": "10 min de inglés", "esencial": True},
        {"clave": "almuerzo", "titulo": "Ayudar a mamá con el almuerzo", "emoji": "🍲", "tipo": "semanal", "veces": 2,
         "dias_pref": [4, 5], "dias_respaldo": [0, 1, 2, 3, 6], "duracion": 90, "antes_del_almuerzo": True,
         "objetivo": "Ayudar con el almuerzo", "verificar": "noche", "color": "familia",
         "minima": "30 min ayudando a picar o servir"},
        {"clave": "gimnasio", "titulo": "Gimnasio", "emoji": "🏋️", "tipo": "semanal", "veces": 3,
         "dias_pref": [0, 2, 4], "dias_respaldo": [1, 3, 5], "duracion": 120, "objetivo": "Gimnasio",
         "verificar": "noche", "color": "ejercicio", "modo": "ejercicio", "hora": "16:15",
         "plan_b": "30 min de trote o rutina en casa", "minima": "30 min de trote o rutina en casa"},
        {"clave": "datacamp", "titulo": "DataCamp", "emoji": "📊", "tipo": "semanal", "veces": "nivel:datacamp",
         "dias_pref": [0, 1, 2, 3, 4, 5], "dias_respaldo": [6], "duracion": 60, "objetivo": "DataCamp",
         "verificar": "noche", "color": "estudio", "modo": "estudio", "minima": "1 ejercicio de DataCamp"},
        {"clave": "versatil", "titulo": "Aprendizaje: {tema}", "emoji": "🧠", "tipo": "semanal",
         "veces": "nivel:versatil", "dias_pref": [5, 6, 3, 1], "dias_respaldo": [0, 2, 4], "duracion": 60,
         "objetivo": "Aprender algo nuevo", "verificar": "noche", "color": "crecimiento", "modo": "estudio",
         "minima": "15 min del tema"},
        {"clave": "aseo_sencillo", "titulo": "Aseo", "emoji": "🧹", "tipo": "ancla", "dias": [2],
         "hora": "18:30", "duracion": 30, "objetivo": "Aseo", "verificar": "noche", "color": "hogar"},
        {"clave": "aseo_general", "titulo": "Aseo general", "emoji": "🧹", "tipo": "ancla", "dias": [5],
         "hora": "08:30", "duracion": 120, "objetivo": "Aseo", "verificar": "noche", "color": "hogar"},
        {"clave": "misa_jueves", "titulo": "Misa (jueves eucarístico)", "emoji": "⛪", "tipo": "ancla", "dias": [3],
         "hora": "19:00", "duracion": 60, "objetivo": "Misa", "verificar": "noche", "color": "fe", "esencial": True},
        {"clave": "misa_domingo", "titulo": "Misa", "emoji": "⛪", "tipo": "ancla", "dias": [6], "hora": "17:00",
         "duracion": 60, "objetivo": "Misa", "verificar": "noche", "color": "fe", "esencial": True},
        {"clave": "sacha", "titulo": "Sacar a Sacha", "emoji": "🐕", "tipo": "ancla", "dias": [6], "hora": "09:30",
         "duracion": 20, "objetivo": "Sacar a Sacha", "verificar": "noche", "color": "hogar"},
        {"clave": "familia", "titulo": "Tiempo en familia", "emoji": "👨‍👩‍👦", "tipo": "lista", "dias": [5, 6],
         "objetivo": "Familia y amigos", "verificar": "noche", "color": "familia"},
        {"clave": "revision", "titulo": "Revisar el horario de mañana", "emoji": "🗓️", "tipo": "ancla",
         "dias": [0, 1, 2, 3, 4, 5, 6], "hora": "20:00", "duracion": 10, "color": "sistema", "esencial": True},
        {"clave": "plan_semanal", "titulo": "Resumen de la semana", "emoji": "📈", "tipo": "ancla",
         "dias": [6], "hora": "20:30", "duracion": 20, "color": "sistema", "esencial": True, "sin_aviso": True},
        {"clave": "verificacion", "titulo": "Cumplimiento del día", "emoji": "✅", "tipo": "ancla",
         "dias": [0, 1, 2, 3, 4, 5, 6], "hora": "21:00", "duracion": 10, "color": "sistema", "esencial": True},
        {"clave": "cama", "titulo": "A la cama: celular fuera y libro", "emoji": "🛏️", "tipo": "ancla",
         "dias": [0, 1, 2, 3, 4, 5, 6], "hora": "21:30", "duracion": "nivel:libro", "objetivo": "Leer un libro",
         "verificar": "manana", "color": "salud", "esencial": True, "minima": "Aunque sea una página"},
    ],
    # Despertar por tipo de día
    "despertar": {"laboral": "06:30", "vacaciones": "07:00", "sabado": "07:30", "festivo": "07:30",
                  "domingo": "08:30", "descanso": "08:30", "libre": "07:00"},
}

PERIODOS_TIPOS = {"vacaciones": "Sin trabajo: se mantienen los objetivos (gimnasio también en la mañana)",
                  "descanso": "Solo lo esencial (despertar, Biblia, inglés mínimo, misa, libro)"}


def plantilla() -> dict:
    if not ARCHIVO_PLANTILLA.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        ARCHIVO_PLANTILLA.write_text(json.dumps(PLANTILLA, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        p = json.loads(ARCHIVO_PLANTILLA.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"⚠️ plantilla_horario.json tiene un error de formato: {e}. Uso la plantilla de fábrica.")
        return PLANTILLA
    if p.get("version", 1) < VERSION_PLANTILLA:
        # v3: día completo (rutina de mañana, bloques de trabajo, almuerzo 1 p. m., huecos). Se reemplaza entera.
        ARCHIVO_PLANTILLA.write_text(json.dumps(PLANTILLA, ensure_ascii=False, indent=2), encoding="utf-8")
        print("🗓️ plantilla_horario.json actualizada a la versión 3 (día completo)")
        return PLANTILLA
    return p


MINIMOS_NIVEL = {"datacamp": 4, "versatil": 3}          # más estudio (pedido del señor, nov 2026)


def niveles() -> dict:
    n = {**NIVELES_INICIALES, **(pdb.ajuste("niveles") or {})}
    for k, v in MINIMOS_NIVEL.items():
        n[k] = max(int(n.get(k, v)), v)
    return n


def tema_aprendizaje() -> str:
    return pdb.ajuste("tema_aprendizaje") or "ajedrez"


# ════════════════════════════════════════════════════════════
#  Instalación: columnas nuevas y objetivos
# ════════════════════════════════════════════════════════════

OBJETIVOS_NUEVOS = [
    ("Despertar a la hora", "veces", 5, "0123456", "salud", ["me levante", "despertar", "madrugue"]),
    ("Ayudar con el almuerzo", "veces", 2, "0123456", "familia",
     ["almuerzo", "ayude a mi mama", "ayude con el almuerzo", "cocine con mi mama"]),
    ("Aprender algo nuevo", "horas", 3, "0123456", "crecimiento",
     ["aprendizaje", "aprender", "ajedrez", "finanzas", "estudie ajedrez"]),
]


def init():
    for col, tipo in [("clave", "TEXT"), ("tipo", "TEXT"), ("evento_id", "TEXT"), ("verificado", "TEXT DEFAULT ''"),
                      ("preaviso", "INTEGER DEFAULT 0"), ("emoji", "TEXT DEFAULT ''"), ("minima", "TEXT DEFAULT ''"),
                      ("color", "TEXT DEFAULT ''"), ("origen", "TEXT DEFAULT ''"), ("hora_real", "TEXT"),
                      ("fijo", "INTEGER DEFAULT 0"), ("verificar", "TEXT"), ("nota", "TEXT DEFAULT ''")]:
        try:
            pdb.ejecutar(f"ALTER TABLE bloques_dia ADD COLUMN {col} {tipo}")
        except Exception:
            pass                                     # ya existe
    if pdb.ajuste("horario_v3_migrado") != 1:
        _migrar_v3()
        pdb.guardar_ajuste("horario_v3_migrado", 1)
    if pdb.ajuste("planificador_migrado") != 1:
        _migrar_objetivos()
        # El bloque fijo de inglés de la Fase 6.5 ahora lo maneja el planificador
        pdb.ejecutar("UPDATE bloques SET activo = 0 WHERE titulo = 'Inglés' AND hora = '08:00'")
        pdb.guardar_ajuste("planificador_migrado", 1)


def _migrar_v3():
    """Horario v3: «Trotar» pasa a «Trote o cicla» (martes a jueves) y se aseguran los objetivos semanales."""
    trote = pdb.fila("SELECT id FROM objetivos WHERE nombre IN ('Trotar', 'Trote') AND activo = 1")
    if trote and not pdb.fila("SELECT id FROM objetivos WHERE nombre = 'Trote o cicla'"):
        obj.editar(trote["id"], nombre="Trote o cicla", meta=3,
                   frases=["trote", "trotar", "fui a trotar", "cicla", "hice cicla", "bicicleta", "bici"])
    for nombre, tipo, meta, cat, frases in [
            ("Trote o cicla", "veces", 3, "ejercicio", ["trote", "trotar", "cicla", "bicicleta"]),
            ("Gimnasio", "veces", 3, "ejercicio", ["gym", "gimnasio", "fui al gym"]),
            ("DataCamp", "horas", 4, "estudio", ["datacamp", "data camp"]),
            ("Aseo", "veces", 2, "hogar", ["aseo", "limpie", "hice aseo"])]:
        if not pdb.fila("SELECT id FROM objetivos WHERE nombre = ?", (nombre,)):
            obj.crear(nombre, tipo, meta, list(range(7)), cat, frases)
    print("🗓️ Horario v3: objetivos semanales listos (trote o cicla, gimnasio, DataCamp, aseo)")


def _migrar_objetivos():
    for nombre, tipo, meta, dias, cat, frases in OBJETIVOS_NUEVOS:
        if not pdb.fila("SELECT id FROM objetivos WHERE nombre = ?", (nombre,)):
            obj.crear(nombre, tipo, meta, [int(d) for d in dias], cat, frases)
    cambios = {"Leer un libro (30 min)": {"nombre": "Leer un libro", "tipo": "diario", "meta": 30},
               "Ajedrez (30 min)": {"activo": False},                 # ahora es parte de «Aprender algo nuevo»
               "Lavar la losa": {"meta": 4},
               "Aseo": {"meta": 2},
               "Inglés": {"meta": 30}}
    for nombre, campos in cambios.items():
        o = pdb.fila("SELECT id FROM objetivos WHERE nombre = ?", (nombre,))
        if o:
            obj.editar(o["id"], **campos)
    print("🎯 Objetivos del horario listos (almuerzo, aprendizaje, despertar, libro diario)")


# ════════════════════════════════════════════════════════════
#  Tipo de día: laboral, fin de semana, festivo, vacaciones, descanso
# ════════════════════════════════════════════════════════════

def periodos() -> list[dict]:
    return pdb.ajuste("periodos") or []


def agregar_periodo(desde: date, hasta: date, tipo: str, nota: str = "") -> str:
    if tipo not in PERIODOS_TIPOS:
        return f"Tipo inválido. Use: {', '.join(PERIODOS_TIPOS)}."
    ps = [p for p in periodos() if not (p["desde"] == desde.isoformat() and p["hasta"] == hasta.isoformat())]
    ps.append({"desde": desde.isoformat(), "hasta": hasta.isoformat(), "tipo": tipo, "nota": nota})
    pdb.guardar_ajuste("periodos", sorted(ps, key=lambda p: p["desde"]))
    return (f"🏖️ Anotado: {tipo} del {desde:%d/%m} al {hasta:%d/%m}. {PERIODOS_TIPOS[tipo]}. "
            "Lo tendré en cuenta al armar esas semanas.")


def quitar_periodo(desde: date) -> bool:
    ps = periodos()
    nuevos = [p for p in ps if p["desde"] != desde.isoformat()]
    pdb.guardar_ajuste("periodos", nuevos)
    return len(nuevos) != len(ps)


def _festivo(d: date) -> str | None:
    try:
        import holidays
        return holidays.country_holidays("CO", years=d.year).get(d)
    except Exception:
        return None


def _fin_contrato() -> date | None:
    try:
        from .cuentas_cobro import config
        return date.fromisoformat(config()["contrato"]["fin"])
    except Exception:
        return None


def tipo_dia(d: date) -> str:
    dentro = [p for p in periodos() if p["desde"] <= d.isoformat() <= p["hasta"]]
    if dentro:                       # si se cruzan (descanso dentro de vacaciones) gana el más corto
        return min(dentro, key=lambda p: (date.fromisoformat(p["hasta"]) - date.fromisoformat(p["desde"])).days)["tipo"]
    if _festivo(d):
        return "festivo"
    if d.weekday() >= 5:
        return {5: "sabado", 6: "domingo"}[d.weekday()]
    if pdb.ajuste(f"sin_trabajo:{d.isoformat()}"):
        return "libre"               # «mañana no trabajo» (permiso, cumpleaños…)
    fin = _fin_contrato()
    if fin and d > fin:
        return "vacaciones"          # terminó el contrato con GBA y no hay uno nuevo
    return "laboral"


def _es_finde(td: str) -> bool:
    return td in ("sabado", "domingo", "festivo", "descanso")


def _sin_trabajo(td: str) -> bool:
    return td != "laboral"


# ════════════════════════════════════════════════════════════
#  Utilidades de tiempo (minutos desde medianoche)
# ════════════════════════════════════════════════════════════

def _m(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _hhmm(minutos: int) -> str:
    return f"{minutos // 60:02d}:{minutos % 60:02d}"


def _libre(ocupado: list[tuple[int, int]], ini: int, fin: int) -> bool:
    return all(fin <= a or ini >= b for a, b in ocupado)


def _hora_despertar(d: date, td: str) -> int:
    tabla = plantilla().get("despertar") or PLANTILLA["despertar"]
    return _m(tabla.get(td, tabla["laboral"]))


def h12(hhmm: str | int | None) -> str:
    """«13:30» → «1:30 p. m.» · «12:00» → «12:00 m.» · «07:05» → «7:05 a. m.»"""
    if hhmm is None or hhmm == "":
        return ""
    m = hhmm if isinstance(hhmm, int) else _m(hhmm)
    h, mi = divmod(m % (24 * 60), 60)
    if h == 12 and mi == 0:
        return "12:00 m."
    sufijo = "a. m." if h < 12 else "p. m."
    return f"{(h % 12) or 12}:{mi:02d} {sufijo}"


def _valor(v, d: date, td: str):
    if isinstance(v, str) and v.startswith("nivel:"):
        return niveles()[v.split(":", 1)[1]]
    return v


# ════════════════════════════════════════════════════════════
#  Armar la semana
# ════════════════════════════════════════════════════════════

def lunes_de(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _ocupado_trabajo(desde: date, hasta: date) -> dict[str, list[tuple[int, int]]]:
    """{fecha: [(ini, fin) en minutos]} desde Google Calendar (vacío si no hay conexión)."""
    from . import gcal
    res: dict[str, list[tuple[int, int]]] = {}
    try:
        ini = datetime.combine(desde, dtime(0, 0), tzinfo=pdb.TZ)
        fin = datetime.combine(hasta + timedelta(days=1), dtime(0, 0), tzinfo=pdb.TZ)
        for a, b in gcal.ocupado(ini, fin):
            dia = a.date()
            while dia <= b.date():
                ia = a if a.date() == dia else datetime.combine(dia, dtime(0, 0), tzinfo=pdb.TZ)
                fb = b if b.date() == dia else datetime.combine(dia, dtime(23, 59), tzinfo=pdb.TZ)
                res.setdefault(dia.isoformat(), []).append((ia.hour * 60 + ia.minute, fb.hour * 60 + fb.minute))
                dia += timedelta(days=1)
    except Exception as e:
        print(f"⚠️ Calendario del trabajo no disponible: {e}")
    return res


def _hueco(ocupado, ventanas, duracion, preferida=None, desde_min=0, reuniones=None) -> int | None:
    """Primer inicio libre. Las reuniones llevan un colchón de 10 min antes y después; los bloques propios no."""
    bloqueado = list(ocupado) + [(x - COLCHON, y + COLCHON) for x, y in (reuniones or [])]
    candidatos = []
    if preferida is not None and any(_m(a) <= preferida and preferida + duracion <= _m(b) for a, b in ventanas):
        candidatos.append(preferida)
    for a, b in ventanas:
        t = _m(a)
        while t + duracion <= _m(b):
            candidatos.append(t)
            t += PASO
    for t in candidatos:
        if t >= desde_min and _libre(bloqueado, t, t + duracion):
            return t
    return None


HUECO_ESTUDIO_MIN = 60          # hueco ≥ 60 min fuera del trabajo → espacio para estudiar
HUECO_DESCANSO_MIN = 30         # 30–59 min → descanso (o estudio corto)
ESTUDIO_EXTRA_MAX = 120         # máximo de estudio «extra» (huecos) por día
VACACIONES_EXTRA = {"datacamp": 2, "versatil": 2}
FIN_DEL_DIA = "19:30"           # desde las 7:30 p. m. es descanso (luego revisión, cumplimiento, cama)


def _hechos_antes(clave: str, desde: date) -> int:
    """Veces que ya se hizo/planeó esa actividad esta semana antes de `desde` (para no pasarse de la meta)."""
    lunes = lunes_de(desde)
    if desde <= lunes:
        return 0
    f = pdb.fila("SELECT COUNT(*) AS n FROM bloques_dia WHERE clave = ? AND fecha >= ? AND fecha < ? "
                 "AND estado NOT IN ('omitido', 'reemplazado')", (clave, lunes.isoformat(), desde.isoformat()))
    return (f or {}).get("n", 0)


def _fijos(desde: date, hasta: date) -> dict[str, list[dict]]:
    """Lo que el señor agregó o ajustó a mano (no se toca al replanear)."""
    res: dict[str, list[dict]] = {}
    for f in pdb.filas("SELECT * FROM bloques_dia WHERE fecha BETWEEN ? AND ? AND (origen = 'extra' OR "
                       "COALESCE(fijo, 0) = 1) AND estado NOT IN ('omitido', 'reemplazado')",
                       (desde.isoformat(), hasta.isoformat())):
        res.setdefault(f["fecha"], []).append(f)
    return res


def _libres(ocupado: list[tuple[int, int]], ini: int, fin: int) -> list[tuple[int, int]]:
    """Tramos libres dentro de [ini, fin)."""
    tramos, t = [], ini
    for a, b in sorted(ocupado):
        if b <= t or a >= fin:
            continue
        if a > t:
            tramos.append((t, min(a, fin)))
        t = max(t, b)
    if t < fin:
        tramos.append((t, fin))
    return tramos


def planear(desde: date, hasta: date, ocupado_trabajo: dict | None = None) -> list[dict]:
    """Plan día por día, desde que se levanta hasta que se acuesta. Determinista: misma entrada → mismo plan.

    Orden: rutina de la mañana → anclas → almuerzo y loza → ayudar con el almuerzo → bloques de trabajo
    (con las reuniones de GBA adentro) → semanales (gimnasio, DataCamp, aprendizaje) → inglés → huecos."""
    P = plantilla()
    acts = {a["clave"]: a for a in P["actividades"]}
    trabajo_cfg = P.get("trabajo") or PLANTILLA["trabajo"]
    almuerzo_cfg = P.get("almuerzo") or PLANTILLA["almuerzo"]
    trabajo = ocupado_trabajo if ocupado_trabajo is not None else _ocupado_trabajo(desde, hasta)
    tema = tema_aprendizaje()
    dias = [desde + timedelta(days=i) for i in range((hasta - desde).days + 1)]
    tipos = {d: tipo_dia(d) for d in dias}
    fijos = _fijos(desde, hasta)
    ocupado = {d: [(_m(f["hora"]), _m(f["hora"]) + f["duracion"]) for f in fijos.get(d.isoformat(), [])
                   if f.get("tipo") not in ("lista", "reunion", "hueco")] for d in dias}
    reuniones = {d: sorted(tuple(x) for x in trabajo.get(d.isoformat(), [])) for d in dias}
    fin_manana: dict[date, int] = {}
    almuerzo_ini: dict[date, int] = {}
    fin_lectura: dict[date, int] = {}
    plan: list[dict] = []

    def ya_fijo(d: date, clave: str) -> bool:
        return any(f["clave"] == clave for f in fijos.get(d.isoformat(), []))

    def poner(a: dict, d: date, ini: int, dur: int, nota: str = "", titulo: str | None = None,
              verificar: str | None = "auto", ocupa: bool = True):
        plan.append({"fecha": d.isoformat(), "clave": a["clave"], "titulo": (titulo or a["titulo"]).replace("{tema}", tema),
                     "emoji": a.get("emoji", ""), "hora": _hhmm(ini), "duracion": dur, "tipo": a["tipo"],
                     "objetivo": a.get("objetivo"),
                     "verificar": a.get("verificar") if verificar == "auto" else verificar,
                     "modo": a.get("modo"), "color": a.get("color", ""), "minima": a.get("minima", ""), "nota": nota})
        if ocupa and a["tipo"] not in ("lista", "reunion", "hueco") and dur:
            ocupado[d].append((ini, ini + dur))

    def aplica(a: dict, d: date) -> bool:
        td = tipos[d]
        if td == "descanso" and not a.get("esencial"):
            return False
        return not ya_fijo(d, a["clave"])

    def hueco(d, ventanas, dur, pref=None, desde_min=0, con_reuniones=True):
        return _hueco(ocupado[d], ventanas, dur, pref, desde_min, reuniones=reuniones[d] if con_reuniones else [])

    def fin_trabajo(d: date) -> int:
        return _m(trabajo_cfg["fin"].get(str(d.weekday()), "16:00")) if tipos[d] == "laboral" else 0

    # 1) Despertar y rutina de la mañana · anclas · almuerzo y loza
    for d in dias:
        td = tipos[d]
        t = _hora_despertar(d, td)
        if aplica(acts["despertar"], d):
            poner(acts["despertar"], d, t, 5, ocupa=False)
        for clave in P.get("manana", PLANTILLA["manana"]):
            a = acts.get(clave)
            if not a or not aplica(a, d):
                continue
            if clave == "cicla_trote" and (d.weekday() not in a.get("dias", []) or td not in ("laboral", "vacaciones", "libre")):
                continue
            dur = int(_valor(a["duracion"], d, td))
            poner(a, d, t, dur)
            t += dur
        fin_manana[d] = t
        for a in P["actividades"]:
            if a["tipo"] in ("ancla", "lista") and a["clave"] != "despertar" and d.weekday() in a.get("dias", []) \
                    and aplica(a, d):
                if a["clave"] == "aseo_general":
                    continue                       # va abajo: flexible dentro de su ventana
                if a["clave"] == "aseo_sencillo" and ventanas_para("aseo_general", d):
                    continue                       # ese día toca el aseo general
                if a["tipo"] == "lista":
                    poner(a, d, 0, 0)
                else:
                    poner(a, d, _m(a["hora"]), int(_valor(a["duracion"], d, td)))
        # Almuerzo a la 1 p. m. (a las 12 m. si hay reunión de GBA a la 1)
        dur_alm = int(almuerzo_cfg["duracion"])
        ini = _m(almuerzo_cfg["hora"])
        if any(not _libre([r], ini, ini + dur_alm) for r in reuniones[d]):
            ini = _m(almuerzo_cfg["alterna"])
        almuerzo_ini[d] = ini
        if aplica(acts["almuerzo_comer"], d):
            poner(acts["almuerzo_comer"], d, ini, dur_alm)
        fin_comida = ini + dur_alm
        if aplica(acts["loza"], d):
            poner(acts["loza"], d, ini + dur_alm, int(acts["loza"]["duracion"]))
            fin_comida += int(acts["loza"]["duracion"])
        # Lectura de 30 min justo después del almuerzo (rutina para volver a la labor). Rota el libro por día.
        if td != "descanso" and not ya_fijo(d, "lectura"):
            tema_l, emo_l = tema_lectura(d)
            # justo después; si hay una reunión de GBA, apenas termine (dentro de las 2 h siguientes)
            t_l = hueco(d, [[_hhmm(fin_comida), _hhmm(fin_comida + 150)]], LECTURA_MIN, fin_comida, fin_comida)
            if t_l is not None:
                poner({**LECTURA, "emoji": emo_l}, d, t_l, LECTURA_MIN,
                      titulo="Lectura libre" if tema_l == "libre" else f"Lectura: {tema_l}")
                if t_l == fin_comida:
                    fin_comida += LECTURA_MIN
        fin_lectura[d] = fin_comida
        # Fase ESTUDIO: recall de ayer (15 min antes de la primera franja) y cierre semanal del viernes a las 2 p. m.
        if td == "laboral":
            ini_t = _m(trabajo_cfg["inicio"])
            r_ini = max(fin_manana[d], ini_t - RECALL_MIN)
            if r_ini + RECALL_MIN <= ini_t:
                poner(RECALL, d, r_ini, RECALL_MIN)
        if d.weekday() == 4 and td not in ("descanso",):
            t_c = hueco(d, [["14:00", "17:30"]], 90, max(_m("14:00"), fin_lectura[d]), max(_m("14:00"), fin_lectura[d]))
            if t_c is not None:
                poner(CIERRE_ESTUDIO, d, t_c, 90)
        # Aseo general: sábado de 8:00 a. m. a 1:00 p. m. (y el miércoles si no trabaja), apenas termine la rutina
        ag = acts.get("aseo_general")
        if ag and aplica(ag, d) and (v := ventanas_para("aseo_general", d)):
            dur = int(_valor(ag["duracion"], d, td))
            t = _hueco(ocupado[d], v, dur, max(_m(v[0][0]), fin_manana[d]), fin_manana[d])
            if t is not None:
                poner(ag, d, t, dur)

    def semanal(a: dict, ventanas_de, preferida_de=None):
        """Reparte una actividad semanal en sus días preferidos (y de respaldo) sin pasarse de la meta."""
        veces = int(_valor(a["veces"], dias[0], tipos[dias[0]]))
        if any(tipos[d] in ("vacaciones", "libre") for d in dias):
            veces += VACACIONES_EXTRA.get(a["clave"], 0)
        veces -= _hechos_antes(a["clave"], dias[0])
        veces -= sum(1 for d in dias if ya_fijo(d, a["clave"]))
        veces -= sum(1 for p in plan if p["clave"] == a["clave"] and p.get("fecha"))   # p. ej. gimnasio temprano
        pref, resp = a.get("dias_pref", []), a.get("dias_respaldo", [])
        orden = sorted([d for d in dias if d.weekday() in pref], key=lambda d: pref.index(d.weekday()))
        orden += sorted([d for d in dias if d.weekday() in resp], key=lambda d: resp.index(d.weekday()))
        puestos = 0
        for d in orden:
            if puestos >= veces:
                break
            if not aplica(a, d) or any(p["fecha"] == d.isoformat() and p["clave"] == a["clave"] for p in plan):
                continue
            dur = int(_valor(a["duracion"], d, tipos[d]))
            pref_t = preferida_de(d) if preferida_de else None
            t = hueco(d, ventanas_de(d), dur, pref_t, fin_manana[d])
            if t is not None:
                poner(a, d, t, dur)
                puestos += 1
        if puestos < veces:
            plan.append({"fecha": None, "clave": a["clave"], "faltan": veces - puestos,
                         "titulo": a["titulo"].replace("{tema}", tema)})

    # 2) Ayudar a mamá con el almuerzo: la hora y media antes de almorzar (reemplaza trabajo esa mañana)
    a = acts["almuerzo"]
    semanal(a, lambda d: ventanas_para("almuerzo", d),
            lambda d: min(_m("12:30"), almuerzo_ini[d]) - int(a["duracion"]))

    # 3) Gimnasio temprano (vacaciones, día libre o si el señor lo aceptó en la revisión de la noche)
    g = acts["gimnasio"]

    def gym_ventanas(d):
        return ventanas_para("gimnasio", d)

    def gym_pref(d):
        td = tipos[d]
        if td != "laboral" or pdb.ajuste(f"gym_manana:{d.isoformat()}"):
            return max(_m("08:00"), fin_manana[d])
        return _m(g.get("hora", "16:15"))

    # 4) Bloques de trabajo: la jornada menos lo personal y menos las reuniones (un bloque nunca empieza ni
    #    sigue durante una reunión: termina cuando ella empieza y el siguiente arranca cuando ella termina)
    gym_temprano = [d for d in dias if tipos[d] == "laboral" and pdb.ajuste(f"gym_manana:{d.isoformat()}")]
    for d in gym_temprano:                       # el gimnasio de la mañana va antes que el trabajo
        if aplica(g, d):
            t = hueco(d, [["08:00", "12:00"]], g["duracion"], max(_m("08:00"), fin_manana[d]), fin_manana[d])
            if t is not None:
                poner(g, d, t, g["duracion"], nota="Gimnasio temprano (aceptado en la revisión)")
    tw = acts["trabajo"]
    for d in dias:
        if tipos[d] != "laboral":
            continue
        quitar = pdb.ajuste(f"trabajo_quitar:{d.isoformat()}") or ""
        ini, fin = max(_m(trabajo_cfg["inicio"]), fin_manana[d]), fin_trabajo(d)
        tramos = _libres(sorted(list(ocupado[d]) + [tuple(r) for r in reuniones[d]]), ini, fin)
        if quitar == "manana":
            tramos = [x for x in tramos if x[0] >= almuerzo_ini[d]]
        elif quitar == "tarde":
            tramos = [x for x in tramos if x[1] <= almuerzo_ini[d]]
        elif quitar == "todo":
            tramos = []
        primero = True
        for a_, b_ in tramos:
            t = a_
            while b_ - t >= 20:
                dur = min(FRANJA_MIN, b_ - t)            # franjas de 1 h 15 min (Fase ESTUDIO)
                if 0 < (b_ - t) - dur < 30:          # no dejar un pedacito suelto al final
                    dur = b_ - t
                despues = next((r for r in reuniones[d] if r[0] == t + dur), None)
                nota = f"Sigue reunión a las {h12(despues[0])}" if despues else ""
                poner(tw, d, t, dur, nota=nota, verificar="noche" if primero else None, titulo="Trabajo")
                primero = False
                t += dur + FRANJA_PAUSA
        for x, y in reuniones[d]:
            poner({"clave": "reunion", "titulo": "Reunión GBA", "emoji": "📞", "tipo": "reunion", "color": "sistema"},
                  d, x, y - x, ocupa=False)

    # 5) Semanales fuera del trabajo
    semanal(g, gym_ventanas, gym_pref)

    for clave in ("datacamp", "versatil"):
        semanal(acts[clave], lambda d, c=clave: ventanas_para(c, d))

    # 5b) Guitarra y piano: sábado y domingo en la tarde, 30 min de cada uno (nunca dos seguidos del mismo)
    for d in dias:
        if d.weekday() not in MUSICA_ORDEN or tipos[d] == "descanso":
            continue
        for clave in MUSICA_ORDEN[d.weekday()]:
            a = MUSICA[clave]
            if ya_fijo(d, clave):
                continue
            t = hueco(d, ventanas_para(clave, d), MUSICA_MIN, None, fin_manana[d])
            if t is not None:
                poner(a, d, t, MUSICA_MIN)

    # 6) Inglés: en la mañana después de la Biblia; si no alcanza, después del trabajo
    ing = acts["ingles"]
    for d in dias:
        if d.weekday() not in ing.get("dias", []) or not aplica(ing, d):
            continue
        td = tipos[d]
        dur = 10 if td == "descanso" else int(_valor(ing["duracion"], d, td))
        t, dur_real = None, dur
        if td == "laboral":
            limite = max(_m(trabajo_cfg["inicio"]), fin_manana[d])
            libre = [x for x in _libres(ocupado[d], fin_manana[d], limite) if x[0] == fin_manana[d]]
            if libre and libre[0][1] - libre[0][0] >= 20:
                t, dur_real = libre[0][0], min(dur, libre[0][1] - libre[0][0])
            if t is None:
                t = hueco(d, ventanas_para("ingles", d)[-1:], dur, None, fin_manana[d])
        else:                                       # fin de semana: en la tarde · día libre: mañana o tarde
            t = hueco(d, ventanas_para("ingles", d), dur, None, fin_manana[d])
        if t is not None:
            poner(ing, d, t, dur_real)

    # 7) Huecos: descanso o estudio (no se llenan todos)
    for d in dias:
        td = tipos[d]
        extra = 0
        for x, y in _libres(ocupado[d] + [(a_ - COLCHON, b_ + COLCHON) for a_, b_ in reuniones[d]],
                            fin_manana[d], _m(FIN_DEL_DIA)):
            largo = y - x
            umbral = 120 if td in ("sabado", "domingo", "festivo", "descanso") else HUECO_ESTUDIO_MIN
            finde = _es_finde(td)
            if (largo >= umbral and extra < ESTUDIO_EXTRA_MAX and td != "domingo"
                    and (not finde or x >= _m("14:00"))):
                dur = min(largo - 10, 90, ESTUDIO_EXTRA_MAX - extra)
                titulo_h = (f"Tiempo libre: descanso o algo de {tema}" if finde
                            else f"Espacio libre: estudio (DataCamp o {tema}) o descanso")
                poner({"clave": "hueco_estudio", "titulo": titulo_h,
                       "emoji": "📚", "tipo": "hueco", "color": "crecimiento"}, d, x, dur, verificar=None)
                extra += dur
            elif largo >= HUECO_DESCANSO_MIN:
                poner({"clave": "hueco_descanso", "emoji": "☕", "tipo": "hueco",
                       "titulo": "Descanso y desconexión" if td == "domingo" else "Descanso",
                       "color": "salud"}, d, x, min(largo, 60), verificar=None)

    # 8) Noche (7:30 a 9:30 p. m.): descanso y desconexión entre la revisión, el cumplimiento y la cama
    for d in dias:
        for x, y in _libres(ocupado[d], _m(DESCANSO), _m(NOCHE_HASTA)):
            if y - x >= 10:
                poner(DESCANSO_NOCHE, d, x, y - x, verificar=None)

    return sorted(plan, key=lambda p: (p["fecha"] or "9999", p["hora"] if p.get("hora") else "99:99"))


def _objetivo_id(nombre: str | None) -> int | None:
    if not nombre:
        return None
    o = pdb.fila("SELECT id FROM objetivos WHERE nombre = ? AND activo = 1", (nombre,))
    return o["id"] if o else None


def guardar(plan: list[dict], desde: date, hasta: date) -> dict:
    """Reemplaza lo planeado (pendiente) de esas fechas. Lo ya hecho o verificado se conserva."""
    viejos = pdb.filas("SELECT * FROM bloques_dia WHERE origen = 'plan' AND fecha BETWEEN ? AND ? "
                       "AND estado IN ('pendiente', 'pospuesto', 'reprogramado') AND COALESCE(verificado, '') = '' "
                       "AND COALESCE(fijo, 0) = 0", (desde.isoformat(), hasta.isoformat()))
    ahora = pdb.ahora()
    viejos = [v for v in viejos if not (v["fecha"] == ahora.date().isoformat() and v["hora"] <= ahora.strftime("%H:%M"))]
    eventos_borrar = [v["evento_id"] for v in viejos if v.get("evento_id")]
    for v in viejos:
        pdb.ejecutar("DELETE FROM bloques_dia WHERE id = ?", (v["id"],))
    conservados = {(r["fecha"], r["clave"], r["hora"]) for r in pdb.filas(
        "SELECT fecha, clave, hora FROM bloques_dia WHERE origen = 'plan' AND fecha BETWEEN ? AND ?",
        (desde.isoformat(), hasta.isoformat()))}
    nuevos, faltantes = [], []
    for p in plan:
        if not p.get("fecha"):
            faltantes.append(p)
            continue
        if (p["fecha"], p["clave"], p["hora"]) in conservados:
            continue
        if p["fecha"] == ahora.date().isoformat() and p["hora"] < ahora.strftime("%H:%M") and p["tipo"] != "lista":
            continue                                     # no se planea en el pasado
        bid = pdb.ejecutar(
            "INSERT INTO bloques_dia (bloque_id, fecha, titulo, objetivo_id, hora, hora_plan, duracion, modo, "
            "clave, tipo, emoji, minima, color, origen, verificado, verificar, nota) "
            "VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?,?, 'plan', '', ?, ?)",
            (p["fecha"], p["titulo"], _objetivo_id(p.get("objetivo")), p["hora"], p["hora"], p["duracion"],
             p.get("modo"), p["clave"], p["tipo"], p.get("emoji", ""), p.get("minima", ""), p.get("color", ""),
             p.get("verificar"), p.get("nota", "")))
        nuevos.append(bid)
    try:                                   # Fase ESTUDIO: cada franja queda de trabajo o de estudio (con su contenido)
        from . import estudio_franjas
        nuevos += [i for i in estudio_franjas.asignar_rango(max(desde, ahora.date()), hasta) if i not in nuevos]
    except Exception as e:
        print(f"⚠️ No pude repartir las franjas de estudio: {e!r}")
    return {"nuevos": nuevos, "faltantes": faltantes, "eventos_borrar": eventos_borrar}


import threading as _threading
_LOCK_CALENDARIO = _threading.Lock()


async def sincronizar_eventos(ids: list[int] | None = None, borrar: list[str] | None = None):
    """Escribe en Google Calendar los bloques indicados (en segundo plano)."""
    from . import gcal

    def _hacer() -> int:
        with _LOCK_CALENDARIO:              # una escritura a la vez: dos a la vez creaban eventos duplicados
            return _escribir()

    def _escribir() -> int:
        n, errores = 0, []
        for e in borrar or []:
            try:
                gcal.borrar_evento(e)
            except Exception:
                pass
        for bid in ids or []:
            bd = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bid,))
            if not bd or not _sincronizable(bd):
                continue
            try:
                eid = gcal.guardar_evento(bd)
            except Exception as e:                    # uno que falle no frena los demás
                errores.append(e)
                continue
            pdb.ejecutar("UPDATE bloques_dia SET evento_id = ? WHERE id = ?", (eid, bid))
            n += 1
        if errores and not n:
            raise errores[0]                          # se registra abajo (una vez)
        return n
    try:
        n = await asyncio.to_thread(_hacer)
        if n:
            pdb.guardar_ajuste("gcal_error", None)
        return n
    except Exception as e:
        motivo = gcal.ultimo_error or str(e)
        pdb.guardar_ajuste("gcal_error", {"cuando": pdb.ahora().isoformat(timespec="minutes"), "motivo": motivo[:300]})
        print(f"❌ Google Calendar: no pude escribir el horario ({motivo[:200]})")
        return -1


def estado_calendario(fecha: date | None = None) -> str:
    """Diagnóstico: ¿el horario de hoy está en Google Calendar? ¿en qué calendario? ¿qué falla?"""
    from . import gcal
    fecha = fecha or pdb.hoy()
    filas = [f for f in pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND origen IN ('plan', 'extra') AND "
                                  "estado NOT IN ('omitido', 'reemplazado')", (fecha.isoformat(),)) if _sincronizable(f)]
    con = sum(1 for f in filas if f.get("evento_id"))
    lineas = [f"🗓️ Google Calendar · {fecha.isoformat()}: {con} de {len(filas)} bloques guardados."]
    try:
        cid = gcal.calendario_jarvis()
        lineas.append("📒 Calendario: «Jarvis» (aparte). En la app de Google Calendar active «Jarvis» en la lista de "
                      "calendarios para verlo." if cid != "primary" else "📒 Calendario: el principal (con «◆»).")
        cuenta = gcal.info().get("cuenta")
        if cuenta:
            lineas.append(f"👤 Cuenta: {cuenta}")
    except Exception as e:
        lineas.append(f"❌ No me puedo conectar a Google: {gcal.ultimo_error or e}")
    err = pdb.ajuste("gcal_error")
    if err:
        lineas.append(f"⚠️ Último error ({err['cuando'][11:16]}): {err['motivo']}")
    return "\n".join(lineas)


async def sincronizar_hoy() -> str:
    """«Sincroniza el calendario»: escribe ya todo lo de hoy (y mañana, si ya se guardó)."""
    hoy = pdb.hoy()
    ids = [f["id"] for f in pdb.filas("SELECT id FROM bloques_dia WHERE fecha = ? AND origen IN ('plan', 'extra') "
                                      "AND estado NOT IN ('omitido', 'reemplazado')", (hoy.isoformat(),))]
    n = await sincronizar_eventos(ids)
    if n is not None and n < 0:
        return estado_calendario(hoy)
    return f"✅ Listo, señor: escribí {n} bloques de hoy en Google Calendar.\n" + estado_calendario(hoy)


def _sincronizable(bd: dict) -> bool:
    if bd.get("estado") in ("omitido", "reemplazado") and not bd.get("verificado"):
        return False                     # lo cancelado no se escribe (no quedan eventos «fantasma» encimados)
    return bd.get("tipo") not in ("lista", "reunion") and bd.get("clave") not in ("hueco_descanso", "revision",
                                                                                   "verificacion", "plan_semanal")


def _toca_calendario(bid: int) -> bool:
    bd = pdb.fila("SELECT fecha FROM bloques_dia WHERE id = ?", (bid,))
    if not bd:
        return False
    return bd["fecha"] <= pdb.hoy().isoformat() or bool(pdb.ajuste(f"cal_guardado:{bd['fecha']}"))


async def sincronizar_dia(fecha: date):
    """Escribe en Google Calendar todo el día (lo hace a las 10 p. m. con el día siguiente)."""
    ids = [f["id"] for f in pdb.filas("SELECT id FROM bloques_dia WHERE fecha = ? AND origen IN ('plan', 'extra') "
                                      "AND estado NOT IN ('omitido', 'reemplazado')", (fecha.isoformat(),))]
    pdb.guardar_ajuste(f"cal_guardado:{fecha.isoformat()}", True)
    return await sincronizar_eventos(ids)


async def armar_semana(desde: date | None = None, avisar: bool = True) -> str:
    """Arma (o rehace) desde `desde` hasta el domingo de esa semana."""
    hoy = pdb.hoy()
    desde = desde or hoy
    hasta = lunes_de(desde) + timedelta(days=6)
    trabajo = await asyncio.to_thread(_ocupado_trabajo, desde, hasta)
    plan = planear(desde, hasta, trabajo)
    r = guardar(plan, desde, hasta)
    pdb.guardar_ajuste(f"ocupado:{hoy.isoformat()}", trabajo.get(hoy.isoformat(), []))
    # Al calendario solo va lo de hoy y lo de días ya «guardados» (a las 10 p. m. se guarda el de mañana)
    a_sincronizar = [bid for bid in r["nuevos"] if _toca_calendario(bid)]
    asyncio.create_task(sincronizar_eventos(a_sincronizar, r["eventos_borrar"]))
    pdb.guardar_ajuste("faltantes_semana", [{k: f[k] for k in ("clave", "titulo", "faltan")} for f in r["faltantes"]])
    texto = resumen_plan(desde, hasta, r["faltantes"])
    return texto


def resumen_plan(desde: date, hasta: date, faltantes: list | None = None) -> str:
    dias = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
    filas = pdb.filas("SELECT * FROM bloques_dia WHERE origen = 'plan' AND fecha BETWEEN ? AND ? "
                      "AND tipo != 'lista' AND clave NOT IN ('verificacion', 'plan_semanal') ORDER BY fecha, hora",
                      (desde.isoformat(), hasta.isoformat()))
    claves = ["gimnasio", "trote", "datacamp", "versatil", "almuerzo", "misa_jueves", "misa_domingo"]
    lineas = [f"🗓️ Plan del {desde:%d/%m} al {hasta:%d/%m}"]
    d = desde
    while d <= hasta:
        del_dia = [f for f in filas if f["fecha"] == d.isoformat()]
        desp = next((f["hora"] for f in del_dia if f["clave"] == "despertar"), "—")
        clave_txt = ", ".join(f"{f['emoji']}{h12(f['hora'])}" for f in del_dia if f["clave"] in claves)
        td = tipo_dia(d)
        marca = {"festivo": " (festivo)", "vacaciones": " (vacaciones)", "descanso": " (descanso)"}.get(td, "")
        lineas.append(f"{dias[d.weekday()]} {d:%d}{marca}: ⏰{h12(desp) if desp != '—' else desp} · {clave_txt or 'rutina'}")
        d += timedelta(days=1)
    n = niveles()
    lineas.append(f"\n📈 Niveles: inglés {n['ingles']} min · DataCamp {n['datacamp']} h · "
                  f"{tema_aprendizaje()} {n['versatil']} h · trote {n['trote']}×")
    for f in faltantes or []:
        lineas.append(f"⚠️ {f['titulo']}: faltaron {f['faltan']} hueco(s) por las reuniones. Le aviso si se libera algo.")
    return "\n".join(lineas)


# ════════════════════════════════════════════════════════════
#  Cada 5 minutos: reuniones nuevas o canceladas
# ════════════════════════════════════════════════════════════

async def vigilar_calendario(notificar):
    hoy = pdb.hoy()
    trabajo = await asyncio.to_thread(_ocupado_trabajo, hoy, hoy)
    from . import gcal
    if "venció" in gcal.ultimo_error and pdb.ajuste("aviso_token_google") != hoy.isoformat():
        pdb.guardar_ajuste("aviso_token_google", hoy.isoformat())
        await notificar("⚠️ Señor, el permiso de Google Calendar venció y no puedo ver sus reuniones. En la PC: "
                        "python backend/pruebas/google_calendario.py --reautorizar", None)
        return
    actual = [tuple(x) for x in trabajo.get(hoy.isoformat(), [])]
    clave = f"ocupado:{hoy.isoformat()}"
    previo = [tuple(x) for x in (pdb.ajuste(clave) or [])]
    if actual == previo:
        return
    pdb.guardar_ajuste(clave, actual)
    ahora_m = pdb.ahora().hour * 60 + pdb.ahora().minute
    nuevas = [x for x in actual if x not in previo and x[1] > ahora_m]
    liberadas = [x for x in previo if x not in actual and x[1] > ahora_m]
    movidos = []
    # Las reuniones quedan en el horario (así Jarvis sabe que está ocupado y no avisa encima)
    for x, y in nuevas:
        if not pdb.fila("SELECT id FROM bloques_dia WHERE fecha = ? AND tipo = 'reunion' AND hora = ?",
                        (hoy.isoformat(), _hhmm(x))):
            pdb.ejecutar("INSERT INTO bloques_dia (bloque_id, fecha, titulo, objetivo_id, hora, hora_plan, duracion, modo, "
                         "clave, tipo, emoji, minima, color, origen, verificado, verificar, nota) VALUES "
                         "(NULL, ?, 'Reunión GBA', NULL, ?, ?, ?, NULL, 'reunion', 'reunion', '📞', '', 'sistema', 'plan', "
                         "'', NULL, '')", (hoy.isoformat(), _hhmm(x), _hhmm(x), y - x))
    for x, y in liberadas:
        pdb.ejecutar("DELETE FROM bloques_dia WHERE fecha = ? AND tipo = 'reunion' AND hora = ? AND estado = 'pendiente'",
                     (hoy.isoformat(), _hhmm(x)))

    pendientes = pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND origen = 'plan' AND tipo NOT IN "
                           "('ancla', 'lista', 'trabajo', 'reunion', 'rutina', 'comida', 'hueco') "
                           "AND estado IN ('pendiente', 'pospuesto', 'reprogramado') ORDER BY hora", (hoy.isoformat(),))
    for b in pendientes:
        ini = _m(b["hora"])
        if any(not _libre([(x - COLCHON, y + COLCHON)], ini, ini + b["duracion"]) for x, y in nuevas):
            nueva = _hueco_hoy(b, actual)
            if nueva is not None:
                pdb.ejecutar("UPDATE bloques_dia SET hora = ?, estado = 'reprogramado', avisos = 0, preaviso = 0 "
                             "WHERE id = ?", (_hhmm(nueva), b["id"]))
                movidos.append(f"{b['emoji']} {b['titulo']}: {h12(b['hora'])} → {h12(nueva)}")
            elif (otro := await asyncio.to_thread(reubicar_en_semana, b)):
                movidos.append(f"{b['emoji']} {b['titulo']}: hoy ya no cabe, lo pasé al {otro}")
            else:
                movidos.append(f"{b['emoji']} {b['titulo']}: no quedó hueco (versión mínima: {b['minima'] or 'corta'})")
    if movidos:
        await notificar("📅 Le agendaron una reunión nueva. Reacomodé:\n" + "\n".join(movidos),
                        [[{"texto": "👍 Entendido", "data": "nada"}]])
        ids = [b["id"] for b in pendientes]
        asyncio.create_task(sincronizar_eventos(ids))
    elif nuevas:
        await notificar("📅 Le agendaron una reunión nueva ("
                        + ", ".join(f"{h12(a)}–{h12(b)}" for a, b in nuevas) + "). No choca con su plan.", None)
    for a, b in liberadas:
        candidato = next((p for p in pendientes if _m(p["hora"]) > b and p["duracion"] <= (b - max(a, ahora_m))), None)
        if candidato:
            await notificar(f"🟢 Se liberó de {h12(max(a, ahora_m))} a {h12(b)} (cancelaron una reunión). "
                            f"¿Adelantamos {candidato['titulo']} (está a las {h12(candidato['hora'])})?",
                            [[{"texto": f"⏩ Sí, a las {h12(max(a, ahora_m))}",
                               "data": f"blq:{candidato['id']}:mover:{_hhmm(max(a, ahora_m)).replace(':', '')}"},
                              {"texto": "No, así está bien", "data": "nada"}]])
        else:
            await notificar(f"🟢 Se liberó de {h12(max(a, ahora_m))} a {h12(b)}. Buen momento para adelantar "
                            "lo más atrasado de la semana.", None)


# ── Reprogramar: hoy, reemplazando algo, u otro día ──

ESTUDIO = {"datacamp", "versatil", "ingles"}
REEMPLAZABLES = {"hueco_estudio", "hueco_descanso", "datacamp", "versatil"}


def _almuerzo_de(d: date) -> int:
    f = pdb.fila("SELECT hora FROM bloques_dia WHERE fecha = ? AND clave = 'almuerzo_comer'", (d.isoformat(),))
    return _m(f["hora"]) if f else _m("13:00")


FRANJA_MIN = 75                  # Fase ESTUDIO: la jornada se parte en franjas de 1 h 15 min
FRANJA_PAUSA = 5
RECALL_MIN = 15
RECALL = {"clave": "recall", "titulo": "Recall de ayer (opcional)", "emoji": "🧠", "tipo": "rutina", "color": "sistema"}
CIERRE_ESTUDIO = {"clave": "cierre_estudio", "titulo": "Cierre semanal de estudio", "emoji": "📝", "tipo": "ancla",
                  "color": "sistema"}
# ── Ajustes de diciembre 2026: lectura después del almuerzo, música el fin de semana, descanso en la noche ──
LECTURA = {"clave": "lectura", "titulo": "Lectura", "emoji": "📚", "tipo": "rutina", "color": "crecimiento",
           "objetivo": "Lectura de la tarde", "verificar": "noche", "minima": "Aunque sean 5 páginas"}
LECTURA_MIN = 30
# Rotación de libros (el señor lee literatura, medicina y ajedrez); domingo: lo que quiera
LECTURA_TEMAS = {0: ("Literatura", "📖"), 1: ("Medicina", "⚕️"), 2: ("Ajedrez", "♟️"), 3: ("Literatura", "📖"),
                 4: ("Medicina", "⚕️"), 5: ("Ajedrez", "♟️"), 6: ("libre", "📚")}
MUSICA = {
    "guitarra": {"clave": "guitarra", "titulo": "Guitarra", "emoji": "🎸", "tipo": "semanal", "color": "crecimiento",
                 "objetivo": "Guitarra", "verificar": "noche", "minima": "10 min de práctica"},
    "piano": {"clave": "piano", "titulo": "Piano", "emoji": "🎹", "tipo": "semanal", "color": "crecimiento",
              "objetivo": "Piano", "verificar": "noche", "minima": "10 min de práctica"},
}
MUSICA_MIN = 30
# sábado: guitarra y luego piano · domingo: piano y luego guitarra (2 sesiones de cada uno a la semana)
MUSICA_ORDEN = {5: ("guitarra", "piano"), 6: ("piano", "guitarra")}
DESCANSO_NOCHE = {"clave": "hueco_descanso", "titulo": "Descanso y desconexión", "emoji": "🌙", "tipo": "hueco",
                  "color": "salud"}
NOCHE_HASTA = "21:30"
# Fin de semana y festivos: días teóricos de descanso. Solo esto tiene aviso (suave, sin insistir) y cuenta en la
# verificación; lo demás es opcional: sin avisos, sin «aún no arranca», sin bloqueo, y si no se hace no es fallo.
FIJOS_FINDE = {"misa_jueves", "misa_domingo", "aseo_general", "almuerzo", "sacha"}
VERIFICA_FINDE = FIJOS_FINDE | {"tarde_familia", "evento", "cama"}


def dia_tranquilo(d: date) -> bool:
    """Sábado, domingo, festivo o periodo de descanso: sin presión."""
    return _es_finde(tipo_dia(d))


def tema_lectura(d: date) -> tuple[str, str]:
    return LECTURA_TEMAS[d.weekday()]


DESCANSO = "19:30"               # desde las 7:30 p. m. es descanso, todos los días (sin estudio, ejercicio ni oficio)
META_GIMNASIO = 3                # días de gimnasio a la semana


def gimnasio_en_semana(d: date) -> int:
    """Días de gimnasio cumplidos esta semana ANTES de `d` (bloques hechos o registros del objetivo)."""
    lunes = lunes_de(d)
    if d <= lunes:
        return 0
    bloques = {f["fecha"] for f in pdb.filas(
        "SELECT fecha FROM bloques_dia WHERE clave = 'gimnasio' AND fecha >= ? AND fecha < ? AND estado IN "
        "('hecho', 'parcial')", (lunes.isoformat(), d.isoformat()))}
    oid = _objetivo_id("Gimnasio")
    if oid:
        bloques |= {f["fecha"] for f in pdb.filas(
            "SELECT DISTINCT fecha FROM registros WHERE objetivo_id = ? AND fecha >= ? AND fecha < ?",
            (oid, lunes.isoformat(), d.isoformat()))}
    return len(bloques)


def ventanas_para(clave: str, d: date) -> list[list[str]]:
    """Dónde PUEDE ir cada actividad ese día. Lista vacía = ese día no va. Pasado el plazo, no se posterga:
    queda incumplida. Nada de esto pasa de las 7:30 p. m. (descanso).
      · Sábado: descanso, casa y eventos. Sin DataCamp. Estudio (inglés, aprendizaje) solo en la tarde.
      · Domingo: descanso total y desconexión. Nada de estudio ni ejercicio.
      · Gimnasio: entre semana después del trabajo; sábado de 8 a 12 solo si no lleva los 3 días; domingo no.
      · Ayudar a mamá con el almuerzo: de 10:00 a. m. a 12:30 p. m. (entre semana está trabajando: no va).
      · Aseo general: sábado de 8:00 a. m. a 1:00 p. m. (y el miércoles si no trabaja)."""
    td = tipo_dia(d)
    cfg = plantilla().get("trabajo") or PLANTILLA["trabajo"]
    laboral = td == "laboral"
    fin_t = _m(cfg["fin"].get(str(d.weekday()), "16:00")) if laboral else None
    tarde_laboral = [_hhmm(fin_t + 15), DESCANSO] if laboral else None
    libre = [["08:00", "12:30"], ["14:00", DESCANSO]]               # vacaciones, día libre
    finde = _es_finde(td)
    if clave == "almuerzo":                                         # ayudar a mamá
        return [] if laboral else [["10:00", "12:30"]]
    if clave == "aseo_general":
        if td == "sabado" or (d.weekday() == 2 and not laboral):
            return [["08:00", "13:00"]]
        return []
    if clave == "gimnasio":
        if laboral:
            return ([["08:00", "12:00"]] if pdb.ajuste(f"gym_manana:{d.isoformat()}") else []) + [["16:15", DESCANSO]]
        if td in ("vacaciones", "libre"):
            return [["08:00", "12:00"], ["14:00", DESCANSO]]
        if td in ("sabado", "festivo") and gimnasio_en_semana(d) < META_GIMNASIO:
            return [["08:00", "12:00"]]
        return []                                                   # domingo, descanso o meta cumplida
    if clave == "datacamp":
        if finde:
            return []
        return [tarde_laboral] if laboral else libre
    if clave in ("ingles", "versatil", "hueco_estudio"):
        if td == "domingo":
            return []                                               # domingo: descanso total, sin estudio
        if finde:
            return [["14:00", DESCANSO]]
        if laboral:
            v = [tarde_laboral]
            if clave == "ingles":                                   # o en la mañana, antes de entrar a trabajar
                v.insert(0, [_hhmm(_hora_despertar(d, td)), cfg["inicio"]])
            return v
        return libre
    if clave == "cicla_trote":
        w = _hora_despertar(d, td)
        return [[_hhmm(w), _hhmm(w + 120)], ["16:00", DESCANSO]]
    if clave == "loza":
        a = _almuerzo_de(d)
        return [[_hhmm(a), DESCANSO]]
    if clave == "lectura":                                          # justo después del almuerzo
        a = _almuerzo_de(d)
        return [[_hhmm(a + 30), _hhmm(a + 150)]]
    if clave in MUSICA:                                             # guitarra y piano: fin de semana en la tarde
        return [["14:00", DESCANSO]] if d.weekday() >= 5 and td != "descanso" else []
    if laboral:                                                     # cualquier otra: fuera de la jornada
        return [tarde_laboral]
    return libre


def _ocupado_dia(d: date, excluir: int | None = None, con_huecos: bool = False) -> list[tuple[int, int]]:
    filas = pdb.filas("SELECT id, clave, tipo, hora, duracion FROM bloques_dia WHERE fecha = ? AND tipo NOT IN "
                      "('lista', 'reunion') AND estado NOT IN ('omitido', 'reemplazado', 'hecho')", (d.isoformat(),))
    return [(_m(f["hora"]), _m(f["hora"]) + f["duracion"]) for f in filas
            if f["id"] != excluir and (con_huecos or f["tipo"] != "hueco")]


def proponer(clave: str, duracion: int, desde_dia: date, excluir: int | None = None,
             reuniones: dict | None = None) -> dict:
    """Opciones para reprogramar: {"hoy": (fecha, min) | None, "reemplazar": {...} | None, "otro_dia": (fecha, min) | None}.
    «hoy» = el día `desde_dia` (desde ahora si es hoy)."""
    hoy = pdb.hoy()
    ahora_m = pdb.ahora().hour * 60 + pdb.ahora().minute + 5
    domingo = lunes_de(desde_dia) + timedelta(days=6)
    if desde_dia >= domingo:
        domingo = desde_dia + timedelta(days=7)
    trabajo = reuniones if reuniones is not None else _ocupado_trabajo(desde_dia, domingo)
    res = {"hoy": None, "reemplazar": None, "otro_dia": None}

    def libre_en(d: date):
        desde_min = ahora_m if d == hoy else 0
        return _hueco(_ocupado_dia(d, excluir), ventanas_para(clave, d), duracion, None, desde_min,
                      trabajo.get(d.isoformat(), []))

    res["hoy"] = (desde_dia, t) if (t := libre_en(desde_dia)) is not None else None
    if res["hoy"] is None:
        # ¿Qué podría ceder su lugar ese día? (un hueco o un estudio adelantado)
        progreso = {p["nombre"]: p for p in obj.progreso_semana(desde_dia)}
        ventanas = [(_m(a), _m(b)) for a, b in ventanas_para(clave, desde_dia)]
        reemplazables = REEMPLAZABLES | ({"trabajo"} if clave in ("almuerzo", "gimnasio") else set())
        for f in pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND estado IN ('pendiente', 'reprogramado') "
                           "ORDER BY hora", (desde_dia.isoformat(),)):
            if f["clave"] not in reemplazables or f["id"] == excluir:
                continue
            ini_f, fin_f = _m(f["hora"]), _m(f["hora"]) + f["duracion"]
            if desde_dia == hoy and ini_f < ahora_m:
                continue
            # Debe caer en la ventana de la actividad (ayudar con el almuerzo: antes de almorzar, no a las 7 p. m.)
            encaje = next(((max(a, ini_f), min(b, fin_f)) for a, b in ventanas if min(b, fin_f) - max(a, ini_f)
                           >= min(duracion, 30)), None)
            if not encaje:
                continue
            if f["clave"] == "trabajo":
                ini_t = max(encaje[0], encaje[1] - duracion)
                reu = [r for r in trabajo.get(desde_dia.isoformat(), []) if r[0] < ini_t + duracion and r[1] > ini_t]
                res["reemplazar"] = {"id": None, "titulo": "parte del bloque de trabajo", "hora": _hhmm(ini_t),
                                     "fecha": desde_dia, "recomendable": not reu,
                                     "motivo": "hay una reunión en ese rato" if reu else "no hay reuniones a esa hora"}
                break
            o = next((a for a in plantilla()["actividades"] if a["clave"] == f["clave"]), {})
            p = progreso.get(o.get("objetivo") or "")
            recomendable = f["tipo"] == "hueco" or (p and p.get("pct", 0) >= 70)
            res["reemplazar"] = {"id": f["id"], "titulo": f["titulo"], "hora": f["hora"], "fecha": desde_dia,
                                 "recomendable": bool(recomendable),
                                 "motivo": ("es un espacio libre" if f["tipo"] == "hueco" else
                                            (f"{o.get('objetivo')} va {p['texto']}" if p else ""))}
            break
    d = desde_dia + timedelta(days=1)
    while d <= domingo and res["otro_dia"] is None:
        if tipo_dia(d) != "descanso" and (t := libre_en(d)) is not None:
            res["otro_dia"] = (d, t)
        d += timedelta(days=1)
    return res


def texto_propuesta(titulo: str, prop: dict) -> tuple[str, list]:
    """Mensaje y botones con las opciones de reprogramación."""
    opciones, botones = [], []
    hoy = pdb.hoy()

    def cuando(d: date) -> str:
        return "hoy" if d == hoy else ("mañana" if d == hoy + timedelta(days=1) else f"el {DIAS_NOMBRE[d.weekday()]}")

    if prop["hoy"]:
        d, t = prop["hoy"]
        opciones.append(f"• {cuando(d).capitalize()} a las {h12(t)} (hay espacio libre)")
        botones.append([{"texto": f"✅ {cuando(d).capitalize()} {h12(t)}",
                         "data": f"chat:programar {titulo} el {d.isoformat()} a las {_hhmm(t)}"}])
    if prop["reemplazar"]:
        r = prop["reemplazar"]
        rec = "✔️ recomendable" if r["recomendable"] else "⚠️ no muy recomendable"
        opciones.append(f"• {cuando(r['fecha']).capitalize()} en lugar de «{r['titulo']}» ({h12(r['hora'])}): {rec}"
                        + (f", {r['motivo']}" if r.get("motivo") else ""))
        botones.append([{"texto": f"↔️ En lugar de {r['titulo'][:18]}",
                         "data": f"chat:programar {titulo} el {r['fecha'].isoformat()} a las {r['hora']}"
                                 + (f" reemplazando {r['id']}" if r.get("id") else "")}])
    if prop["otro_dia"]:
        d, t = prop["otro_dia"]
        opciones.append(f"• Pasarlo para {cuando(d)} a las {h12(t)}")
        botones.append([{"texto": f"📅 {cuando(d).capitalize()} {h12(t)}",
                         "data": f"chat:programar {titulo} el {d.isoformat()} a las {_hhmm(t)}"}])
    if not opciones:
        return (f"No encontré espacio para {titulo.lower()} esta semana sin quitar algo importante, señor. "
                "Dígame a qué hora lo quiere y lo acomodo.", [])
    return f"Para {titulo.lower()} tengo estas opciones:\n" + "\n".join(opciones), botones


def reubicar_en_semana(b: dict) -> str | None:
    """Actividad que hoy no cabe: la pasa al primer día de esta semana con espacio. Devuelve «jueves 4:15 p. m.»."""
    prop = proponer(b["clave"], b["duracion"], date.fromisoformat(b["fecha"]) + timedelta(days=1), excluir=b["id"])
    if not prop["hoy"] and not prop["otro_dia"]:
        return None
    d, t = prop["hoy"] or prop["otro_dia"]
    pdb.ejecutar("UPDATE bloques_dia SET fecha = ?, hora = ?, hora_plan = ?, estado = 'pendiente', avisos = 0, "
                 "preaviso = 0, fijo = 1 WHERE id = ?", (d.isoformat(), _hhmm(t), _hhmm(t), b["id"]))
    return f"{DIAS_NOMBRE[d.weekday()]} {h12(t)}"


def _hueco_hoy(b: dict, reuniones: list) -> int | None:
    hoy = pdb.hoy()
    prop = proponer(b["clave"], b["duracion"], hoy, excluir=b["id"], reuniones={hoy.isoformat(): list(reuniones)})
    return prop["hoy"][1] if prop["hoy"] else None


# ════════════════════════════════════════════════════════════
#  Verificación (noche) y check-ins (mañana / cama)
# ════════════════════════════════════════════════════════════

VALORES = {"si": ("✅", "hecho", 1.0), "parcial": ("🟡", "parcial", 0.5), "no": ("❌", "omitido", 0.0)}


def items_por_verificar(fecha: date | None = None) -> list[dict]:
    fecha = fecha or pdb.hoy()
    filas = pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND origen IN ('plan', 'extra') "
                      "AND estado NOT IN ('reemplazado') ORDER BY hora", (fecha.isoformat(),))
    acts = {a["clave"]: a for a in plantilla()["actividades"]}
    res = []
    for f in filas:
        a = acts.get(f["clave"], {})
        verif = f.get("verificar") if f.get("origen") == "plan" and f.get("verificar") is not None else a.get("verificar")
        if f.get("tipo") in ("reunion", "hueco") or (f.get("clave") == "trabajo" and not f.get("verificar")):
            continue
        if verif not in ("noche", "inicio"):
            continue
        # Fin de semana / festivo: solo lo fijo cuenta; lo demás es opcional (si lo hizo suma, si no, no es fallo)
        f["opcional"] = dia_tranquilo(fecha) and f.get("clave") not in VERIFICA_FINDE and f.get("tipo") != "evento"
        # Lo registrado por otro lado («fui al gym», un modo terminado) cuenta solo
        if not f.get("verificado") and f["objetivo_id"]:
            if f["estado"] == "hecho" or pdb.fila("SELECT id FROM registros WHERE objetivo_id = ? AND fecha = ? AND origen NOT IN ('verificacion')",
                                                  (f["objetivo_id"], fecha.isoformat())):
                pdb.ejecutar("UPDATE bloques_dia SET verificado = 'si', estado = 'hecho' WHERE id = ?", (f["id"],))
                f["verificado"] = "si"
        res.append(f)
    # El libro de anoche se verifica hoy
    ayer = pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND clave = 'cama' AND origen = 'plan'",
                     ((fecha - timedelta(days=1)).isoformat(),))
    for f in ayer:
        f = dict(f)
        f["titulo"] = "Libro anoche"
        res.insert(0, f)
    return res


def verificar(bd_id: int, valor: str, origen: str = "verificacion") -> dict:
    if valor not in VALORES:
        raise ValueError("valor debe ser si, parcial o no")
    b = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bd_id,))
    if not b:
        raise ValueError("No existe ese bloque")
    from . import metricas
    if metricas.es_prueba():
        return {"ok": True, "simulado": True}
    anterior = b.get("verificado") or ""
    _, estado, factor = VALORES[valor]
    pdb.ejecutar("UPDATE bloques_dia SET verificado = ?, estado = ?, actualizado = ? WHERE id = ?",
                 (valor, estado, pdb.ahora().isoformat(timespec="seconds"), bd_id))
    # Avance del objetivo (sin duplicar si ya estaba registrado o si se corrige la respuesta)
    if b["objetivo_id"] and anterior in ("", "no") and factor > 0:
        ya = pdb.fila("SELECT id FROM registros WHERE objetivo_id = ? AND fecha = ? AND origen != 'verificacion'",
                      (b["objetivo_id"], b["fecha"]))
        if not ya:
            o = obj.obtener(b["objetivo_id"])
            if o:
                cant = {"veces": 1, "horas": b["duracion"] / 60 * factor, "diario": b["duracion"] * factor}[o["tipo"]]
                obj.registrar(o["id"], round(cant, 2), b["fecha"], origen="verificacion")
    elif b["objetivo_id"] and anterior in ("si", "parcial") and valor == "no":
        pdb.ejecutar("DELETE FROM registros WHERE objetivo_id = ? AND fecha = ? AND origen = 'verificacion'",
                     (b["objetivo_id"], b["fecha"]))
    if b.get("evento_id") and _hay_loop():
        asyncio.get_running_loop().create_task(sincronizar_eventos([bd_id]))     # ✅/✖️ en el calendario
    return {"ok": True}


def _hay_loop() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


def checklist(fecha: date | None = None) -> dict:
    """Cumplimiento del día (9 p. m.): un renglón por objetivo con ✅/❌ y su racha. Telegram y app."""
    fecha = fecha or pdb.hoy()
    items = items_por_verificar(fecha)
    if not items:
        return {"texto": "Hoy no hay nada por verificar.", "botones": [], "items": [], "completo": True}
    opcionales = [i for i in items if i.get("opcional") and not i.get("verificado")]
    items = [i for i in items if not (i.get("opcional") and not i.get("verificado"))]
    pend = [i for i in items if not i.get("verificado")]
    lineas = [f"✅ Cumplimiento del {fecha_txt(fecha)}:"]
    datos = []
    for i in items:
        nombre = "Libro anoche" if i["titulo"] == "Libro anoche" else NOMBRE_CUMPLIMIENTO.get(i["clave"], i["titulo"])
        icono = {"si": "✅ SÍ", "parcial": "🟡 A MEDIAS", "no": "❌ NO"}.get(i.get("verificado") or "", "⬜ —")
        r = racha(i["clave"], fecha) if i["titulo"] != "Libro anoche" else 0
        fuego = f"  🔥 {r} días seguidos" if r >= 2 else ""
        lineas.append(f"{i['emoji']} {nombre.upper()} → {icono}{fuego}")
        datos.append({"id": i["id"], "clave": i["clave"], "titulo": nombre, "emoji": i["emoji"],
                      "hora": h12(i["hora"]) if i["tipo"] != "lista" else "", "verificado": i.get("verificado") or "",
                      "minima": i.get("minima", ""), "racha": r})
    botones = []
    for i in pend:
        nombre = "Libro" if i["titulo"] == "Libro anoche" else NOMBRE_CUMPLIMIENTO.get(i["clave"], i["titulo"])
        botones.append([{"texto": f"✅ {i['emoji']} {nombre[:20]}", "data": f"ver:{i['id']}:si"},
                        {"texto": "½", "data": f"ver:{i['id']}:parcial"},
                        {"texto": "❌", "data": f"ver:{i['id']}:no"}])
    if len(pend) > 1:
        botones.append([{"texto": "✔️ Todo lo demás: SÍ", "data": f"ver:todo:{fecha.isoformat()}"}])
    if opcionales:                                   # fin de semana: sin presión, solo si lo hizo
        lineas.append("\n🌿 Opcional (día de descanso: si lo hizo, tóquelo; si no, no pasa nada): "
                      + " · ".join(f"{i['emoji']} {NOMBRE_CUMPLIMIENTO.get(i['clave'], i['titulo'])}" for i in opcionales))
        for i in opcionales:
            nombre = NOMBRE_CUMPLIMIENTO.get(i["clave"], i["titulo"])
            botones.append([{"texto": f"🌿 Sí hice: {i['emoji']} {nombre[:22]}", "data": f"ver:{i['id']}:si"}])
    if not items and not opcionales:
        return {"texto": "Hoy no hay nada por verificar.", "botones": [], "items": [], "completo": True}
    return {"texto": "\n".join(lineas), "botones": botones, "completo": not pend, "items": datos}


def verificar_todo(fecha: date) -> None:
    for i in items_por_verificar(fecha):
        if not i.get("verificado") and not i.get("opcional"):
            verificar(i["id"], "si")


def cierre_del_dia(fecha: date | None = None) -> str:
    """Puntaje del día + lo que va en riesgo esta semana + motivación."""
    fecha = fecha or pdb.hoy()
    items = [i for i in items_por_verificar(fecha) if not (i.get("opcional") and not i.get("verificado"))]
    hechos = sum(VALORES[i["verificado"]][2] for i in items if i.get("verificado"))
    total = len(items) or 1
    pct = round(100 * hechos / total)
    sin = sum(1 for i in items if not i.get("verificado"))
    lineas = [f"🌙 Día {fecha:%d/%m}: {pct} % cumplido."]
    if sin:
        lineas.append(f"⬜ {sin} sin verificar: el plan sigue igual y se los vuelvo a preguntar mañana.")
    progreso = obj.progreso_semana(fecha)
    for p in [p for p in progreso if p.get("superado")][:2]:
        lineas.append(f"🌟 {p['nombre']}: {p['texto'].rstrip('!')}. Superar la meta es lo que lo hace subir de nivel.")
    del_plan = {a.get("objetivo") for a in plantilla()["actividades"]}
    riesgo = [p for p in progreso if p["estado"] in ("atrasado", "en_riesgo") and p["nombre"] in del_plan]
    if dia_tranquilo(fecha):
        riesgo = []                                  # fin de semana / festivo: sin presión
    for p in riesgo[:3]:
        lineas.append(f"• {p['nombre']}: {p['texto']}. {frase_objetivo(p['nombre'], p)}")
    lineas.append(frase_motivacion(pct))
    lineas.append("🛏️ A las 9:30 p. m.: celular fuera y libro en mano.")
    return "\n".join(lineas)


def frase_objetivo(nombre: str, p: dict) -> str:
    n = nombre.lower()
    if "almuerzo" in n:
        return "Su mamá valora esos ratos en la cocina; no la deje sola esta semana."
    if "gimnasio" in n:
        return "Su hermano cuenta con usted para ir juntos."
    if "misa" in n:
        return "El jueves eucarístico es su cita fija."
    if "despertar" in n:
        return "La batalla de la mañana se gana la noche anterior: celular fuera a las 9:30 p. m."
    if "ingl" in n:
        return "Aunque sean 10 minutos: la racha importa más que la duración."
    if "libro" in n:
        return "Una página basta para no romper la cadena."
    return "Todavía hay tiempo de recuperarlo."


def frase_motivacion(pct: int) -> str:
    if pct >= 90:
        return "🏆 Excelente, señor. Así se construye la disciplina: un día a la vez."
    if pct >= 60:
        return "💪 Buen día. Mañana vamos por lo que faltó, sin dramas."
    if pct >= 30:
        return "🧭 Días así pasan. Regla de oro: nunca fallar dos días seguidos en lo mismo."
    return "🌱 Hoy costó. Mañana arrancamos con algo pequeño y ganable. Usted puede, señor."


# ════════════════════════════════════════════════════════════
#  Check-ins: despertar (mañana) y cama (noche)
# ════════════════════════════════════════════════════════════

def botones_despertar(bd_id: int) -> list:
    return [[{"texto": "✅ Ya estoy en pie", "data": f"plan:despierto:{bd_id}"}]]


def registrar_despertar(bd_id: int) -> str:
    """Botón «Ya estoy en pie»: guarda la hora real y la compara con la meta."""
    b = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bd_id,))
    if not b:
        return "No encontré el despertar de hoy."
    ahora = pdb.ahora()
    real = ahora.strftime("%H:%M")
    tarde = (ahora.hour * 60 + ahora.minute) - _m(b["hora"])
    valor = "si" if tarde <= 15 else ("parcial" if tarde <= 60 else "no")
    pdb.ejecutar("UPDATE bloques_dia SET hora_real = ? WHERE id = ?", (real, bd_id))
    verificar(bd_id, valor)
    if valor == "si":
        txt = f"☀️ ¡Buenos días, señor! En pie a las {h12(real)}. Primera victoria del día."
    elif valor == "parcial":
        txt = f"☀️ Buenos días. {h12(real)}: {tarde} min tarde. Sin drama: hoy compensamos con una noche a tiempo."
    else:
        txt = (f"☀️ Buenos días. {h12(real)}: el sueño ganó hoy. Esta noche, celular fuera a las 9:30 p. m. y "
               "mañana lo recuperamos.")
    libro = pdb.fila("SELECT id, verificado FROM bloques_dia WHERE fecha = ? AND clave = 'cama' AND origen = 'plan'",
                     ((ahora.date() - timedelta(days=1)).isoformat(),))
    if libro and not libro["verificado"]:
        txt += "\n📚 ¿Leyó anoche antes de dormir?"
    return txt


def botones_libro_anoche() -> list:
    libro = pdb.fila("SELECT id, verificado FROM bloques_dia WHERE fecha = ? AND clave = 'cama' AND origen = 'plan'",
                     ((pdb.hoy() - timedelta(days=1)).isoformat(),))
    if not libro or libro["verificado"]:
        return []
    return [[{"texto": "📚 Sí leí", "data": f"ver:{libro['id']}:si"}, {"texto": "No", "data": f"ver:{libro['id']}:no"}]]


# ════════════════════════════════════════════════════════════
#  Resumen semanal y niveles
# ════════════════════════════════════════════════════════════

CLAVES_NIVEL = {"despertar": ["despertar"], "ingles": ["ingles"], "datacamp": ["datacamp"],
                "versatil": ["versatil"], "trote": ["trote"], "libro": ["cama"]}


def _pct_clave(claves: list[str], lunes: date) -> int | None:
    filas = pdb.filas(f"SELECT verificado FROM bloques_dia WHERE origen = 'plan' AND clave IN "
                      f"({','.join('?' * len(claves))}) AND fecha BETWEEN ? AND ?",
                      (*claves, lunes.isoformat(), (lunes + timedelta(days=6)).isoformat()))
    if not filas:
        return None
    return round(100 * sum(VALORES[f["verificado"]][2] if f["verificado"] else 0 for f in filas) / len(filas))


def evaluar_niveles(lunes: date) -> list[str]:
    """Guarda el % de la semana por nivel y sube/baja según las dos últimas semanas."""
    hist = pdb.ajuste("historial_niveles") or {}
    hist[lunes.isoformat()] = {k: _pct_clave(v, lunes) for k, v in CLAVES_NIVEL.items()}
    pdb.guardar_ajuste("historial_niveles", hist)
    semanas = sorted(hist)[-2:]
    if len(semanas) < 2:
        return []
    n, cambios = niveles(), []
    for k, (paso, tope_sube, tope_baja) in REGLAS_NIVEL.items():
        vals = [hist[s].get(k) for s in semanas]
        if None in vals or not paso:
            continue
        actual = n[k]
        if all(v >= 85 for v in vals):
            nuevo = _mover(actual, paso, tope_sube, k)
            if nuevo != actual:
                n[k] = nuevo
                cambios.append(f"📈 {k}: {actual} → {nuevo} (2 semanas ≥85 %)")
        elif all(v < 50 for v in vals):
            nuevo = _mover(actual, -paso, tope_baja, k)
            if nuevo != actual:
                n[k] = nuevo
                cambios.append(f"📉 {k}: {actual} → {nuevo} (2 semanas <50 %: ajustamos para que sea alcanzable)")
    if cambios:
        pdb.guardar_ajuste("niveles", n)
        _actualizar_metas(n)
    return cambios


def _mover(actual, paso, tope, clave):
    if clave == "despertar":
        nuevo = _m(actual) + paso
        nuevo = max(nuevo, _m(tope)) if paso < 0 else min(nuevo, _m(tope))
        return _hhmm(nuevo)
    nuevo = actual + paso
    return min(nuevo, tope) if paso > 0 else max(nuevo, tope)


def _actualizar_metas(n: dict):
    for nombre, meta in [("Inglés", n["ingles"]), ("DataCamp", n["datacamp"]), ("Aprender algo nuevo", n["versatil"]),
                         ("Trotar", n["trote"]), ("Leer un libro", n["libro"])]:
        o = pdb.fila("SELECT id FROM objetivos WHERE nombre = ?", (nombre,))
        if o:
            obj.editar(o["id"], meta=meta)


MENSAJES_BAJOS = {
    "Ayudar con el almuerzo": "Ayudó {h} de {m} veces con el almuerzo. Su mamá lo nota, señor: esos ratos en la cocina también son familia.",
    "Gimnasio": "Gimnasio {h}/{m}. Su hermano cuenta con usted, y su cuerpo también.",
    "Trotar": "Trote {h}/{m}. Recuerde: el trote del martes y jueves es lo que lo despierta.",
    "Despertar a la hora": "Se levantó a tiempo {h} de {m} veces. La mañana se gana la noche anterior: celular fuera a las 21:30.",
    "Misa": "Misa {h}/{m}. El jueves eucarístico es su cita fija con Dios.",
    "Leer un libro": "Libro: {h}/{m} noches. Una página basta para mantener la cadena.",
    "Inglés": "Inglés: {h}/{m} días. Diez minutos diarios valen más que dos horas un domingo.",
    "DataCamp": "DataCamp: {h} de {m} h. Su futuro como ingeniero de datos se construye en estas horas.",
    "Lectura bíblica / oración": "Biblia: {h}/{m} días. Empiece el día con Dios antes que con el celular.",
    "Lavar la losa": "Loza: {h}/{m}. Pequeños gestos que su familia agradece.",
}


def resumen_semana(lunes: date | None = None) -> dict:
    lunes = lunes or lunes_de(pdb.hoy())
    domingo = lunes + timedelta(days=6)
    filas = pdb.filas("SELECT * FROM bloques_dia WHERE origen = 'plan' AND fecha BETWEEN ? AND ? ORDER BY fecha, hora",
                      (lunes.isoformat(), domingo.isoformat()))
    acts = {a["clave"]: a for a in plantilla()["actividades"]}
    verificables = [f for f in filas if acts.get(f["clave"], {}).get("verificar")]
    # Cuadrícula: por actividad, el estado de cada día
    grid = {}
    for f in verificables:
        g = grid.setdefault(f["clave"], {"clave": f["clave"], "titulo": f["titulo"], "emoji": f["emoji"],
                                         "dias": [None] * 7, "hechos": 0.0, "planeados": 0})
        dia = date.fromisoformat(f["fecha"]).weekday()
        estado = f["verificado"] or ("pendiente" if f["fecha"] >= pdb.hoy().isoformat() else "sin")
        g["dias"][dia] = estado
        g["planeados"] += 1
        g["hechos"] += VALORES[f["verificado"]][2] if f["verificado"] else 0
    filas_grid = []
    for g in grid.values():
        g["pct"] = round(100 * g["hechos"] / max(g["planeados"], 1))
        filas_grid.append(g)
    filas_grid.sort(key=lambda g: g["pct"])
    progreso = obj.progreso_semana(domingo)
    despertares = [{"fecha": f["fecha"], "meta": f["hora"], "real": f.get("hora_real")}
                   for f in filas if f["clave"] == "despertar"]
    pasados = [f for f in verificables if f["fecha"] < pdb.hoy().isoformat() or f["verificado"]]
    sin_verificar = sum(1 for f in pasados if not f["verificado"])
    puntaje = round(100 * sum(VALORES[f["verificado"]][2] if f["verificado"] else 0 for f in pasados) / max(len(pasados), 1))
    mensajes = []
    for p in progreso:
        if p["nombre"] in MENSAJES_BAJOS and p["pct"] < 60 and p["meta"]:
            num = lambda x: int(x) if float(x).is_integer() else round(x, 1)
            mensajes.append(MENSAJES_BAJOS[p["nombre"]].format(h=num(p["hecho"]), m=num(p["meta"])))
    superados = [p for p in progreso if p.get("superado")]
    logros = [f"🌟 {p['nombre']}: ¡meta superada! ({p['texto']})" for p in superados] + \
             [f"🏆 {p['nombre']}: ¡cumplido!" for p in progreso if p["estado"] == "cumplido" and not p.get("superado")]
    return {"lunes": lunes.isoformat(), "domingo": domingo.isoformat(), "puntaje": puntaje,
            "sin_verificar": sin_verificar, "grid": filas_grid, "objetivos": progreso, "despertares": despertares,
            "mensajes": mensajes, "logros": logros, "superados": len(superados), "niveles": niveles(), "tema": tema_aprendizaje(),
            "historial": pdb.ajuste("historial_niveles") or {}, "analisis": pdb.ajuste(f"analisis:{lunes.isoformat()}"),
            "visto": bool(pdb.ajuste(f"resumen_visto:{lunes.isoformat()}"))}


def resumen_texto(r: dict) -> str:
    lineas = [f"📊 Resumen de la semana ({date.fromisoformat(r['lunes']):%d/%m}–{date.fromisoformat(r['domingo']):%d/%m}): "
              f"{r['puntaje']} %"]
    for g in sorted(r["grid"], key=lambda g: -g["pct"]):
        celdas = "".join({"si": "✅", "parcial": "🟡", "no": "❌", "sin": "⬜", "pendiente": "·"}.get(x, " ")
                         if x else "·" for x in g["dias"])
        lineas.append(f"{g['emoji']} {g['titulo'][:22]:22} {celdas} {g['pct']}%")
    if r["sin_verificar"]:
        lineas.append(f"\n⬜ {r['sin_verificar']} sin verificar. Sin datos no puedo ajustar bien, señor.")
    lineas += [""] + r["logros"] + r["mensajes"]
    return "\n".join(lineas)


async def cierre_semanal(notificar) -> str:
    """Domingo 20:30: evalúa la semana, ajusta niveles, arma la siguiente y envía el resumen."""
    hoy = pdb.hoy()
    lunes = lunes_de(hoy)
    cambios = evaluar_niveles(lunes)
    r = resumen_semana(lunes)
    analisis = ""
    from . import finanzas_service
    fin_texto, fin_datos = await finanzas_service.seccion_semana(lunes)
    try:
        from . import ai_service
        prompt = ("Resultados de mi semana con el horario (porcentajes por actividad, despertares y mensajes):\n"
                  f"{json.dumps({k: r[k] for k in ('puntaje', 'grid', 'despertares', 'mensajes')}, ensure_ascii=False)}\n"
                  f"Cambios de nivel: {cambios}\n"
                  f"Finanzas de la semana: {json.dumps(fin_datos, ensure_ascii=False) if fin_datos else 'sin datos'}\n\n"
                  "Escribe mi análisis semanal: 1) qué salió bien (concreto), 2) el patrón principal que me hizo "
                  "fallar, 3) dos ajustes concretos para la próxima semana (incluye uno de finanzas si hay datos), "
                  "4) una frase final que me motive, recordando por quién lo hago (mi familia). Máximo 130 "
                  "palabras, sin markdown.")
        resp = await ai_service._claude_llamar(max_tokens=350, system=ai_service.PERSONALIDAD,
                                               messages=[{"role": "user", "content": prompt}])
        analisis = "".join(b.text for b in resp.content if b.type == "text").strip()
        pdb.guardar_ajuste(f"analisis:{lunes.isoformat()}", analisis)
    except Exception as e:
        print(f"⚠️ Análisis semanal con IA: {e}")
    plan = await armar_semana(lunes + timedelta(days=7))
    texto = resumen_texto(r)
    if fin_texto:
        texto += "\n\n" + fin_texto
    if cambios:
        texto += "\n\n" + "\n".join(cambios)
    if analisis:
        texto += "\n\n🧠 " + analisis
    await notificar(texto + "\n\n👉 Véalo completo en Jarvis → Semana.", None)
    await notificar(plan, [[{"texto": "👍 Aprobado", "data": "nada"}]])
    return texto


# ════════════════════════════════════════════════════════════
#  El día a día: texto del horario, revisión de las 8 p. m., calendario de las 10 p. m.
# ════════════════════════════════════════════════════════════

DIAS_NOMBRE = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES_NOMBRE = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
                "octubre", "noviembre", "diciembre"]
# Objetivos semanales que se repasan cada noche
SEMANALES = [("gimnasio", "Gimnasio"), ("cicla_trote", "Trote o cicla"), ("datacamp", "DataCamp"),
             ("versatil", "Aprender algo nuevo"), ("almuerzo", "Ayudar con el almuerzo"), ("aseo", "Aseo")]


def duracion_txt(minutos: int) -> str:
    h, m = divmod(int(minutos), 60)
    return f"{h} h {m} min" if h and m else (f"{h} h" if h else f"{m} min")


def fecha_txt(d: date) -> str:
    return f"{DIAS_NOMBRE[d.weekday()]} {d.day} de {MESES_NOMBRE[d.month - 1]}"


def bloques_del_dia(fecha: date) -> list[dict]:
    return pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND origen IN ('plan', 'extra') "
                     "AND estado NOT IN ('reemplazado') ORDER BY hora, id", (fecha.isoformat(),))


def horario_dia_texto(fecha: date, encabezado: str | None = None) -> str:
    filas = [f for f in bloques_del_dia(fecha) if f["clave"] not in ("revision", "verificacion", "plan_semanal")]
    td = tipo_dia(fecha)
    marca = {"festivo": " (festivo)", "vacaciones": " (vacaciones)", "descanso": " (descanso)",
             "libre": " (sin trabajo)"}.get(td, "")
    lineas = [encabezado or f"🗓️ Horario del {fecha_txt(fecha)}{marca}:"]
    listas = []
    for f in filas:
        if f["tipo"] == "lista":
            listas.append(f"{f['emoji']} {f['titulo']}")
            continue
        if f["estado"] == "omitido":
            continue
        dur = "" if f["clave"] in ("despertar",) else f" ({duracion_txt(f['duracion'])})"
        sangria = "   ↳ " if f["tipo"] == "reunion" else ""
        nota = ""
        lineas.append(f"{sangria}{h12(f['hora'])} · {f['emoji']} {f['titulo']}{dur}{nota}")
    if listas:
        lineas.append("Sin hora: " + " · ".join(listas))
    lineas.append("🌙 8:00 p. m. revisión · 9:00 p. m. cumplimiento · 9:30 p. m. a la cama")
    return "\n".join(lineas)


def estado_semanales(ref: date) -> list[dict]:
    """Cuánto lleva de cada objetivo semanal y si está programado `ref` (mañana)."""
    progreso = {p["nombre"]: p for p in obj.progreso_semana(ref)}
    manana = {f["clave"] for f in bloques_del_dia(ref)}
    res = []
    for clave, nombre in SEMANALES:
        p = progreso.get(nombre)
        if not p:
            continue
        claves = ("aseo_sencillo", "aseo_general") if clave == "aseo" else (clave,)
        res.append({"clave": clave, "nombre": nombre, "texto": p["texto"], "pct": p.get("pct", 0),
                    "estado": p.get("estado"), "programado": any(c in manana for c in claves)})
    return res


async def revision_nocturna() -> dict:
    """8 p. m.: arma (o rehace) el horario de mañana y lo presenta para revisarlo."""
    hoy = pdb.hoy()
    manana = hoy + timedelta(days=1)
    await armar_semana(manana)
    pdb.guardar_ajuste("revision_pendiente", manana.isoformat())
    partes = [horario_dia_texto(manana, f"🌙 Señor, este es su horario de mañana, {fecha_txt(manana)}:")]
    botones: list = []

    # Objetivos de la semana (antes de cada horario)
    est = estado_semanales(manana)
    if est and manana.weekday() != 0:                       # el lunes arranca semana nueva
        lineas = ["\n📊 Así va la semana:"]
        for e in est:
            marca = "📅 mañana" if e["programado"] else ("✅" if e["pct"] >= 100 else "· no está mañana")
            lineas.append(f"  {e['nombre']}: {e['texto']} {marca}")
            if not e["programado"] and e["pct"] < 100 and e["clave"] in ("almuerzo", "gimnasio", "datacamp", "versatil"):
                botones.append([{"texto": f"➕ Programar {e['nombre'].lower()} mañana",
                                 "data": f"chat:programa {e['nombre'].lower()} mañana"}])
        partes.append("\n".join(lineas))

    # Diciembre: gimnasio temprano si mañana no hay reuniones en la mañana
    if manana.month == 12 and tipo_dia(manana) == "laboral" and not pdb.ajuste(f"gym_manana:{manana.isoformat()}"):
        gym = pdb.fila("SELECT hora FROM bloques_dia WHERE fecha = ? AND clave = 'gimnasio'", (manana.isoformat(),))
        reuniones_manana = [r for r in (await asyncio.to_thread(_ocupado_trabajo, manana, manana)).get(
            manana.isoformat(), []) if r[0] < _m("12:00")]
        if gym and _m(gym["hora"]) >= _m("12:00") and not reuniones_manana:
            partes.append("\n🏋️ Mañana no tiene reuniones en la mañana. ¿Hacemos el gimnasio temprano "
                          "(8:00 a. m.) y el trabajo después?")
            botones.insert(0, [{"texto": "🏋️ Sí, gimnasio temprano", "data": "chat:gimnasio temprano mañana"}])

    # Motivación para levantarse
    desp = pdb.fila("SELECT hora, hora_real FROM bloques_dia WHERE fecha = ? AND clave = 'despertar'", (hoy.isoformat(),))
    if desp and desp.get("hora_real") and _m(desp["hora_real"]) - _m(desp["hora"]) > 15:
        meta = max(_m(desp["hora"]), _m(desp["hora_real"]) - 15)
        partes.append(f"\n⏰ Hoy se levantó a las {h12(desp['hora_real'])}. Meta pequeña para mañana: "
                      f"{h12(meta)}, 15 minutos antes. Le aviso a la hora y otra vez a los 10 minutos.")

    botones.append([{"texto": "🏡 Mañana: tarde en familia", "data": "chat:mañana en la tarde comparto en familia"}])
    partes.append("\n¿Lo dejamos así? Si tiene algo extra (diligencias, decoración, visitas…), dígamelo y lo "
                  "acomodo. A las 10:00 p. m. lo guardo en su calendario.")
    botones.append([{"texto": "✅ Está bien", "data": "chat:el horario de mañana está bien"},
                    {"texto": "✏️ Cambiar algo", "data": "chat:quiero cambiar el horario de mañana"}])
    return {"texto": "\n".join(partes), "botones": botones}


async def guardar_calendario_manana():
    """10 p. m.: guarda en Google Calendar el horario de mañana (con los cambios que haya pedido)."""
    manana = pdb.hoy() + timedelta(days=1)
    try:                                         # antes de escribirlo: sin cruces y cada cosa en su ventana
        from . import horario_reglas
        horario_reglas.ordenar_dia(manana)
    except Exception as e:
        print(f"⚠️ No pude ordenar el horario de mañana: {e!r}")
    n = await sincronizar_dia(manana)
    pdb.guardar_ajuste("revision_pendiente", None)
    if n is not None and n < 0:
        return f"⚠️ No pude guardar el horario de mañana en Google Calendar.\n{estado_calendario(manana)}"
    print(f"🗓️ Calendario de mañana guardado ({n} bloques)")


# ── Cumplimiento: rachas ──

def racha(clave: str, fecha: date) -> int:
    """Días seguidos cumpliendo esa actividad (solo cuentan los días en que estaba programada)."""
    filas = pdb.filas("SELECT fecha, verificado FROM bloques_dia WHERE clave = ? AND fecha <= ? AND fecha >= ? "
                      "AND origen IN ('plan', 'extra') AND (clave != 'trabajo' OR verificar = 'noche') "
                      "ORDER BY fecha DESC", (clave, fecha.isoformat(), (fecha - timedelta(days=90)).isoformat()))
    n, vistos = 0, set()
    for f in filas:
        if f["fecha"] in vistos:
            continue
        vistos.add(f["fecha"])
        if f["verificado"] == "si":
            n += 1
        elif f["fecha"] == fecha.isoformat() and not f["verificado"]:
            continue                                   # hoy aún sin marcar: no rompe la racha
        else:
            break
    return n


NOMBRE_CUMPLIMIENTO = {"trabajo": "Laboral", "gimnasio": "Ejercicio (gimnasio)", "cicla_trote": "Trote o cicla",
                       "aseo_sencillo": "Aseo", "aseo_general": "Aseo general", "datacamp": "DataCamp",
                       "biblia": "Lectura bíblica", "misa_jueves": "Misa", "misa_domingo": "Misa",
                       "ingles": "Inglés", "versatil": "Aprendizaje versátil", "almuerzo": "Ayudar a mamá",
                       "loza": "Loza", "despertar": "Despertar a tiempo", "sacha": "Sacar a Sacha",
                       "familia": "Tiempo en familia", "lectura": "Lectura de la tarde", "guitarra": "Guitarra",
                       "piano": "Piano", "tarde_familia": "Tarde en familia"}


REGLAS_HORARIO = 5               # súbalo cuando cambien las reglas de ventanas: rehace la semana al arrancar


async def preparar_al_iniciar():
    """Si esta semana aún no tiene plan (primera vez o semana nueva), lo arma desde hoy."""
    hoy = pdb.hoy()
    domingo = lunes_de(hoy) + timedelta(days=6)
    hay = pdb.fila("SELECT id FROM bloques_dia WHERE origen = 'plan' AND fecha BETWEEN ? AND ? LIMIT 1",
                   (hoy.isoformat(), domingo.isoformat()))
    if hay and pdb.ajuste("reglas_horario") != REGLAS_HORARIO and hoy < domingo:
        # Reglas nuevas (ventanas, descanso 7:30 p. m., fines de semana): se rehace lo que queda de la semana
        # desde mañana (lo que el señor puso a mano se conserva). Hoy lo corrige horario_reglas.ordenar_dia.
        await armar_semana(hoy + timedelta(days=1), avisar=False)
        print("🗓️ Horario del resto de la semana rehecho con las reglas nuevas")
    if hay:
        pdb.guardar_ajuste("reglas_horario", REGLAS_HORARIO)
    if not pdb.ajuste(f"cal_guardado:{hoy.isoformat()}") and hay:
        asyncio.create_task(sincronizar_dia(hoy))              # el día de hoy siempre va al calendario
    if not hay:
        texto = await armar_semana(hoy)
        asyncio.create_task(sincronizar_dia(hoy))
        print("🗓️ Horario de la semana armado")
        from . import horario_service
        await horario_service._avisar("🗓️ Armé su horario para lo que queda de la semana:\n" + texto, [],
                                      tipo="notificacion")
