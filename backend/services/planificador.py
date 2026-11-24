"""
backend/services/planificador.py — Horario automático de Jarvis (Fase 12)

Cómo funciona
  1. PLANTILLA (backend/data/plantilla_horario.json): anclas fijas (despertar, Biblia, misa, cama…)
     y actividades flexibles con ventanas y días preferidos (gimnasio, inglés, DataCamp…).
  2. Cada domingo a las 20:30 (o al pedirlo) Jarvis arma la semana de lunes a domingo: pone las
     anclas, lee cuándo estás ocupado en el calendario del trabajo y acomoda lo flexible en los huecos.
     Escribe todo en Google Calendar (calendario «Jarvis») y en la tabla bloques_dia.
  3. Cada 5 minutos revisa el calendario del trabajo: si aparece una reunión encima de un bloque, lo
     mueve; si se cancela una, propone adelantar algo.
  4. Cada noche (21:00) llega la verificación: ✅ / ½ / ❌ por cada actividad. Lo que no verifiques
     queda «sin verificar»: el plan sigue igual y Jarvis te lo recuerda.
  5. NIVELES: arrancas en ~60 % de tu meta. Dos semanas ≥85 % → sube un paso. Dos semanas <50 % → baja.
  6. PERIODOS: vacaciones (sin trabajo, se mantienen los objetivos), descanso (solo lo esencial) y
     festivos de Colombia (horario de fin de semana).
"""
import asyncio
import json
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path

from . import objetivos_service as obj
from . import productividad_db as pdb

