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
from contextvars import ContextVar
from datetime import datetime, timedelta

from . import productividad_db as pdb
from .music_service import norm

MIN_INVITADOS = 1          # el modo invitado se apaga 1 minuto después del último mensaje con visitas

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


    from . import familia
    familia.init()


def _personas() -> list[dict]:
    res = []
    for p in pdb.filas("SELECT * FROM personas"):
        p = dict(p)
        p["alias"] = json.loads(p.get("alias") or "[]")
        p["guiones"] = json.loads(p.get("guiones") or "{}")
        p["datos"] = json.loads(p.get("datos") or "[]")
        res.append(p)
    return res


TRATOS = (r"(?:mi|mis|el|la|a|al|don|dona|senor|senora|joven|hermano|hermana|hermanito|mama|mami|papa|papi|madre|padre|"
          r"abuelo|abuela|abuelita|abuelito|bisabuelo|bisabuela|tio|tia|tiito|tiita|primo|prima|sobrino|sobrina|"
          r"cunado|cunada|suegro|suegra|nona|nono)")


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


# Telegram es privado: ahí siempre escribe el señor Erick. chat.py lo marca para todo el mensaje.
_canal_privado: ContextVar[bool] = ContextVar("canal_privado", default=False)


def marcar_canal(origen: str):
    _canal_privado.set(origen == "telegram")


def modo_invitado() -> list[str]:
    """Nombres de los invitados presentes (vacío = Erick está solo, o escribe por Telegram)."""
    if _canal_privado.get():
        return []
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
            from . import familia
            arbol = familia.describir(p["id"])
            fichas.append(f"- {p['trato']} {p['nombre']}: {arbol or p['parentesco']}. {p.get('especialidad') or ''}")
        else:
            fichas.append(f"- {n}")
    hablante = (pdb.ajuste("invitados_activos") or {}).get("hablante")
    quien = (f"\nAHORA TE HABLA: {hablante} (lo dijo con «soy …»). Dirígete a esa persona."
             if hablante else
             "\nNO SABES QUIÉN TE HABLA: no asumas que es la última persona que saludaste. No uses nombres; "
             "responde a todos («con gusto»). Si hace falta saberlo, pregunta «¿con quién tengo el gusto?».")
    return ("MODO INVITADO: además del señor Erick están presentes y pueden hablarte:\n" + "\n".join(fichas) + quien +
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
    from . import familia
    if p["saludos"] == 0 and g.get("primera"):
        texto = random.choice(g["primera"])
    elif p["saludos"] == 0 and familia.parentesco_con_erick(p["id"]):
        texto = familia.presentacion(p["id"])       # primera vez de un familiar que solo estaba anotado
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
        from . import familia
        arbol = familia.describir(pid)
        if arbol:
            datos += f"; familia: {arbol}"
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
               r"aqui esta|aquí están|aqui estan|vino|vinieron|llegó|llego|llegaron|soy|habla|te habla|le habla)\s+")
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


# ── Árbol genealógico: «mi abuela Marleny, la mamá de Carlos» ──

_RELLENO = (r"^(?:(?:oye|hey)\s+)?jarvis[,.\s]+|^(?:si|sí|claro|asi es|así es|efectivamente|correcto)[,.\s]+|"
            r"^(?:esta|está|estan|están|tenemos a|tenemos|te presento a|le presento a|saluda a|saludale a|"
            r"salúdale a|saludala a|salúdala a|saluda al|estoy con|estamos con|me acompaña|aquí está|aqui esta|"
            r"vino|llegó|llego|soy)\s+")
PALABRA_VISIBLE = {"mama": "mamá", "mami": "mamá", "mamita": "mamá", "madre": "madre", "papa": "papá", "papi": "papá",
                   "papito": "papá", "padre": "padre"}


def _sin_relleno(texto: str) -> str:
    t = texto.strip()
    for _ in range(4):
        nuevo = re.sub(_RELLENO, "", t, flags=re.I).strip()
        if nuevo == t:
            break
        t = nuevo
    return t


def _ancla(texto: str) -> int | None:
    from . import familia
    q = re.sub(r"\s+", " ", re.sub(r"[^\w ]", " ", norm(texto))).strip()
    if re.fullmatch(r"(?:mi|mi persona|erick|el senor erick|senor erick|yo|mi mismo)", q):
        return familia.YO
    p = buscar(q)
    return p["id"] if p else None


