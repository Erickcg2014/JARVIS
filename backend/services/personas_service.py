"""
backend/services/personas_service.py — Familia, invitados y modo invitado

  «Jarvis, preséntate» → presentación pública (sin SOS ni filtro) que termina preguntando
                         «¿Tenemos invitados observándonos?»
  «Sí, está mi mamá» / «mi papá y mi hermano» / «mi amiga Laura» → saluda a cada uno.
     · Conocidos: guion de primera vez y, después, saludos que rotan (con preguntas como «¿Mucho trabajo?»).
     · Desconocidos: «No lo tengo registrado… ¿Desea que lo registre?» → pide a qué se dedica y
       guarda nombre, especialidad, parentesco y trato.
  «Te presento a mi papá» · «saluda a Juan» → saludo directo, sin presentación.
  Modo invitado: mientras hay invitados, Jarvis no habla de finanzas, SOS, filtro, objetivos ni
  memorias personales, ni cuenta lo que ha hecho el señor Erick. Se cierra con «ya estamos solos»
  o a los 15 min sin hablar.
"""
import asyncio
import json
import random
import re
from datetime import datetime, timedelta

from . import productividad_db as pdb
from .music_service import norm

MIN_INVITADOS = 15

# ════════════════════════════════════════════════════════════
#  Las 3 personas especiales
# ════════════════════════════════════════════════════════════