DATA = Path(__file__).resolve().parents[1] / "data"
ARCHIVO_PLANTILLA = DATA / "plantilla_horario.json"
VERSION_PLANTILLA = 2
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
    "actividades": [
        {"clave": "despertar", "titulo": "Despertar", "emoji": "⏰", "tipo": "ancla", "dias": [0, 1, 2, 3, 4, 5, 6],
         "hora": "nivel:despertar", "duracion": 5, "objetivo": "Despertar a la hora", "verificar": "inicio",
         "color": "salud", "esencial": True},
        {"clave": "trote", "titulo": "Trote", "emoji": "🏃", "tipo": "ancla", "dias": [1, 3], "hora": "07:00",
         "duracion": 30, "objetivo": "Trotar", "verificar": "noche", "color": "ejercicio",
         "minima": "15 min de trote o caminata rápida"},
        {"clave": "biblia", "titulo": "Biblia y oración", "emoji": "📖", "tipo": "ancla", "dias": [0, 1, 2, 3, 4, 5, 6],
         "hora": "despertar+5", "duracion": 10, "objetivo": "Lectura bíblica / oración", "verificar": "noche",
         "color": "fe", "esencial": True, "minima": "Un versículo y un padrenuestro"},
        {"clave": "ingles", "titulo": "Inglés", "emoji": "🇬🇧", "tipo": "flexible", "dias": [0, 1, 2, 3, 4, 5, 6],
         "duracion": "nivel:ingles", "objetivo": "Inglés", "verificar": "noche", "color": "estudio", "modo": "estudio",
         "ventanas": {"laboral": [["08:00", "12:00"], ["13:00", "17:00"], ["20:00", "21:00"]],
                      "finde": [["10:30", "12:30"], ["15:00", "19:00"]]},
         "preferida": {"laboral": "08:00", "finde": "10:30"}, "minima": "10 min de inglés", "esencial": True},
        {"clave": "gimnasio", "titulo": "Gimnasio", "emoji": "🏋️", "tipo": "semanal", "veces": 3,
         "dias_pref": [0, 2, 4], "dias_respaldo": [1, 3, 5], "duracion": 120, "objetivo": "Gimnasio",
         "verificar": "noche", "color": "ejercicio", "modo": "ejercicio",
         "ventanas": {"laboral": [["15:00", "18:00"], ["08:00", "10:00"]], "finde": [["15:00", "18:00"]]},
         "preferida": {"laboral": "15:00", "finde": "15:00"},
         "plan_b": "30 min de trote o rutina en casa", "minima": "30 min de trote o rutina en casa"},
        {"clave": "datacamp", "titulo": "DataCamp", "emoji": "📊", "tipo": "semanal", "veces": "nivel:datacamp",
         "dias_pref": [0, 1, 2, 4], "dias_respaldo": [3, 5], "duracion": 60, "objetivo": "DataCamp",
         "verificar": "noche", "color": "estudio", "modo": "estudio",
         "ventanas": {"laboral": [["20:00", "21:00"], ["09:00", "17:00"]], "finde": [["10:30", "12:30"]]},
         "preferida": {"laboral": "20:00", "finde": "10:30"}, "minima": "1 ejercicio de DataCamp"},
        {"clave": "versatil", "titulo": "Aprendizaje: {tema}", "emoji": "🧠", "tipo": "semanal",
         "veces": "nivel:versatil", "dias_pref": [5, 6, 3], "dias_respaldo": [4], "duracion": 60,
         "objetivo": "Aprender algo nuevo", "verificar": "noche", "color": "crecimiento", "modo": "estudio",
         "ventanas": {"laboral": [["20:00", "21:00"]], "finde": [["16:00", "19:00"]]},
         "preferida": {"laboral": "20:00", "finde": "16:00"}, "minima": "15 min del tema"},
        {"clave": "almuerzo", "titulo": "Ayudar con el almuerzo", "emoji": "🍲", "tipo": "semanal", "veces": 2,
         "dias_pref": [0, 1, 2, 3, 4], "dias_respaldo": [5], "duracion": 90, "objetivo": "Ayudar con el almuerzo",
         "verificar": "noche", "color": "familia", "requiere_libre": True, "ventana_estricta": True,
         "ventanas": {"laboral": [["10:00", "12:00"]], "finde": [["10:30", "12:00"]]},
         "preferida": {"laboral": "10:00", "finde": "10:30"}, "minima": "30 min ayudando a picar o servir"},
        {"clave": "loza", "titulo": "Lavar la loza", "emoji": "🧽", "tipo": "semanal", "veces": 4,
         "dias_pref": [0, 1, 2, 4], "dias_respaldo": [5, 6, 3], "duracion": 15, "objetivo": "Lavar la losa",
         "verificar": "noche", "color": "hogar",
         "ventanas": {"laboral": [["13:30", "14:30"], ["19:30", "20:00"]], "finde": [["13:30", "14:30"]]},
         "preferida": {"laboral": "13:30", "finde": "13:30"}},
        {"clave": "aseo_sencillo", "titulo": "Aseo sencillo", "emoji": "🧹", "tipo": "ancla", "dias": [2],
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
        {"clave": "verificacion", "titulo": "Verificación del día", "emoji": "✅", "tipo": "ancla",
         "dias": [0, 1, 2, 3, 4, 5, 6], "hora": "21:00", "duracion": 10, "color": "sistema", "esencial": True},
        {"clave": "plan_semanal", "titulo": "Resumen y plan de la semana", "emoji": "🗓️", "tipo": "ancla",
         "dias": [6], "hora": "20:30", "duracion": 20, "color": "sistema", "esencial": True, "sin_aviso": True},
        {"clave": "cama", "titulo": "A la cama: celular fuera y libro", "emoji": "🛏️", "tipo": "ancla",
         "dias": [0, 1, 2, 3, 4, 5, 6], "hora": "21:30", "duracion": "nivel:libro", "objetivo": "Leer un libro",
         "verificar": "manana", "color": "salud", "esencial": True, "minima": "Aunque sea una página"},
    ],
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
        # v2: loza después del almuerzo (13:30) y almuerzo solo en días con la mañana libre
        nuevas = {a["clave"]: a for a in PLANTILLA["actividades"]}
        p["actividades"] = [nuevas[a["clave"]] if a["clave"] in ("loza", "almuerzo") else a for a in p["actividades"]]
        p["version"] = VERSION_PLANTILLA
        ARCHIVO_PLANTILLA.write_text(json.dumps(p, ensure_ascii=False, indent=2), encoding="utf-8")
        print("🗓️ plantilla_horario.json actualizada (loza 13:30, almuerzo flexible)")
    return p


def niveles() -> dict:
    return {**NIVELES_INICIALES, **(pdb.ajuste("niveles") or {})}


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
                      ("color", "TEXT DEFAULT ''"), ("origen", "TEXT DEFAULT ''"), ("hora_real", "TEXT")]:
        try:
            pdb.ejecutar(f"ALTER TABLE bloques_dia ADD COLUMN {col} {tipo}")
        except Exception:
            pass                                     # ya existe
    if pdb.ajuste("planificador_migrado") != 1:
        _migrar_objetivos()
        # El bloque fijo de inglés de la Fase 6.5 ahora lo maneja el planificador
        pdb.ejecutar("UPDATE bloques SET activo = 0 WHERE titulo = 'Inglés' AND hora = '08:00'")
        pdb.guardar_ajuste("planificador_migrado", 1)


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