def _familia_frase(frase: str) -> dict | None:
    """Entiende una relación de familia en la frase. Devuelve {"pid", "nuevo", "ancla", "palabra"},
    {"preguntar": texto} si falta saber de qué lado es, {"error": texto} si no cuadra, o None si no es de familia."""
    from . import familia
    o = _sin_relleno(frase)
    n = re.sub(r"\s+", " ", re.sub(r"[^\w, ]", " ", norm(o))).strip(" ,")
    rel = familia.PAL_REL
    nom = r"[a-z]+(?: (?!es\b|que\b|quien\b|se\b)[a-z]+)?"     # «Jorge es el…»: el nombre no se come el «es»
    termino_dicho = nombre = ancla_txt = palabra = None
    m = re.fullmatch(rf"(?:mi |el |la )?(?:(?P<term>{familia.PAL_SIN_ANCLA}) )?(?P<nombre>{nom}),? (?:que es |quien es |es )?"
                     rf"(?:el |la |su )(?P<rel>{rel}) (?:de|del) (?P<ancla>.+)", n)
    if m:
        termino_dicho, nombre, palabra, ancla_txt = m.group("term"), m.group("nombre"), m.group("rel"), m.group("ancla")
    else:
        m = re.fullmatch(rf"(?:el |la |su )(?P<rel>{rel}) (?:de|del) (?P<resto>.+)", n)
        if m:
            palabra, resto = m.group("rel"), m.group("resto")
            if " se llama " in resto:
                ancla_txt, nombre = resto.split(" se llama ", 1)
            elif "," in resto:
                ancla_txt, nombre = [x.strip() for x in resto.rsplit(",", 1)]
                nombre = re.sub(r"^(?:que se llama|llamad[oa]) ", "", nombre)
            else:
                palabras = resto.split()
                for k in (1, 2):                       # «el hermano de la señora Patricia Jorge»
                    if len(palabras) > k and _ancla(" ".join(palabras[:-k])) is not None:
                        ancla_txt, nombre = " ".join(palabras[:-k]), " ".join(palabras[-k:])
                        break
    if not palabra:
        m = re.fullmatch(rf"mi (?P<term>{familia.PAL_SIN_ANCLA}) (?P<nombre>{nom})", n)
        if not m:
            return None
        nombre, termino_dicho = m.group("nombre"), m.group("term")
        conocido = buscar(nombre)
        if conocido and familia.parentesco_con_erick(conocido["id"]):
            return {"pid": conocido["id"], "nuevo": False, "ancla": None, "palabra": ""}
        return _preguntar_ancla(nombre, termino_dicho)
    if not nombre or not ancla_txt:
        return None
    nombre = nombre.strip(" ,")
    ancla = _ancla(ancla_txt.strip(" ,"))
    tipo, genero = familia.RELACION[palabra]
    x = buscar(nombre)
    if x and familia.parentesco_entre(x["id"], ancla if ancla is not None else -1):
        return {"pid": x["id"], "nuevo": False, "ancla": ancla, "palabra": PALABRA_VISIBLE.get(palabra, palabra)}
    if ancla is None:
        if not x:
            return None                              # ni la persona ni el ancla se conocen
        # «Patricia es la hija de Rosa»: la nueva es el ancla
        inv = {"padre": "hijo", "hijo": "padre", "hermano": "hermano", "pareja": "pareja"}[tipo]
        nueva = familia.crear_persona(ancla_txt.replace("la senora ", "").replace("el senor ", ""),
                                      "f" if norm(ancla_txt).split()[-1].endswith("a") else "m")
        familia.unir(nueva["id"], inv, x["id"])
        familia.ajustar_trato(nueva["id"])
        return {"pid": nueva["id"], "nuevo": True, "ancla": x["id"], "palabra": "", "solo_anotar": True}
    if not genero and termino_dicho:
        genero = familia.SIN_ANCLA.get(termino_dicho, ("", ""))[1]
    genero = genero or ("f" if nombre.split()[0].endswith("a") else "m")
    nuevo = x is None
    pid = x["id"] if x else None
    problema = familia.conflicto(pid or -1, tipo, ancla, genero)
    if problema:
        quien = _ancla_nombre(ancla)
        return {"error": f"Señor, no lo anoto: {quien} {problema}. Si me equivoqué, dígamelo de otra forma."}
    if nuevo:
        pid = familia.crear_persona(nombre, genero)["id"]
    familia.unir(pid, tipo, ancla)
    familia.ajustar_trato(pid)
    return {"pid": pid, "nuevo": nuevo, "ancla": ancla, "palabra": PALABRA_VISIBLE.get(palabra, palabra)}