ESPECIALES = [
    {
        "clave": "mama", "nombre": "Patricia", "trato": "Señora", "parentesco": "Madre del señor Erick",
        "especialidad": "Decoración; prepara unos quesillos increíbles",
        "alias": ["mama", "mi mama", "madre", "mi madre", "patricia", "senora patricia", "la cucha", "mami", "ma",
                  "patricita", "paty", "pati", "patty", "mamita", "mi mamita", "mamá patricia", "mama patricia"],
        "primera": [
            "Señora Patricia, madre del señor Erick. Es un verdadero placer conocerla. El señor Erick me ha hablado "
            "mucho de usted: dice que tiene un talento increíble para la decoración, que donde usted pone la mano la "
            "casa se transforma, y que sus quesillos son, sin exagerar, los mejores que ha probado. Confieso que no "
            "tengo paladar… pero si algún día lo tuviera, me gustaría empezar por uno de sus quesillos. Bienvenida; "
            "estoy a sus órdenes."],
        "siguientes": [
            "Señora Patricia, qué placer saludarla de nuevo. ¿Ya me tiene apartado un pedacito de quesillo?",
            "Señora Patricia, un gusto volver a saludarla. Seguro la casa está tan bien decorada como siempre.",
            "Señora Patricia, bienvenida otra vez. El señor Erick tiene mucha suerte de tenerla.",
            "Señora Patricia, qué alegría saludarla. ¿Qué está decorando esta semana? Me han dicho que todo le queda precioso.",
            "Señora Patricia, un placer tenerla por aquí. Cuando quiera, le pongo algo de música mientras trabaja.",
            "Buenas, señora Patricia. Siempre es un gusto saludarla. ¿Cómo ha estado?",
            "Señora Patricia, bienvenida. Le cuento que sigo esperando el día en que pueda probar ese famoso quesillo.",
            "Señora Patricia, qué gusto. ¿Hoy tocó gimnasio? Admiro la disciplina con que se cuida.",
            "Señora Patricia, bienvenida. Comer saludable está muy bien… pero un postrecito de vez en cuando también es salud mental.",
        ],
        "preguntas": ["¿Mucho trabajo hoy?", "¿Cómo ha estado su día?", "¿Ya descansó un ratico hoy?",
                      "¿Qué tal va la decoración?"],
        "datos": ["Tiene un talento enorme para la decoración", "Sus quesillos son famosos en la familia",
                  "Almuerza con el señor Erick algunos días de la semana", "Le gusta ir al gimnasio",
                  "Le gusta comer saludable", "De vez en cuando se come un postrecito para desestresarse"],
    },
    {
        "clave": "papa", "nombre": "Carlos", "trato": "Señor", "parentesco": "Padre del señor Erick",
        "especialidad": "Director de una de las empresas más reconocidas del sector exequial en Colombia",
        "alias": ["papa", "mi papa", "padre", "mi padre", "carlos", "senor carlos", "pa", "papi", "el viejo",
                  "carlitos", "papito", "mi papito", "don carlos", "papa carlos"],
        "primera": [
            "Señor Carlos, padre del señor Erick. Es un honor conocerlo. El señor Erick me ha contado mucho sobre "
            "usted: dirige una de las empresas más reconocidas del sector exequial en Colombia. Es una labor de enorme "
            "responsabilidad: acompañar a las familias en sus momentos más difíciles exige temple, organización y "
            "mucho corazón… y me imagino que también bastante estrés. Créame que lo admiro. Si alguna vez necesita "
            "que le organice la agenda, aunque sea para tomarse un merecido descanso, estoy a sus órdenes."],
        "siguientes": [
            "Señor Carlos, qué gusto saludarlo de nuevo. Espero que el día en la empresa haya sido tranquilo: usted se merece un buen descanso.",
            "Señor Carlos, un honor saludarlo otra vez. Aquí sigo cuidando la agenda de su hijo.",
            "Señor Carlos, bienvenido. Ya sé de dónde sacó el señor Erick su sentido de la responsabilidad.",
            "Señor Carlos, qué placer tenerlo por aquí. Si me permite el consejo: un buen café y diez minutos de pausa hacen milagros.",
            "Buenas, señor Carlos. Siempre es un honor saludar al director de la familia.",
            "Señor Carlos, un gusto saludarlo. Cuando quiera desconectarse un rato, le pongo música; no le cobro la consulta.",
            "Señor Carlos, bienvenido de nuevo. Admiro cómo lleva una empresa tan exigente sin perder la calma.",
            "Señor Carlos, qué gusto. ¿Cómo va el Verde? Un hincha de Nacional siempre tiene tema de conversación.",
            "Señor Carlos, bienvenido. Con lo observador que es, estoy seguro de que le habría ganado a Patrick Jane en El mentalista.",
        ],
        "preguntas": ["¿Mucho trabajo hoy?", "¿Cómo estuvo el día en la empresa?", "¿Pudo descansar un poco hoy?",
                      "¿Mucho movimiento en la oficina?"],
        "datos": ["Dirige una empresa reconocida del sector exequial en Colombia", "Su trabajo es exigente y estresante",
                  "Es un ejemplo de responsabilidad para el señor Erick", "Hincha de Atlético Nacional",
                  "Le gusta ver películas y series", "Le encanta la serie El mentalista"],
    },
    {
        "clave": "hermano", "nombre": "Juan Pablo", "trato": "Joven", "parentesco": "Hermano y cómplice del señor Erick",
        "especialidad": "Degustador experto de hamburguesas y salchipapas",
        "alias": ["hermano", "mi hermano", "juan", "juan pablo", "juanpa", "juanpi", "el hermano", "joven juan pablo",
                  "juan pablito", "juanpis", "pablito", "pablo", "hermanito", "mi hermanito", "juancho",
                  "hermano juan", "hermano juan pablo"],
        "primera": [
            "Joven Juan Pablo, hermano y cómplice oficial del señor Erick. Es un placer conocerlo. Me han llegado "
            "reportes de que usted es socio en buena parte de las travesuras de su hermano y, además, un degustador "
            "experto, con especialidad en hamburguesas y salchipapas. Si algún día se necesita un jurado para elegir "
            "la mejor salchipapa de la ciudad, ya sé a quién recomendar. Bienvenido."],
        "siguientes": [
            "Joven Juan Pablo, qué gusto saludarlo. ¿La última hamburguesa quedó aprobada o reprobada?",
            "Joven Juan Pablo, mi cómplice favorito después del señor Erick. Un placer saludarlo de nuevo.",
            "Joven Juan Pablo, bienvenido. Cuidado: su hermano tiene planes hoy, no lo distraiga con salchipapas.",
            "Joven Juan Pablo, qué placer. ¿Qué travesura están planeando ahora? Prometo no contar nada.",
            "Buenas, joven Juan Pablo. ¿Ya tiene identificada la próxima salchipapa por calificar?",
            "Joven Juan Pablo, bienvenido de nuevo. Un buen cómplice siempre es bien recibido.",
            "Joven Juan Pablo, un gusto saludarlo. Si necesita música para el gimnasio con su hermano, aquí estoy.",
            "Joven Juan Pablo, bienvenido. ¿Algún capítulo nuevo de Solo Leveling? Prometo no pedir spoilers.",
            "Joven Juan Pablo, qué gusto. Si fuera uno de los siete pecados capitales, sospecho que sería el de la gula… por las salchipapas.",
        ],
        "preguntas": ["¿Cómo le fue hoy?", "¿Mucha tarea?", "¿Qué tal el día?"],
        "datos": ["Es cómplice de las travesuras del señor Erick", "Experto en hamburguesas y salchipapas",
                  "Va al gimnasio con el señor Erick", "Le gusta el anime y ve varios en Crunchyroll",
                  "Sus animes favoritos son Solo Leveling y Los siete pecados capitales"],
    },
]