def tipo_dia(d: date) -> str:
    dentro = [p for p in periodos() if p["desde"] <= d.isoformat() <= p["hasta"]]
    if dentro:                       # si se cruzan (descanso dentro de vacaciones) gana el más corto
        return min(dentro, key=lambda p: (date.fromisoformat(p["hasta"]) - date.fromisoformat(p["desde"])).days)["tipo"]
    if _festivo(d):
        return "festivo"
    return {5: "sabado", 6: "domingo"}.get(d.weekday(), "laboral")


def _es_finde(td: str) -> bool:
    return td in ("sabado", "domingo", "festivo", "descanso")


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
    base = _m(niveles()["despertar"])
    if td in ("sabado", "festivo"):
        return base + 30
    if td == "domingo":
        return base + 60
    if td == "descanso":
        return base + 60
    if d.weekday() in (1, 3) and td in ("laboral", "vacaciones"):
        return min(base, _m("06:45"))                # martes y jueves: trote a las 7
    return base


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
    if preferida is not None:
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


def planear(desde: date, hasta: date, ocupado_trabajo: dict | None = None) -> list[dict]:
    """Devuelve los bloques planeados (sin guardar). Determinista: misma entrada → mismo plan."""
    acts = plantilla()["actividades"]
    trabajo = ocupado_trabajo if ocupado_trabajo is not None else _ocupado_trabajo(desde, hasta)
    tema = tema_aprendizaje()
    dias = [desde + timedelta(days=i) for i in range((hasta - desde).days + 1)]
    tipos = {d: tipo_dia(d) for d in dias}
    ocupado = {d: [] for d in dias}                                  # bloques de Jarvis
    reuniones = {d: list(trabajo.get(d.isoformat(), [])) for d in dias}
    plan: list[dict] = []

    def poner(a: dict, d: date, ini: int, dur: int, nota: str = ""):
        plan.append({"fecha": d.isoformat(), "clave": a["clave"], "titulo": a["titulo"].replace("{tema}", tema),
                     "emoji": a.get("emoji", ""), "hora": _hhmm(ini), "duracion": dur, "tipo": a["tipo"],
                     "objetivo": a.get("objetivo"), "verificar": a.get("verificar"), "modo": a.get("modo"),
                     "color": a.get("color", ""), "minima": a.get("minima", ""), "nota": nota})
        if a["tipo"] != "lista" and dur:
            ocupado[d].append((ini, ini + dur))

    def aplica(a: dict, d: date) -> bool:
        td = tipos[d]
        if td == "descanso" and not a.get("esencial"):
            return False
        if a["clave"] == "aseo_general" and td != "sabado":
            return False
        return True

    # 1) Anclas y lista
    for d in dias:
        td = tipos[d]
        desp = _hora_despertar(d, td)
        for a in acts:
            if a["tipo"] not in ("ancla", "lista") or d.weekday() not in a.get("dias", []) or not aplica(a, d):
                continue
            if a["clave"] == "trote" and td not in ("laboral", "vacaciones"):
                continue
            if a["tipo"] == "lista":
                poner(a, d, 0, 0)
                continue
            dur = _valor(a["duracion"], d, td)
            if a["hora"] == "nivel:despertar":
                ini = desp
            elif a["hora"].startswith("despertar+"):
                trote = d.weekday() in (1, 3) and td in ("laboral", "vacaciones")
                ini = (_m("07:30") + 5) if trote else desp + int(a["hora"].split("+")[1])
            else:
                ini = _m(a["hora"])
            poner(a, d, ini, dur)

    # 2) Semanales (gimnasio, DataCamp, aprendizaje, almuerzo, loza): antes que el inglés, que es más flexible
    for a in acts:
        if a["tipo"] != "semanal":
            continue
        veces = int(_valor(a["veces"], dias[0], tipos[dias[0]]))
        # En semanas parciales (se arma un miércoles) se escala la meta
        validos = [d for d in dias if aplica(a, d)]
        if len(validos) < 7:
            veces = round(veces * len(validos) / 7) if veces else 0
        pref_dias = a.get("dias_pref", [])
        orden = sorted([d for d in dias if d.weekday() in pref_dias], key=lambda d: pref_dias.index(d.weekday()))
        if a.get("requiere_libre"):            # almuerzo: primero los días sin reuniones en la mañana
            orden.sort(key=lambda d: sum(1 for x, y in reuniones[d] if x < _m("12:30") and y > _m("09:30")))
        resp = a.get("dias_respaldo", [])
        orden += sorted([d for d in dias if d.weekday() in resp], key=lambda d: resp.index(d.weekday()))
        puestos = 0
        for d in orden:
            if puestos >= veces:
                break
            td = tipos[d]
            if not aplica(a, d) or any(p["fecha"] == d.isoformat() and p["clave"] == a["clave"] for p in plan):
                continue
            clase = "finde" if _es_finde(td) else "laboral"
            ventanas = a["ventanas"][clase]
            if a["clave"] == "gimnasio" and td == "vacaciones":
                ventanas = [["08:00", "10:00"], *ventanas]
            dur = _valor(a["duracion"], d, td)
            pref = _m(a["preferida"][clase]) if a.get("preferida") else None
            t = _hueco(ocupado[d], ventanas, dur, pref, _hora_despertar(d, td) + 20, reuniones=reuniones[d])
            if t is not None:
                poner(a, d, t, dur)
                puestos += 1
        if puestos < veces:
            plan.append({"fecha": None, "clave": a["clave"], "faltan": veces - puestos,
                         "titulo": a["titulo"].replace("{tema}", tema)})

    # 3) Flexibles diarios (inglés): ocupa lo que quede libre
    for d in dias:
        td = tipos[d]
        for a in acts:
            if a["tipo"] != "flexible" or d.weekday() not in a.get("dias", []) or not aplica(a, d):
                continue
            clase = "finde" if _es_finde(td) else "laboral"
            dur = _valor(a["duracion"], d, td)
            if td == "descanso":
                dur = 10
            pref = _m(a["preferida"][clase]) if a.get("preferida") else None
            despierto = _hora_despertar(d, td) + 20             # nunca antes de levantarse y orar
            t = _hueco(ocupado[d], a["ventanas"][clase], dur, pref, despierto, reuniones=reuniones[d])
            if t is None:                                        # día lleno: cualquier hueco entre 7 y 21:30
                t = _hueco(ocupado[d], [["07:00", "21:30"]], dur, None, despierto, reuniones=reuniones[d])
            if t is not None:
                poner(a, d, t, dur)

    return sorted(plan, key=lambda p: (p["fecha"] or "9999", p["hora"] if p.get("hora") else "99:99"))