def _ancla_nombre(pid: int) -> str:
    from . import familia
    p = familia._personas().get(pid, {})
    return familia._el(p) if p else "esa persona"


def _preguntar_ancla(nombre: str, termino: str) -> dict:
    from . import familia
    camino, genero = familia.SIN_ANCLA[termino]
    hermanos = [pid for pid, (c, _) in familia.caminos().items() if c == "H"]
    # Con un solo hermano, «mi sobrino» o «mi cuñada» no tienen duda
    if camino in ("HD", "HP") and len(hermanos) == 1:
        pid = familia.crear_persona(nombre, genero)["id"]
        familia.unir(pid, "hijo" if camino == "HD" else "pareja", hermanos[0])
        familia.ajustar_trato(pid)
        return {"pid": pid, "nuevo": True, "ancla": None, "palabra": ""}
    tipo = {"UU": "padre", "UUU": "padre", "UH": "hermano", "UHD": "hijo", "HD": "hijo", "HP": "pareja"}[camino]
    pregunta = ("¿Por parte de su papá o de su mamá, señor?" if camino in ("UU", "UH") else
                f"¿De quién es {'hija' if genero == 'f' else 'hijo'}, señor?" if tipo == "hijo" else
                f"¿De quién es {'pareja' if tipo == 'pareja' else ('mamá' if genero == 'f' else 'papá')}, señor?")
    _guardar_estado({"espera": "familia_ancla", "nombre": nombre, "tipo": tipo, "genero": genero,
                     "termino": termino, "hasta": (pdb.ahora() + timedelta(minutes=3)).isoformat()})
    return {"preguntar": pregunta}