# ════════════════════════════════════════════════════════════
#  Base de datos
# ════════════════════════════════════════════════════════════

def init():
    pdb.ejecutar("""CREATE TABLE IF NOT EXISTS personas (
        id INTEGER PRIMARY KEY AUTOINCREMENT, clave TEXT UNIQUE, nombre TEXT NOT NULL, trato TEXT,
        parentesco TEXT, especialidad TEXT, alias TEXT DEFAULT '[]', guiones TEXT DEFAULT '{}',
        saludos INTEGER DEFAULT 0, ultima_vez TEXT, creado TEXT, datos TEXT DEFAULT '[]')""")
    columnas = {c["name"] for c in pdb.filas("PRAGMA table_info(personas)")}
    if "datos" not in columnas:
        pdb.ejecutar("ALTER TABLE personas ADD COLUMN datos TEXT DEFAULT '[]'")
    for e in ESPECIALES:
        actual = pdb.fila("SELECT guiones, datos FROM personas WHERE clave = ?", (e["clave"],))
        if actual:
            # Los guiones base se actualizan; lo generado, lo ya usado y los datos que agregó el señor Erick se conservan
            g = json.loads(actual["guiones"] or "{}")
            g.update({k: e[k] for k in ("primera", "siguientes", "preguntas")})
            datos = json.loads(actual["datos"] or "[]")
            datos += [d for d in e["datos"] if d not in datos]
            pdb.ejecutar("UPDATE personas SET guiones = ?, alias = ?, datos = ? WHERE clave = ?",
                         (json.dumps(g, ensure_ascii=False), json.dumps(e["alias"]),
                          json.dumps(datos, ensure_ascii=False), e["clave"]))
        else:
            guiones = json.dumps({k: e[k] for k in ("primera", "siguientes", "preguntas")}, ensure_ascii=False)
            pdb.ejecutar("INSERT INTO personas (clave, nombre, trato, parentesco, especialidad, alias, guiones, datos, "
                         "creado) VALUES (?,?,?,?,?,?,?,?,?)",
                         (e["clave"], e["nombre"], e["trato"], e["parentesco"], e["especialidad"],
                          json.dumps(e["alias"]), guiones, json.dumps(e["datos"], ensure_ascii=False),
                          pdb.ahora().isoformat(timespec="seconds")))


def _personas() -> list[dict]:
    res = []
    for p in pdb.filas("SELECT * FROM personas"):
        p = dict(p)
        p["alias"] = json.loads(p.get("alias") or "[]")
        p["guiones"] = json.loads(p.get("guiones") or "{}")
        p["datos"] = json.loads(p.get("datos") or "[]")
        res.append(p)
    return res


TRATOS = r"(?:mi|mis|el|la|a|al|don|dona|senor|senora|joven|hermano|hermana|hermanito|mama|mami|papa|papi|madre|padre)"


def buscar(texto: str) -> dict | None:
    """«Juan», «Juan Pablito», «hermano Juan», «mi mamá», «Patricita», «don Carlos»… → la persona."""
    q = re.sub(r"[^\w ]", " ", norm(texto))
    q = re.sub(r"\s+", " ", q).strip()
    q = re.sub(r"^(?:a |al |los |las )", "", q)
    variantes = [q, re.sub(rf"^(?:{TRATOS} )+", "", q), re.sub(rf"(?: {TRATOS})+$", "", q)]
    personas = _personas()
    for v in [x for x in variantes if x]:
        for p in personas:
            nombres = [norm(p["nombre"]), *[norm(a) for a in p["alias"]]]
            if v in nombres or (" " not in v and v == norm(p["nombre"]).split(" ")[0]):
                return p
    return None


# ════════════════════════════════════════════════════════════
#  Estado de la conversación (presentación → invitados → registro)
# ════════════════════════════════════════════════════════════

def _estado() -> dict:
    return pdb.ajuste("personas_estado") or {}


def _guardar_estado(e: dict):
    pdb.guardar_ajuste("personas_estado", e)