def _objetivo_id(nombre: str | None) -> int | None:
    if not nombre:
        return None
    o = pdb.fila("SELECT id FROM objetivos WHERE nombre = ? AND activo = 1", (nombre,))
    return o["id"] if o else None


def guardar(plan: list[dict], desde: date, hasta: date) -> dict:
    """Reemplaza lo planeado (pendiente) de esas fechas. Lo ya hecho o verificado se conserva."""
    viejos = pdb.filas("SELECT * FROM bloques_dia WHERE origen = 'plan' AND fecha BETWEEN ? AND ? "
                       "AND estado IN ('pendiente', 'pospuesto', 'reprogramado') AND COALESCE(verificado, '') = ''",
                       (desde.isoformat(), hasta.isoformat()))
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
            "clave, tipo, emoji, minima, color, origen, verificado) VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?,?, 'plan', '')",
            (p["fecha"], p["titulo"], _objetivo_id(p.get("objetivo")), p["hora"], p["hora"], p["duracion"],
             p.get("modo"), p["clave"], p["tipo"], p.get("emoji", ""), p.get("minima", ""), p.get("color", "")))
        nuevos.append(bid)
    return {"nuevos": nuevos, "faltantes": faltantes, "eventos_borrar": eventos_borrar}


async def sincronizar_eventos(ids: list[int] | None = None, borrar: list[str] | None = None):
    """Escribe en Google Calendar los bloques indicados (en segundo plano)."""
    from . import gcal

    def _hacer():
        for e in borrar or []:
            gcal.borrar_evento(e)
        for bid in ids or []:
            bd = pdb.fila("SELECT * FROM bloques_dia WHERE id = ?", (bid,))
            if not bd or bd.get("tipo") == "lista":
                continue
            try:
                eid = gcal.guardar_evento(bd)
                pdb.ejecutar("UPDATE bloques_dia SET evento_id = ? WHERE id = ?", (eid, bid))
            except Exception as e:
                print(f"⚠️ No pude escribir «{bd['titulo']}» en Google Calendar: {e}")
                return
    try:
        await asyncio.to_thread(_hacer)
    except Exception as e:
        print(f"⚠️ Sincronizando calendario: {e}")