def _texto_familia(r: dict, presentar: bool) -> str:
    """Saludo (si está presente) o confirmación (si solo lo anotó)."""
    from . import familia
    p = next((x for x in _personas() if x["id"] == r["pid"]), None)
    if not p:
        return ""
    if presentar and not r.get("solo_anotar"):
        if r["nuevo"] or p["saludos"] == 0:
            texto = familia.presentacion(p["id"], r.get("ancla"), r.get("palabra") or "")
            pdb.ejecutar("UPDATE personas SET saludos = saludos + 1, ultima_vez = ? WHERE id = ?",
                         (pdb.ahora().isoformat(timespec="seconds"), p["id"]))
            _agregar_invitado(p["nombre"])
            _programar_generacion(p["id"])
            return texto
        return saludar(p)
    t = familia.parentesco_con_erick(p["id"])
    mas = familia.describir(p["id"]).split("; ")[1:]
    return (f"Anotado, señor: {p['nombre']}" + (f" es su {t}" if t else "") +
            (f" ({', '.join(mas[:3])})" if mas else "") + ".")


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

    # ¿Ya se fueron? (después de «soy Erick» con visitas)
    e = _estado()
    if _vigente(e) and e["espera"] == "solos":
        _guardar_estado({})
        if re.fullmatch(r"(?:si|ya|claro|ya se fueron|si ya|estoy solo|ya estoy solo)(?: \w+)*", t):
            pdb.guardar_ajuste("invitados_activos", None)
            return {"respuesta": "Perfecto, señor. Seguimos en privado.", "accion": None}
        if re.fullmatch(r"(?:no|todavia no|siguen|siguen aqui|aun no)(?: \w+)*", t):
            return {"respuesta": "Entendido, señor. Sigo en modo invitado, pero ya sé que es usted quien me habla.",
                    "accion": None}

    # «¿Por parte de su papá o de su mamá?» → respuesta
    if _vigente(e) and e["espera"] == "familia_ancla":
        from . import familia
        _guardar_estado({})
        q = re.sub(r"^(?:es |de |por parte de |del |de la )+", "", t)
        ancla = (_ancla("mi papa") if re.search(r"\b(?:papa|padre|carlos)\b", q) and e["tipo"] in ("padre", "hermano")
                 else _ancla("mi mama") if re.search(r"\b(?:mama|madre|patricia)\b", q) and e["tipo"] in ("padre", "hermano")
                 else _ancla(q))
        if ancla is None:
            return {"respuesta": "No reconocí a esa persona, señor. Dígame, por ejemplo: «es la mamá de Carlos».",
                    "accion": None}
        problema = familia.conflicto(-1, e["tipo"], ancla, e["genero"])
        if problema:
            return {"respuesta": f"Señor, no lo anoto: {_ancla_nombre(ancla)} {problema}.", "accion": None}
        pid = familia.crear_persona(e["nombre"], e["genero"])["id"]
        familia.unir(pid, e["tipo"], ancla)
        familia.ajustar_trato(pid)
        presente = bool(modo_invitado())
        return {"respuesta": _texto_familia({"pid": pid, "nuevo": True, "ancla": ancla,
                                             "palabra": ""}, presentar=presente), "accion": None}

    # Preguntas sobre la familia
    from . import familia
    m = re.fullmatch(r"(?:quienes son|cuales son|dime) (?:mis|los) (?P<t>abuel[oa]s|bisabuel[oa]s|ti[oa]s|prim[oa]s|"
                     r"sobrin[oa]s|herman[oa]s|cunad[oa]s|suegr[oa]s)(?: (?:por parte de|de parte de|del lado de) "
                     r"(?:mi )?(?P<l>papa|mama))?", t)
    if m:
        tipo = m.group("t")[:-1]
        tipo = tipo[:-1] if tipo.endswith(("o", "a")) and tipo[:-1] in ("abuel", "bisabuel", "ti", "prim", "sobrin",
                                                                         "herman", "cunad", "suegr") else tipo
        lado_p = {"papa": "paterno", "mama": "materno"}.get(m.group("l") or "")
        lista = familia.listar(tipo, lado_p)
        return {"respuesta": ("Su familia:\n" + lista) if lista else "Todavía no tengo a nadie así en el árbol, señor.",
                "accion": None}
    m = re.fullmatch(r"(?:que|cual) familia tengo(?: (?:por parte de|de parte de|del lado de) (?:mi )?(?P<l>papa|mama))?|"
                     r"(?:como (?:es|va) )?mi arbol genealogico|(?:como es|cual es) mi familia", t)
    if m:
        lado_p = {"papa": "paterno", "mama": "materno"}.get(m.group("l") or "")
        lista = familia.listar("todo", lado_p)
        return {"respuesta": ("Esto tengo en el árbol:\n" + lista) if lista else "Todavía no tengo familia registrada.",
                "accion": None}
    m = re.fullmatch(r"(?:quien es|quien era|que es) (?:el |la |mi )?(?P<q>[a-z ]{2,40})(?: para mi)?", t)
    if m and (p := buscar(m.group("q"))) and familia.parentesco_con_erick(p["id"]):
        return {"respuesta": f"{p['nombre']}: {familia.describir(p['id'])}.", "accion": None}

    # Frases sueltas: «Rosa es la mamá de Patricia» · «la mamá de mi mamá se llama Rosa» · «Jorge es el hermano de mi mamá»
    presentando = re.match(r"(?:si |claro )?(?:te presento|le presento|saluda|saludale|estoy con|estamos con|vino|llego|"
                           r"esta aqui|tenemos a)", t)
    if not presentando and re.search(rf"\b(?:es (?:el|la|su)|se llama)\b", t) and \
            re.search(rf"\b(?:{familia.PAL_REL}) (?:de|del)\b", t):
        r = _familia_frase(texto)
        if r:
            if r.get("preguntar") or r.get("error"):
                return {"respuesta": r.get("preguntar") or r["error"], "accion": None}
            return {"respuesta": _texto_familia(r, presentar=False), "accion": None}

    # «Soy …» (por Telegram no aplica: ahí siempre es el señor)
    m = None if origen == "telegram" else re.fullmatch(r"(?:hola )?(?:soy|habla|te habla|le habla|ahora habla|ahora soy) (?:yo )?(?:,? )?(?P<q>[a-z ]{2,30})", t)
    if m:
        quien_habla = m.group("q").strip()
        if re.fullmatch(r"(?:erick|eric|el senor erick|tu jefe|tu creador|yo)", quien_habla):
            inv = pdb.ajuste("invitados_activos") or {}
            if inv.get("nombres"):
                pdb.guardar_ajuste("invitados_activos", {**inv, "hablante": "Erick"})
                _guardar_estado({"espera": "solos", "hasta": (pdb.ahora() + timedelta(minutes=2)).isoformat()})
                return {"respuesta": "Hola, señor Erick. ¿Ya se fueron las visitas? Si es así, quito el modo invitado.",
                        "accion": {"tipo": "botones", "botones": [[{"texto": "✅ Sí, estamos solos", "data": "chat:sí"},
                                                                   {"texto": "👥 Siguen aquí", "data": "chat:no"}]]}}
            return {"respuesta": "Lo sé, señor. A sus órdenes.", "accion": None}
        p = buscar(quien_habla)
        if p:
            inv = pdb.ajuste("invitados_activos") or {"nombres": []}
            nombres = inv.get("nombres") or []
            if p["nombre"] not in nombres:                 # llegó alguien más: queda como invitado
                return _recibir_invitados(texto)
            pdb.guardar_ajuste("invitados_activos", {**inv, "hablante": p["nombre"],
                                                     "ultimo": pdb.ahora().isoformat()})
            return {"respuesta": f"Entendido, {p['trato'].lower()} {p['nombre']}. ¿En qué le puedo ayudar?",
                    "accion": None}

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
    elif (a := re.match(r"^(?:actualiza|agrega|anota|guarda|registra|anade|añade)(?: en)?(?: (?:la|tu|mi) )?"
                        r"(?:base de datos|datos|informacion|información|ficha)?\s*(?:de|sobre|a|con)\s+(?P<q>.+?)"
                        r"\s*(?:[:,]|\bque\b|\bcon\b)\s*(?P<d>.+)$", original, re.I)) and buscar(a.group("q")):
        quien, dato = a.group("q"), a.group("d")      # «actualiza la base de datos de Juan: ya terminó el colegio»
    elif (a := re.match(r"^(?:actualiza|agrega|anota|guarda|registra)(?: en)? (?:la |tu )?(?:base de datos|ficha|"
                        r"informacion|información) con (?P<d>.+?) (?:sobre|de|para) (?P<q>[^,]+)$", original, re.I)) \
            and buscar(a.group("q")):
        quien, dato = a.group("q"), a.group("d")      # «actualiza la base de datos con que le gusta el café sobre mi papá»
    else:
        # «recuerda que mi mamá…», «recuerda que Patricia…», «recuerda que María José…» (prueba 3, 2 y 1 palabras)
        r = re.match(r"^recuerda que\s+(?:a\s+)?(.+)$", original, re.I)
        palabras = r.group(1).split() if r else []
        for n in (3, 2, 1):
            if len(palabras) > n and buscar(" ".join(palabras[:n]).strip(",")):
                quien, dato = " ".join(palabras[:n]).strip(","), " ".join(palabras[n:])
                break
    if quien and (p := buscar(re.sub(r"^a\s+", "", quien, flags=re.I))):
        dato = re.sub(r"^(?:que|de que)\s+", "", dato.strip(" ,:"), flags=re.I).rstrip(".")
        agregar_dato(p, dato[:1].upper() + dato[1:])
        _programar_generacion(p["id"])
        return {"respuesta": f"Anotado, señor. Lo tendré en cuenta para saludar {'a la' if _es_mujer(p) else 'al'} "
                             f"{p['trato'].lower()} {p['nombre']}.",
                "accion": None}

    # «¿Qué sabes de mi mamá?» · «borra el último dato de Juan»
    m = re.fullmatch(r"(?:que sabes|que datos tienes|que tienes) (?:de|sobre) (?P<q>.+)", t)
    if m and (p := buscar(m.group("q"))) and not modo_invitado():
        lista = "\n".join(f"• {d}" for d in p["datos"]) or "• (sin datos todavía)"
        return {"respuesta": f"Esto tengo de {p['trato'].lower()} {p['nombre']}:\n{lista}", "accion": None}
    m = re.fullmatch(r"(?:borra|quita|elimina) (?:el )?ultimo dato (?:de|sobre) (?P<q>.+)", t)
    if m and (p := buscar(m.group("q"))):
        if not p["datos"]:
            return {"respuesta": f"No tengo datos de {p['nombre']}.", "accion": None}
        quitado = p["datos"].pop()
        pdb.ejecutar("UPDATE personas SET datos = ? WHERE id = ?", (json.dumps(p["datos"], ensure_ascii=False), p["id"]))
        return {"respuesta": f"Listo, señor: borré «{quitado}».", "accion": None}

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
    resto = []
    trozos = re.split(r",?\s+y\s+(?=(?:mi|la|el|su|a)\s)", _sin_relleno(texto))
    for trozo in trozos:
        r = _familia_frase(trozo)
        if not r:
            resto.append(trozo)
        elif r.get("preguntar"):
            respuestas.append(r["preguntar"])
        elif r.get("error"):
            respuestas.append(r["error"])
        else:
            respuestas.append(_texto_familia(r, presentar=True))
    partes = [x for t in resto for x in _partes_invitados(t)]
    for nombre, rel in partes:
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