def esperar_invitados():
    """La presentación terminó preguntando por invitados: la próxima respuesta se interpreta como tal."""
    _guardar_estado({"espera": "invitados", "hasta": (pdb.ahora() + timedelta(minutes=3)).isoformat()})


def _vigente(e: dict) -> bool:
    return bool(e.get("espera")) and e.get("hasta", "") > pdb.ahora().isoformat()


def modo_invitado() -> list[str]:
    """Nombres de los invitados presentes (vacío = Erick está solo)."""
    inv = pdb.ajuste("invitados_activos") or {}
    if not inv.get("nombres"):
        return []
    if inv.get("ultimo", "") < (pdb.ahora() - timedelta(minutes=MIN_INVITADOS)).isoformat():
        pdb.guardar_ajuste("invitados_activos", None)
        return []
    return inv["nombres"]


def tocar_invitados():
    """Cada mensaje en modo invitado renueva los 15 minutos."""
    inv = pdb.ajuste("invitados_activos") or {}
    if inv.get("nombres"):
        inv["ultimo"] = pdb.ahora().isoformat()
        pdb.guardar_ajuste("invitados_activos", inv)


def desde_invitados() -> str | None:
    return (pdb.ajuste("invitados_activos") or {}).get("desde") if modo_invitado() else None


def _agregar_invitado(nombre: str):
    inv = pdb.ajuste("invitados_activos") or {}
    if not inv.get("nombres"):
        inv = {"nombres": [], "desde": pdb.ahora().isoformat(timespec="seconds")}
    if nombre not in inv["nombres"]:
        inv["nombres"].append(nombre)
    inv["ultimo"] = pdb.ahora().isoformat()
    pdb.guardar_ajuste("invitados_activos", inv)


async def _privado_por_telegram(t: str) -> dict:
    from . import planificador as pl
    from .metricas import es_prueba
    if es_prueba():
        return {"respuesta": "🧪 Le enviaría su horario por Telegram.", "accion": None}
    fecha = pdb.hoy() + timedelta(days=1 if "manana" in t else 0)
    texto = pl.horario_dia_texto(fecha)
    try:
        from . import telegram_bot
        await telegram_bot.send_to_owner(f"🔒 Lo que me pidió (había visitas):\n\n{texto}")
    except Exception as e:
        print(f"⚠️ No pude enviar lo privado a Telegram: {e}")
        return {"respuesta": "Es información privada, señor. Pídamela por Telegram, o diga «ya estamos solos».",
                "accion": None}
    return {"respuesta": "Con gusto, señor. Como hay visitas, se lo envié a su Telegram.", "accion": None}


def contexto_invitados() -> str:
    nombres = modo_invitado()
    if not nombres:
        return ""
    fichas = []
    for n in nombres:
        p = buscar(n)
        if p:
            fichas.append(f"- {p['trato']} {p['nombre']}: {p['parentesco']}. {p.get('especialidad') or ''}")
        else:
            fichas.append(f"- {n}")
    return ("MODO INVITADO: además del señor Erick están presentes y pueden hablarte:\n" + "\n".join(fichas) +
            "\nTrátalos por su trato y nombre, con calidez y algo de humor elegante. REGLAS DE PRIVACIDAD (estrictas): "
            "no menciones finanzas, SOS, tentaciones, días limpio, filtros o bloqueos, objetivos, horario, hábitos, "
            "memorias personales ni lo que el señor Erick ha hecho o dejado de hacer (ni logros ni fallas). Si te "
            "preguntan por eso, responde con amabilidad que es información privada del señor Erick y que, si es él, "
            "se la puedes enviar a su Telegram o puede decir «ya estamos solos». Puedes conversar, "
            "responder preguntas generales y hablar de ti. Lo que dijiste al saludarlos (sus gustos, talentos, "
            "anécdotas) son datos que el señor Erick registró a propósito: no te retractes ni te disculpes por ellos.")


# ════════════════════════════════════════════════════════════
#  Saludos
# ════════════════════════════════════════════════════════════

FEMENINO = {"mama", "madre", "amiga", "prima", "tia", "abuela", "novia", "companera", "vecina", "jefa", "cunada",
            "sobrina", "madrina", "profesora", "colega"}
JOVENES = {"amigo", "amiga", "primo", "prima", "novio", "novia", "companero", "companera", "sobrino", "sobrina",
           "cunado", "cunada"}