async def armar_semana(desde: date | None = None, avisar: bool = True) -> str:
    """Arma (o rehace) desde `desde` hasta el domingo de esa semana."""
    hoy = pdb.hoy()
    desde = desde or hoy
    hasta = lunes_de(desde) + timedelta(days=6)
    trabajo = await asyncio.to_thread(_ocupado_trabajo, desde, hasta)
    plan = planear(desde, hasta, trabajo)
    r = guardar(plan, desde, hasta)
    pdb.guardar_ajuste(f"ocupado:{hoy.isoformat()}", trabajo.get(hoy.isoformat(), []))
    asyncio.create_task(sincronizar_eventos(r["nuevos"], r["eventos_borrar"]))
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
        clave_txt = ", ".join(f"{f['emoji']}{f['hora']}" for f in del_dia if f["clave"] in claves)
        td = tipo_dia(d)
        marca = {"festivo": " (festivo)", "vacaciones": " (vacaciones)", "descanso": " (descanso)"}.get(td, "")
        lineas.append(f"{dias[d.weekday()]} {d:%d}{marca}: ⏰{desp} · {clave_txt or 'anclas'}")
        d += timedelta(days=1)
    n = niveles()
    lineas.append(f"\n📈 Niveles: despertar {n['despertar']} · inglés {n['ingles']} min · DataCamp {n['datacamp']} h · "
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

    pendientes = pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND origen = 'plan' AND tipo != 'ancla' "
                           "AND tipo != 'lista' AND estado IN ('pendiente', 'pospuesto', 'reprogramado') ORDER BY hora",
                           (hoy.isoformat(),))
    for b in pendientes:
        ini = _m(b["hora"])
        if any(not _libre([(x - COLCHON, y + COLCHON)], ini, ini + b["duracion"]) for x, y in nuevas):
            nueva = _hueco_hoy(b, actual)
            if nueva is not None:
                pdb.ejecutar("UPDATE bloques_dia SET hora = ?, estado = 'reprogramado', avisos = 0, preaviso = 0 "
                             "WHERE id = ?", (_hhmm(nueva), b["id"]))
                movidos.append(f"{b['emoji']} {b['titulo']}: {b['hora']} → {_hhmm(nueva)}")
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
                        + ", ".join(f"{_hhmm(a)}–{_hhmm(b)}" for a, b in nuevas) + "). No choca con su plan.", None)
    for a, b in liberadas:
        candidato = next((p for p in pendientes if _m(p["hora"]) > b and p["duracion"] <= (b - max(a, ahora_m))), None)
        if candidato:
            await notificar(f"🟢 Se liberó de {_hhmm(max(a, ahora_m))} a {_hhmm(b)} (cancelaron una reunión). "
                            f"¿Adelantamos {candidato['titulo']} (está a las {candidato['hora']})?",
                            [[{"texto": f"⏩ Sí, a las {_hhmm(max(a, ahora_m))}",
                               "data": f"blq:{candidato['id']}:mover:{_hhmm(max(a, ahora_m)).replace(':', '')}"},
                              {"texto": "No, así está bien", "data": "nada"}]])
        else:
            await notificar(f"🟢 Se liberó de {_hhmm(max(a, ahora_m))} a {_hhmm(b)}. Buen momento para adelantar "
                            "lo más atrasado de la semana.", None)