def _genero(nombre: str, relacion: str) -> str:
    """Trato según la relación: amigos y primos «Joven»/«Señorita»; mayores «Señor»/«Señora»."""
    r = norm(relacion or "").replace("ñ", "n")
    femenino = r in FEMENINO if r else norm(nombre).split()[0].endswith("a")
    if r in JOVENES:
        return "Señorita" if femenino else "Joven"
    return "Señora" if femenino else "Señor"


def _es_mujer(p: dict) -> bool:
    return p.get("trato") in ("Señora", "Señorita")


def _guardar_guiones(p: dict):
    pdb.ejecutar("UPDATE personas SET guiones = ? WHERE id = ?", (json.dumps(p["guiones"], ensure_ascii=False), p["id"]))


def saludar(p: dict) -> str:
    """Primera vez: guion de presentación. Después rota los saludos sin repetir hasta agotarlos;
    cuando quedan pocos, Jarvis escribe saludos nuevos en segundo plano con los datos de la persona."""
    g = p["guiones"] = p["guiones"] or {}
    todos = [*g.get("siguientes", []), *g.get("generados", [])]
    if p["saludos"] == 0 and g.get("primera"):
        texto = random.choice(g["primera"])
    elif todos:
        usados = g.setdefault("usados", [])
        libres = [x for x in todos if x not in usados] or todos
        if len(libres) == len(todos):
            usados.clear()                          # ronda nueva
        texto = random.choice(libres)
        usados.append(texto)
        if g.get("preguntas") and random.random() < 0.6 and "?" not in texto:
            texto += " " + random.choice(g["preguntas"])
        _guardar_guiones(p)
    else:
        quien = f"{p['trato']} {p['nombre']}".strip()
        bienvenido = "bienvenida" if _es_mujer(p) else "bienvenido"
        texto = random.choice([f"{quien}, qué gusto saludarle de nuevo.", f"{quien}, {bienvenido} otra vez.",
                               f"Buenas, {(p['trato'] or '').lower()} {p['nombre']}. Un placer tenerle por aquí."])
        if random.random() < 0.6:
            texto += " " + random.choice(["¿Cómo le ha ido?", "¿Cómo va todo?", "¿Qué tal su día?"])
    pdb.ejecutar("UPDATE personas SET saludos = saludos + 1, ultima_vez = ? WHERE id = ?",
                 (pdb.ahora().isoformat(timespec="seconds"), p["id"]))
    _agregar_invitado(p["nombre"])
    libres = [x for x in [*g.get("siguientes", []), *g.get("generados", [])] if x not in g.get("usados", [])]
    if len(libres) <= 1:
        _programar_generacion(p["id"])
    return texto


# ── Saludos nuevos escritos por la IA (cuando se agotan los guiones) ──

MAX_GENERADOS = 30
_generando: set[int] = set()


def _programar_generacion(pid: int):
    from . import metricas
    if pid in _generando or metricas.es_prueba():
        return
    try:
        asyncio.get_running_loop().create_task(generar_saludos(pid))
        _generando.add(pid)
    except RuntimeError:
        pass                                         # sin bucle (pruebas sincrónicas): no se genera


async def generar_saludos(pid: int, cantidad: int = 4) -> list[str]:
    from . import ai_service
    try:
        p = next((x for x in _personas() if x["id"] == pid), None)
        if not p:
            return []
        g = p["guiones"]
        previos = [*g.get("siguientes", []), *g.get("generados", [])]
        datos = "; ".join([*(p["datos"] or []), *([p["especialidad"]] if p.get("especialidad") else [])])
        pedido = (
            f"Escribe {cantidad} saludos NUEVOS y distintos entre sí con los que Jarvis (asistente del señor Erick, "
            f"elegante, cálido y con humor fino, español de Colombia, trato de usted) saluda a {p['trato']} "
            f"{p['nombre']} ({p.get('parentesco') or 'conocido del señor Erick'}). Datos de la persona: "
            f"{datos or 'pocos datos; sé amable y general'}. Cada saludo: 1 o 2 frases, empieza con "
            f"«{p['trato']} {p['nombre']}» o «Buenas, {p['trato'].lower()} {p['nombre']}», puede terminar con una "
            f"pregunta corta. Nada de información privada del señor Erick. Usa los datos con variedad, sin repetir "
            f"ideas de estos saludos ya usados:\n- " + "\n- ".join(previos[-15:] or ["(ninguno)"]) +
            "\n\nResponde SOLO con un arreglo JSON de strings.")
        resp = await ai_service._claude_llamar(max_tokens=600, messages=[{"role": "user", "content": pedido}])
        texto = "".join(b.text for b in resp.content if b.type == "text")
        m = re.search(r"\[.*\]", texto, re.S)
        nuevos = [x.strip() for x in json.loads(m.group(0)) if isinstance(x, str) and x.strip()] if m else []
        nuevos = [x for x in nuevos if x not in previos][:cantidad]
        if nuevos:
            g["generados"] = (g.get("generados", []) + nuevos)[-MAX_GENERADOS:]
            _guardar_guiones(p)
            print(f"💬 {len(nuevos)} saludos nuevos para {p['nombre']}")
        return nuevos
    except Exception as e:
        print(f"⚠️ No pude generar saludos nuevos: {e}")
        return []
    finally:
        _generando.discard(pid)