def reubicar_en_semana(b: dict) -> str | None:
    """Actividad semanal (almuerzo, gimnasio, DataCamp…) que hoy no cabe: la pasa a otro día de esta semana
    con hueco libre (sin reuniones) en su ventana. Devuelve «jueves 10:00» o None."""
    a = next((x for x in plantilla()["actividades"] if x["clave"] == b["clave"]), None)
    if not a or a["tipo"] != "semanal":
        return None
    hoy = date.fromisoformat(b["fecha"])
    domingo = lunes_de(hoy) + timedelta(days=6)
    if hoy >= domingo:
        return None
    trabajo = _ocupado_trabajo(hoy + timedelta(days=1), domingo)
    nombres = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    d = hoy + timedelta(days=1)
    while d <= domingo:
        td = tipo_dia(d)
        ya = pdb.fila("SELECT id FROM bloques_dia WHERE fecha = ? AND clave = ? AND origen = 'plan'",
                      (d.isoformat(), b["clave"]))
        if not ya and (td != "descanso"):
            filas = pdb.filas("SELECT id, clave, hora, duracion FROM bloques_dia WHERE fecha = ? AND tipo != 'lista' "
                              "AND estado NOT IN ('omitido', 'reemplazado')", (d.isoformat(),))
            # El inglés (flexible diario) cede su lugar y se reacomoda después
            propios = [(_m(x["hora"]), _m(x["hora"]) + x["duracion"]) for x in filas if x["clave"] != "ingles"]
            clase = "finde" if _es_finde(td) else "laboral"
            pref = _m(a["preferida"][clase]) if a.get("preferida") else None
            t = _hueco(propios, a["ventanas"][clase], b["duracion"], pref, _hora_despertar(d, td) + 20,
                       trabajo.get(d.isoformat(), []))
            if t is not None:
                pdb.ejecutar("UPDATE bloques_dia SET fecha = ?, hora = ?, hora_plan = ?, estado = 'pendiente', "
                             "avisos = 0, preaviso = 0 WHERE id = ?", (d.isoformat(), _hhmm(t), _hhmm(t), b["id"]))
                for x in filas:
                    if x["clave"] == "ingles" and not _libre([(t, t + b["duracion"])], _m(x["hora"]), _m(x["hora"]) + x["duracion"]):
                        ing = next(y for y in plantilla()["actividades"] if y["clave"] == "ingles")
                        otros = propios + [(t, t + b["duracion"])]
                        ti = _hueco(otros, ing["ventanas"][clase], x["duracion"], None, _hora_despertar(d, td) + 20,
                                    trabajo.get(d.isoformat(), []))
                        if ti is not None:
                            pdb.ejecutar("UPDATE bloques_dia SET hora = ?, hora_plan = ? WHERE id = ?",
                                         (_hhmm(ti), _hhmm(ti), x["id"]))
                return f"{nombres[d.weekday()]} {_hhmm(t)}"
        d += timedelta(days=1)
    return None


def _hueco_hoy(b: dict, reuniones: list) -> int | None:
    a = next((x for x in plantilla()["actividades"] if x["clave"] == b["clave"]), None)
    hoy = pdb.hoy()
    ocupado = [(_m(x["hora"]), _m(x["hora"]) + x["duracion"]) for x in pdb.filas(
        "SELECT hora, duracion FROM bloques_dia WHERE fecha = ? AND id != ? AND tipo != 'lista' "
        "AND estado NOT IN ('omitido', 'reemplazado')", (hoy.isoformat(), b["id"]))]
    clase = "finde" if _es_finde(tipo_dia(hoy)) else "laboral"
    ventanas = (a or {}).get("ventanas", {}).get(clase) or [["08:00", "21:00"]]
    ahora_m = pdb.ahora().hour * 60 + pdb.ahora().minute + 5
    t = _hueco(ocupado, ventanas, b["duracion"], None, ahora_m, list(reuniones))
    if t is None and (a or {}).get("modo") == "estudio":
        # Solo el estudio puede irse a cualquier hora; gimnasio (de noche es peligroso) y almuerzo no
        t = _hueco(ocupado, [["08:00", "21:00"]], b["duracion"], None, ahora_m, list(reuniones))
    return t


# ════════════════════════════════════════════════════════════
#  Verificación (noche) y check-ins (mañana / cama)
# ════════════════════════════════════════════════════════════