def agregar_dato(p: dict, dato: str):
    datos = p["datos"] or []
    if dato not in datos:
        datos.append(dato)
        pdb.ejecutar("UPDATE personas SET datos = ? WHERE id = ?", (json.dumps(datos, ensure_ascii=False), p["id"]))


RELACIONES = r"(?:amig[oa]|prim[oa]|ti[oa]|abuel[oa]|novi[oa]|compa(?:n|ñ)er[oa]|vecin[oa]|jef[ea]|cunad[oa]|sobrin[oa]|padrino|madrina|profe(?:sor|sora)?|colega)"


def _partes_invitados(texto: str) -> list[tuple[str, str]]:
    """«sí, está mi mamá y mi amiga Laura» → [("mi mama", ""), ("Laura", "amiga")]."""
    t = texto.strip()
    relleno = (r"^(?:(?:oye|hey)\s+)?jarvis[,.\s]+|^(?:si|sí|claro|asi es|así es|efectivamente|correcto)[,.\s]+|"
               r"^(?:esta|está|estan|están|es|son|tenemos a|tenemos|te presento a|le presento a|saluda a|saludale a|"
               r"salúdale a|saludala a|salúdala a|saluda al|estoy con|estamos con|me acompaña|me acompañan|aquí está|"
               r"aqui esta|aquí están|aqui estan|vino|vinieron|llegó|llego|llegaron)\s+")
    for _ in range(4):                     # «sí, Jarvis, tenemos a …»: quita los rellenos en cualquier orden
        nuevo = re.sub(relleno, "", t, flags=re.I).strip()
        if nuevo == t:
            break
        t = nuevo
    t = re.sub(r"\s+(?:est[aá]n? aqu[ií]|me acompaña|vino|lleg[oó])\s*$", "", t, flags=re.I)
    res = []
    for parte in re.split(r",|\s+y\s+|\s+e\s+", t):
        parte = parte.strip(" .!¡¿?")
        if not parte:
            continue
        m = re.match(rf"^(?:mi|la|el|un|una)?\s*(?P<rel>{RELACIONES})\s+(?P<n>.+)$", norm(parte))
        if m:
            nombre = parte.split()[-len(m.group("n").split()):]
            res.append((" ".join(nombre), m.group("rel")))
        else:
            res.append((parte, ""))
    return res


def _min(t: str) -> str:
    return t[:1].lower() + t[1:]


def _capitalizar(n: str) -> str:
    return " ".join(w[:1].upper() + w[1:] for w in n.split())


# ════════════════════════════════════════════════════════════
#  Atajos
# ════════════════════════════════════════════════════════════

_FIN = r"(?:(?:muchas )?gracias(?: por todo)?|eso es todo|eso seria todo|eso era todo|listo|por ahora|nada mas|senor|ok)"
FIN_CONVERSACION = rf"{_FIN}(?: {_FIN})*"


def es_fin(t: str) -> bool:
    """«Gracias, Jarvis» · «Eso es todo» · «Eso es todo, gracias Jarvis» (ya normalizado)."""
    t = re.sub(r"\s+", " ", re.sub(r"\bjarvis\b", " ", t)).strip()
    return bool(re.fullmatch(FIN_CONVERSACION, t)) and ("gracias" in t or "todo" in t)


async def manejar(texto: str, origen: str = "pc") -> dict | None:
    t = re.sub(r"[¿?¡!.,;]+", " ", norm(texto)).strip()
    t = re.sub(r"\s+", " ", re.sub(r"^(?:oye |hey )?jarvis\s+", "", t)).strip()

    # Cierre de la conversación
    if es_fin(t):
        return {"respuesta": random.choice(["Con gusto, señor.", "Entendido, señor."]),
                "accion": {"tipo": "fin_conversacion"}}

    # Con invitados, el señor pide algo suyo → se lo mando en privado a Telegram
    if modo_invitado() and origen != "telegram" and re.search(
            r"\b(?:que (?:actividades|tareas|pendientes|reuniones) tengo|que tengo (?:para )?(?:hoy|manana)|"
            r"que me toca|mi horario|el horario|mi agenda|que sigue|que hay (?:para )?hoy)\b", t):
        return await _privado_por_telegram(t)

    # Fin del modo invitado
    if re.fullmatch(r"(?:ya )?(?:estamos solos|se fueron|ya se fueron|ya no hay invitados|modo normal|"
                    r"ya se fue(?: \w+)?)", t):
        pdb.guardar_ajuste("invitados_activos", None)
        return {"respuesta": "Entendido, señor. Volvemos a lo nuestro.", "accion": None}

    e = _estado()

    # Registro de un invitado nuevo (paso 2: ¿a qué se dedica?)
    if _vigente(e) and e["espera"] == "dedicacion":
        _guardar_estado({})
        especialidad = texto.strip().rstrip(".")
        especialidad = re.sub(r"^(?:ella |el |él )?(?:es una |es un |es |se dedica a |trabaja como |trabaja en |"
                              r"estudia )", "", especialidad, flags=re.I).strip() or especialidad
        pdb.ejecutar("INSERT INTO personas (nombre, trato, parentesco, especialidad, alias, guiones, saludos, ultima_vez, "
                     "creado) VALUES (?,?,?,?,?, '{}', 1, ?, ?)",
                     (e["nombre"], e["trato"], e.get("parentesco") or "Invitado del señor Erick", especialidad,
                      json.dumps([norm(e["nombre"])]), pdb.ahora().isoformat(timespec="seconds"),
                      pdb.ahora().isoformat(timespec="seconds")))
        _agregar_invitado(e["nombre"])
        mujer = e["trato"] in ("Señora", "Señorita")
        return {"respuesta": f"Listo, {'quedó registrada' if mujer else 'quedó registrado'}: {e['trato'].lower()} "
                             f"{e['nombre']}, {_min(e.get('parentesco') or 'invitado del señor Erick')}, "
                             f"{especialidad.lower()}. La próxima vez {'la' if mujer else 'lo'} saludaré como corresponde.",
                "accion": None}

    # Registro de un invitado nuevo (paso 1: ¿lo registro?)
    if _vigente(e) and e["espera"] == "registrar":
        if re.fullmatch(r"(?:si|claro|dale|por favor|si por favor|registralo|registrala|hazlo|ok)(?: \w+)?", t):
            _guardar_estado({**e, "espera": "dedicacion",
                             "hasta": (pdb.ahora() + timedelta(minutes=3)).isoformat()})
            rel = "" if e.get("parentesco") else " y qué relación tiene con el señor Erick"
            return {"respuesta": f"Perfecto. ¿A qué se dedica {e['trato'].lower()} {e['nombre']}{rel}?", "accion": None}
        if re.fullmatch(r"(?:no|no gracias|no hace falta|mejor no|dejalo)(?: \w+)?", t):
            _guardar_estado({})
            return {"respuesta": "Entendido, señor. Igual es un gusto tenerle por aquí.", "accion": None}

    # Respuesta a «¿Tenemos invitados observándonos?»
    if _vigente(e) and e["espera"] == "invitados":
        if re.fullmatch(r"(?:no|nadie|no hay nadie|estoy solo|solo yo|no no hay)(?: \w+)*", t):
            _guardar_estado({})
            return {"respuesta": "Entendido, señor. Entonces seguimos en privado. ¿En qué le puedo ayudar?",
                    "accion": None}
        if re.fullmatch(r"(?:si|claro|asi es|efectivamente|correcto|afirmativo)(?: senor)?", t):
            esperar_invitados()
            return {"respuesta": "Qué bien. ¿Quién nos acompaña, señor?", "accion": None}
        _guardar_estado({})
        if not _parece_respuesta_invitados(texto, t):
            return None                     # era otra orden («dime un dicho»): sigue su curso normal
        return _recibir_invitados(texto)

    # Datos para que Jarvis escriba saludos nuevos: «dato de mi mamá: le encantan las orquídeas»
    original = re.sub(r"^\s*(?:(?:oye|hey)\s+)?jarvis[,.\s]*", "", texto.strip(), flags=re.I)
    m = re.match(r"^(?:dato|anota un dato|agrega un dato|guarda un dato)\s+(?:de|sobre|a)\s+(.+?)\s*[:,]\s*(.+)$",
                 original, re.I)
    quien = dato = None
    natural = re.match(r"^a\s+(.+?)\s+(le\s+(?:gusta|gustan|encanta|encantan|fascina|fascinan)\b.+)$", original, re.I)
    if not m and natural and buscar(natural.group(1)):
        quien, dato = natural.group(1), natural.group(2)
    elif m:
        quien, dato = m.group(1), m.group(2)
    else:
        # «recuerda que mi mamá…», «recuerda que Patricia…», «recuerda que María José…» (prueba 3, 2 y 1 palabras)
        r = re.match(r"^recuerda que\s+(?:a\s+)?(.+)$", original, re.I)
        palabras = r.group(1).split() if r else []
        for n in (3, 2, 1):
            if len(palabras) > n and buscar(" ".join(palabras[:n]).strip(",")):
                quien, dato = " ".join(palabras[:n]).strip(","), " ".join(palabras[n:])
                break
    if quien and (p := buscar(re.sub(r"^a\s+", "", quien, flags=re.I))):
        dato = dato.strip(" ,:").rstrip(".")
        agregar_dato(p, dato[:1].upper() + dato[1:])
        _programar_generacion(p["id"])
        return {"respuesta": f"Anotado, señor. Lo tendré en cuenta para saludar {'a la' if _es_mujer(p) else 'al'} "
                             f"{p['trato'].lower()} {p['nombre']}.",
                "accion": None}

    # «Te presento a mi papá» · «saluda a Juan» · «está mi mamá aquí»
    m = re.match(r"^(?:te presento a|le presento a|saluda a|saludale a|saludala a|saluda al|saluda a la|"
                 r"estoy con|estamos con|me acompana|me acompanan|vino|vinieron|"
                 r"aqui (?:esta|estan)|esta aqui|llego|llegaron)\s+(?P<q>.+)$", t)
    if m:
        return _recibir_invitados(texto)
    return None