VALORES = {"si": ("✅", "hecho", 1.0), "parcial": ("🟡", "parcial", 0.5), "no": ("❌", "omitido", 0.0)}


def items_por_verificar(fecha: date | None = None) -> list[dict]:
    fecha = fecha or pdb.hoy()
    filas = pdb.filas("SELECT * FROM bloques_dia WHERE fecha = ? AND origen = 'plan' ORDER BY hora", (fecha.isoformat(),))
    acts = {a["clave"]: a for a in plantilla()["actividades"]}
    res = []
    for f in filas:
        a = acts.get(f["clave"], {})
        if a.get("verificar") not in ("noche", "inicio"):
            continue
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
    """Mensaje de verificación con botones (Telegram) y datos (app)."""
    fecha = fecha or pdb.hoy()
    items = items_por_verificar(fecha)
    if not items:
        return {"texto": "Hoy no hay nada por verificar.", "botones": [], "items": [], "completo": True}
    pend = [i for i in items if not i.get("verificado")]
    lineas = [f"✅ Verificación del {fecha:%d/%m}. Toque cómo le fue en cada una:"]
    for i in items:
        icono = VALORES[i["verificado"]][0] if i.get("verificado") else "⬜"
        hora = "" if i["tipo"] == "lista" or i["titulo"] == "Libro anoche" else f" {i['hora']}"
        lineas.append(f"{icono} {i['emoji']} {i['titulo']}{hora}")
    botones = []
    for i in pend:
        corto = i["titulo"][:18]
        botones.append([{"texto": f"✅ {i['emoji']} {corto}", "data": f"ver:{i['id']}:si"},
                        {"texto": "½", "data": f"ver:{i['id']}:parcial"},
                        {"texto": "❌", "data": f"ver:{i['id']}:no"}])
    if len(pend) > 1:
        botones.append([{"texto": "✔️ Todo lo demás lo hice", "data": f"ver:todo:{fecha.isoformat()}"}])
    return {"texto": "\n".join(lineas), "botones": botones, "completo": not pend,
            "items": [{"id": i["id"], "titulo": i["titulo"], "emoji": i["emoji"], "hora": i["hora"],
                       "verificado": i.get("verificado") or "", "minima": i.get("minima", "")} for i in items]}


def verificar_todo(fecha: date) -> None:
    for i in items_por_verificar(fecha):
        if not i.get("verificado"):
            verificar(i["id"], "si")


def cierre_del_dia(fecha: date | None = None) -> str:
    """Puntaje del día + lo que va en riesgo esta semana + motivación."""
    fecha = fecha or pdb.hoy()
    items = items_por_verificar(fecha)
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
    for p in riesgo[:3]:
        lineas.append(f"• {p['nombre']}: {p['texto']}. {frase_objetivo(p['nombre'], p)}")
    lineas.append(frase_motivacion(pct))
    lineas.append("🛏️ A las 21:30: celular fuera y libro en mano.")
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
        return "La batalla de la mañana se gana la noche anterior: celular fuera a las 21:30."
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
        txt = f"☀️ ¡Buenos días, señor! En pie a las {real}. Primera victoria del día."
    elif valor == "parcial":
        txt = f"☀️ Buenos días. {real}: {tarde} min tarde. Sin drama: hoy compensamos con una noche a tiempo."
    else:
        txt = f"☀️ Buenos días. {real}: el sueño ganó hoy. Esta noche, celular fuera a las 21:30 y mañana lo recuperamos."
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


async def preparar_al_iniciar():
    """Si esta semana aún no tiene plan (primera vez o semana nueva), lo arma desde hoy."""
    hoy = pdb.hoy()
    domingo = lunes_de(hoy) + timedelta(days=6)
    hay = pdb.fila("SELECT id FROM bloques_dia WHERE origen = 'plan' AND fecha BETWEEN ? AND ? LIMIT 1",
                   (hoy.isoformat(), domingo.isoformat()))
    if not hay:
        texto = await armar_semana(hoy)
        print("🗓️ Horario de la semana armado")
        from . import horario_service
        await horario_service._avisar("🗓️ Armé su horario para lo que queda de la semana:\n" + texto, [],
                                      tipo="notificacion")