def _parece_respuesta_invitados(original: str, t: str) -> bool:
    """¿La respuesta a «¿tenemos invitados?» nombra personas, o es otra orden?"""
    if re.match(r"^(?:si|claro|asi es|efectivamente|correcto|esta|estan|tenemos|nos acompana|me acompana|"
                r"estoy con|estamos con|con|mi|mis|la|el|los|las)\b", t):
        return True
    if any(buscar(n) for n, _ in _partes_invitados(original)):
        return True
    palabras = re.sub(r"^\s*(?:(?:oye|hey)\s+)?jarvis[,.\s]*", "", original.strip(), flags=re.I).split()
    # 1 a 4 palabras que empiezan en mayúscula: un nombre («Laura», «Laura y Pedro»)
    return 0 < len(palabras) <= 4 and all(p[:1].isupper() or p.lower() in ("y", "e", "de") for p in palabras)


def _recibir_invitados(texto: str) -> dict:
    respuestas, desconocido = [], None
    for nombre, rel in _partes_invitados(texto):
        p = buscar(nombre) or (buscar(rel) if rel else None)
        if p:
            respuestas.append(saludar(p))
        elif not desconocido and len(nombre) >= 2:
            nombre = _capitalizar(re.sub(r"^(?:mi|la|el)\s+", "", nombre, flags=re.I))
            desconocido = {"nombre": nombre, "parentesco": (f"{rel} del señor Erick" if rel else ""),
                           "trato": _genero(nombre, rel)}
    if desconocido:
        mujer = desconocido["trato"] in ("Señora", "Señorita")
        articulo, registrado = ("la", "registrada") if mujer else ("lo", "registrado")
        respuestas.append(f"Ah, mucho gusto, {desconocido['trato'].lower()} {desconocido['nombre']}. No {articulo} "
                          f"tengo {registrado} en mi base de datos. ¿Desea que {articulo} registre?")
        _guardar_estado({"espera": "registrar", **desconocido,
                         "hasta": (pdb.ahora() + timedelta(minutes=3)).isoformat()})
        _agregar_invitado(desconocido["nombre"])
    if not respuestas:
        return {"respuesta": "No alcancé a entender quién nos acompaña, señor. ¿Me repite el nombre?", "accion": None}
    return {"respuesta": " … ".join(respuestas), "accion": None}
