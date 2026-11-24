"""
backend/services/pc_atajos.py — Órdenes de PC sin pasar por la IA (Fase 13)

  «abre el jiggler» · «abre gmail en la cuenta de trabajo» · «abre valorant»
  «abre finanzas en vs code» · «abre finanzas y hub en visual»
  «abre en finanzas la carpeta frontend en una nueva ventana de visual studio code»
  «abre la carpeta de solidaria» · «abre claude code en jarvis»
  «crea un proyecto llamado agenda y ábrelo en vs code con claude code»
  «estado de git en hub» · «haz commit en finanzas con el mensaje arreglo login» · «sube los cambios de hub»
  «pregúntale a claude code en finanzas qué falta para terminar el login»
  «dile a claude code que en hub agregue un botón de exportar»

Lo que cambia algo serio (commit, push, deshacer, tareas de Claude Code) pide un «sí» antes.
"""
import asyncio
import re
import time
from pathlib import Path

from . import metricas
from . import pc_control as pc
from . import proyectos as pr
from .music_service import norm

CONFIRMA = {"si", "sí", "confirmo", "dale", "hazlo", "si hazlo", "adelante", "ok", "okay", "listo", "si dale",
            "si por favor", "correcto", "de una"}
CANCELA = {"no", "cancela", "cancelar", "mejor no", "no gracias", "dejalo", "olvidalo"}
EXPIRA_SEG = 180

EDITOR = r"(?:vs ?code|visual(?: studio)?(?: code)?|code|el editor)"
VERBO_ABRIR = r"(?:abre|abrir|abreme|abrime|ejecuta|inicia|lanza|arranca|carga)"
# «en mi cuenta de trabajo», «en la personal», «en mi cuenta personal y en la de trabajo», «en ambas cuentas»
CUENTA = (r"\s+(?:en|con|desde)\s+(?:la|mi|mis|las|ambas)?\s*(?:dos\s+)?"
          r"(?:cuentas?\b|personal\b|de trabajo\b|del trabajo\b|la de\b|laboral\b).*$"
          r"|\s+del\s+trabajo$"
          # «el correo personal 2», «el calendario personal», «el gmail de ercamargog», «el correo laboral»
          r"|\s+(?:personal|privad[oa])(?:\s+(?:1|uno|2|dos))?$|\s+(?:de\s+|del\s+)?(?:trabajo|laboral)$"
          r"|\s+(?:secundari[oa]|alterno|de ercamargog|de erick santiago)$")

_pendiente: dict = {}          # {"descripcion", "accion": coroutine factory, "hora"}


def _limpiar(texto: str) -> str:
    t = norm(texto)
    t = re.sub(r"[¿?¡!.,;]+", " ", t)
    t = re.sub(r"^(?:oye |hey |ok )?jarvis\s+", "", t)
    t = re.sub(r"\s+por favor$", "", t)
    return re.sub(r"\s+", " ", t).strip()


def _pedir_confirmacion(descripcion: str, accion) -> dict:
    _pendiente.update(descripcion=descripcion, accion=accion, hora=time.time())
    return {"respuesta": f"⚠️ {descripcion}\n¿Confirma, señor? Responda «sí» o «no».",
            "accion": {"tipo": "botones", "botones": [[{"texto": "✅ Sí", "data": "pc:si"},
                                                       {"texto": "✖️ No", "data": "pc:no"}]]}}


def hay_pendiente() -> bool:
    return bool(_pendiente) and time.time() - _pendiente["hora"] < EXPIRA_SEG


async def confirmar(si: bool) -> str:
    if not hay_pendiente():
        _pendiente.clear()
        return "No hay nada pendiente por confirmar."
    accion, desc = _pendiente["accion"], _pendiente["descripcion"]
    _pendiente.clear()
    if not si:
        return "👌 Cancelado."
    return await accion()


def _en_segundo_plano(coro):
    async def envoltura():
        try:
            await coro
        except Exception as e:
            await pr._avisar(f"⚠️ Falló una tarea de proyecto: {e}")
    asyncio.create_task(envoltura())


def _proyecto_al_inicio(texto: str) -> tuple[dict | None, str]:
    """«finanzas que falta …» → (FINANZAS, «que falta …»). Prueba con 1 a 4 palabras."""
    palabras = texto.split()
    for n in range(min(4, len(palabras)), 0, -1):          # primero el nombre exacto más largo
        p = pr.buscar_exacto(" ".join(palabras[:n]))
        if p:
            return p, " ".join(palabras[n:])
    for n in (1, 2):                                        # luego parecido, con pocas palabras
        p = pr.buscar(" ".join(palabras[:n])) if len(palabras) >= n else None
        if p:
            return p, " ".join(palabras[n:])
    return None, texto


def _proyecto_exacto_al_inicio(texto: str) -> tuple[dict | None, str]:
    palabras = texto.split()
    for n in range(min(4, len(palabras)), 0, -1):
        p = pr.buscar_exacto(" ".join(palabras[:n]))
        if p:
            return p, " ".join(palabras[n:])
    return None, texto


def _no_encontrado(nombre: str) -> dict:
    return {"respuesta": f"No encontré el proyecto «{nombre}». Diga «lista mis proyectos» para ver cuáles conozco.",
            "accion": None}


def _ok(texto: str) -> dict:
    return {"respuesta": texto, "accion": None}


async def manejar(texto: str, origen: str = "pc") -> dict | None:
    t = _limpiar(texto)
    if not t:
        return None

    # ── Confirmación pendiente ───────────────────────────────
    if hay_pendiente() and (t in CONFIRMA or t in CANCELA):
        if metricas.es_prueba():
            return _ok("🧪 Confirmaría la acción pendiente.")
        return _ok(await confirmar(t in CONFIRMA))

    # ── Listar proyectos ─────────────────────────────────────
    if re.fullmatch(r"(?:lista|muestra|cuales son|dime)(?: mis| los)? proyectos(?: activos)?", t):
        ps = pr.listar()
        activos = [p["nombre"] for p in ps if p["tipo"] == "activos"]
        viejos = [p["nombre"] for p in ps if p["tipo"] == "archivo"]
        return _ok(f"📂 Activos: {', '.join(activos) or 'ninguno'}\n🗄️ Archivo: {', '.join(viejos) or 'ninguno'}")

    # ── Crear proyecto ───────────────────────────────────────
    m = re.match(r"^(?:crea|crear|creame|haz|hazme)\s+(?:un|una|el|la)?\s*(?:nuevo|nueva)?\s*(?:proyecto|carpeta)"
                 r"(?:\s+nuev[oa])?\s+(?:llamad[oa]\s+|que se llame\s+|con (?:el )?nombre(?: de)?\s+)?(?P<resto>.+)$", t)
    if m:
        resto = m.group("resto")
        partes = re.split(r"\s+y\s+(?=abre|abrela|abrelo|la abres|lo abres|con\b)", resto, maxsplit=1)
        nombre_txt = partes[0].strip()
        extra = partes[1] if len(partes) > 1 else ""
        nombre = _nombre_original(texto, nombre_txt)
        if metricas.es_prueba():
            return _ok(f"🧪 Crearía el proyecto {nombre}.")
        r = pr.crear(nombre)
        if not r.get("ruta"):
            return _ok(r["respuesta"])
        msgs = [r["respuesta"], pr.abrir_vscode(r["ruta"])]
        if "claude" in extra or "claude" in t:
            msgs.append(pr.abrir_claude_code(r["ruta"]))
        return _ok("\n".join(msgs))

    # ── Git ──────────────────────────────────────────────────
    m = re.match(r"^(?:git status|estado de git|situacion de git|como esta git|revisa (?:el )?git|"
                 r"que cambios hay|cambios pendientes)\s+(?:de |en |del )?(?:proyecto )?(?P<p>.+)$", t)
    if m:
        p = pr.buscar(m.group("p"))
        return _ok(await pr.git_estado(p)) if p else _no_encontrado(m.group("p"))

    m = re.match(r"^(?:haz|hacer|has)\s+(?:un\s+)?commit\s+(?:en|de|del)\s+(?P<resto>.+)$", t)
    if m:
        p, resto = _proyecto_al_inicio(m.group("resto"))
        if not p:
            return _no_encontrado(m.group("resto"))
        mm = re.search(r"(?:con el mensaje|mensaje|que diga)\s+(.+)$", resto)
        if not mm:
            return _ok(f"¿Qué mensaje le pongo al commit de {p['nombre']}? "
                       f"Diga, por ejemplo: «haz commit en {p['nombre'].lower()} con el mensaje arreglo del login».")
        mensaje = _nombre_original(texto, mm.group(1)).strip().capitalize()
        estado = await pr.git_estado(p)
        return _pedir_confirmacion(f"Voy a guardar todos los cambios de {p['nombre']} con el mensaje «{mensaje}».\n{estado}",
                                   lambda: pr.git_commit(p, mensaje))

    m = re.match(r"^(?:sube|subir|push|haz push|pushea)\s+(?:los cambios\s+)?(?:de |del |en )?(?P<p>.+)$", t)
    if m and (p := pr.buscar(m.group("p"))):
        return _pedir_confirmacion(f"Voy a subir (git push) los commits de {p['nombre']}.", lambda: pr.git_push(p))

    m = re.match(r"^(?:pull|haz pull|baja los cambios|actualiza el repo(?:sitorio)?)\s+(?:de |del |en )?(?P<p>.+)$", t)
    if m and (p := pr.buscar(m.group("p"))):
        return _ok(await pr.git_pull(p))

    m = re.match(r"^(?:deshaz|deshacer|descarta|revierte)\s+(?:los\s+)?cambios\s+(?:de |del |en )(?P<p>.+)$", t)
    if m and (p := pr.buscar(m.group("p"))):
        return _pedir_confirmacion(f"Voy a deshacer los cambios sin guardar de {p['nombre']} "
                                   "(quedan en un stash por si los quiere recuperar).", lambda: pr.deshacer_cambios(p))

    # ── Claude Code ──────────────────────────────────────────
    m = re.match(rf"^{VERBO_ABRIR}\s+claude(?: code)?\s+(?:en|para|de)\s+(?:el proyecto\s+)?(?P<p>.+)$", t)
    if m:
        p = pr.buscar(m.group("p"))
        if not p:
            return _no_encontrado(m.group("p"))
        return _ok("🧪 Abriría Claude Code." if metricas.es_prueba() else pr.abrir_claude_code(p["ruta"]))

    m = re.match(r"^(?:preguntale|pregunta|consultale|consulta)\s+a\s+claude(?: code)?\s+(?:en|sobre|de)\s+"
                 r"(?:el proyecto\s+)?(?P<resto>.+)$", t)
    if m:
        p, pregunta = _proyecto_al_inicio(m.group("resto"))
        if not p:
            return _no_encontrado(m.group("resto").split()[0])
        if not pregunta.strip():
            return _ok(f"¿Qué le pregunto a Claude Code sobre {p['nombre']}?")
        if metricas.es_prueba():
            return _ok(f"🧪 Le preguntaría a Claude Code en {p['nombre']}.")
        pregunta = _nombre_original(texto, pregunta)

        async def responder():
            await pr._avisar(await pr.preguntar(p, pregunta))
        _en_segundo_plano(responder())
        return _ok(f"🤖 Le pregunto a Claude Code sobre {p['nombre']}. Le aviso con la respuesta en un momento.")

    m = re.match(r"^(?:dile|pidele|encargale|ordena(?:le)?)\s+a\s+claude(?: code)?\s+que\s+(?:en|para)\s+"
                 r"(?:el proyecto\s+)?(?P<resto>.+)$", t) or \
        re.match(r"^claude(?: code)?\s+(?:en|para)\s+(?:el proyecto\s+)?(?P<resto>.+)$", t)
    if m:
        p, encargo = _proyecto_al_inicio(m.group("resto"))
        if not p:
            return _no_encontrado(m.group("resto").split()[0])
        if not encargo.strip():
            return _ok(f"¿Qué quiere que haga Claude Code en {p['nombre']}?")
        encargo = _nombre_original(texto, encargo)

        async def lanzar():
            _en_segundo_plano(pr.tarea(p, encargo))
            return f"🤖 Listo, Claude Code está trabajando en {p['nombre']}. Le aviso cuando termine."
        return _pedir_confirmacion(f"Claude Code va a EDITAR {p['nombre']}: «{encargo}». "
                                   "Antes hago un commit de respaldo.", lanzar)

    # ── Terminales («abre 3 cmd en hub», «abre una powershell en el escritorio») ──
    m = re.match(rf"^{VERBO_ABRIR}\s+(?P<n>un|una|uno|dos|tres|cuatro|cinco|seis|\d)?\s*"
                 r"(?P<sh>cmds?|consolas?|terminal(?:es)?|powershells?|power shells?|simbolos? del sistema)"
                 r"(?:\s+(?:en|de)\s+(?P<donde>.+))?$", t)
    if m:
        n = {"un": 1, "una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6}.get(
            m.group("n") or "un") or int(m.group("n"))
        shell = "powershell" if "power" in m.group("sh") else "cmd"
        ruta = _lugar(m.group("donde") or "escritorio")
        if not ruta:
            return _ok(f"No encontré «{m.group('donde')}». Puede ser un proyecto, una carpeta de un proyecto, "
                       "el escritorio, descargas o documentos.")
        if metricas.es_prueba():
            return _ok(f"🧪 Abriría {n} {shell} en {ruta.name}.")
        return _ok(pr.abrir_terminales(ruta, n, shell))

    # ── Tareas de Claude Code en curso ───────────────────────
    if re.fullmatch(r"(?:que (?:esta haciendo|hace) claude(?: code)?|tareas (?:de claude(?: code)? )?en curso|"
                    r"como van? (?:las tareas|claude(?: code)?))", t):
        tareas = pr.tareas_en_curso()
        if not tareas:
            return _ok("No hay tareas de Claude Code en curso.")
        return _ok("\n".join(f"⏳ {x['proyecto']}{' · ' + x['agente'] if x.get('agente') else ''}: "
                             f"«{x['encargo'][:70]}» (desde {x['inicio'][11:16]})" for x in tareas))

    # ── Agentes por proyecto ─────────────────────────────────
    m = re.match(r"^(?:que|cuales|lista(?: los)?|muestra(?: los)?)?\s*agentes\s+(?:tiene|hay en|de|del|en)\s+"
                 r"(?:el proyecto\s+)?(?P<p>.+)$", t)
    if m and (p := pr.buscar(m.group("p"))):
        ags = pr.agentes(p)
        if not ags:
            return _ok(f"{p['nombre']} aún no tiene agentes. Diga, por ejemplo: «crea un agente en "
                       f"{p['nombre'].lower()} llamado frontend para las pantallas de Angular».")
        return _ok(f"🧩 Agentes de {p['nombre']}:\n" + "\n".join(f"• {a['nombre']}: {a['descripcion'][:90]}" for a in ags))

    m = re.match(r"^(?:crea|crear|creame|haz)\s+(?:un|el)\s+(?:sub)?agente\s+(?:en|para)\s+(?:el proyecto\s+)?"
                 r"(?P<resto>.+)$", t)
    if m:
        p, resto = _proyecto_al_inicio(m.group("resto"))
        if not p:
            return _no_encontrado(m.group("resto").split()[0])
        mm = re.match(r"^(?:llamado|que se llame|de nombre)\s+(?P<nombre>.+?)\s+(?:que|para|encargado de)\s+(?P<prop>.+)$", resto) \
            or re.match(r"^(?:que|para|encargado de)\s+(?P<prop>.+)$", resto)
        if not mm:
            return _ok(f"¿Para qué sería el agente de {p['nombre']}? Ej.: «crea un agente en {p['nombre'].lower()} "
                       "llamado base de datos que revise las consultas SQL y el modelo».")
        proposito = _nombre_original(texto, mm.group("prop"))
        nombre = mm.groupdict().get("nombre") or " ".join(mm.group("prop").split()[:3])
        slug = pr._slug(nombre)

        async def crear_ag():
            _en_segundo_plano(pr.crear_agente(p, slug, proposito))
            return f"🧩 Claude Code está creando el agente «{slug}» en {p['nombre']}. Le aviso al terminar."
        return _pedir_confirmacion(f"Voy a crear el agente «{slug}» en {p['nombre']} para: {proposito}. "
                                   "Claude Code analizará el proyecto para darle el contexto.", crear_ag)

    m = re.match(r"^(?:dile|pidele|encargale|preguntale|pregunta)\s+al\s+agente\s+(?P<cuerpo>.+)$", t)
    if m:
        # «base de datos de hub que…»: se prueba cada «de/del/en» hasta que lo que sigue sea un proyecto
        p = ag_nombre = resto = None
        for corte in re.finditer(r"\s+(?:de|del|en)\s+(?:el proyecto\s+)?", m.group("cuerpo")):
            cand, despues = _proyecto_exacto_al_inicio(m.group("cuerpo")[corte.end():])
            if cand:
                p, ag_nombre, resto = cand, m.group("cuerpo")[:corte.start()], despues
                break
        if not p:
            return _ok("¿De qué proyecto es el agente? Ej.: «dile al agente base de datos de hub que …».")
        ag = pr.buscar_agente(p, ag_nombre)
        if not ag:
            nombres = ", ".join(a["nombre"] for a in pr.agentes(p)) or "ninguno"
            return _ok(f"{p['nombre']} no tiene un agente «{ag_nombre}». Tiene: {nombres}.")
        es_pregunta = t.startswith("pregunt")
        encargo = _nombre_original(texto, resto if es_pregunta else re.sub(r"^que\s+", "", resto))
        if not encargo.strip():
            return _ok(f"¿Qué le digo al agente {ag['nombre']}?")
        if es_pregunta:
            async def responder():
                await pr._avisar(await pr.preguntar(p, encargo, agente=ag["nombre"]))
            _en_segundo_plano(responder())
            return _ok(f"🧩 Le pregunto al agente {ag['nombre']} de {p['nombre']}. Le aviso con la respuesta.")

        async def lanzar_ag():
            _en_segundo_plano(pr.tarea(p, encargo, ag["nombre"]))
            return f"🧩 El agente {ag['nombre']} está trabajando en {p['nombre']}. Le aviso cuando termine."
        return _pedir_confirmacion(f"El agente «{ag['nombre']}» va a EDITAR {p['nombre']}: «{encargo}». "
                                   "Antes hago un commit de respaldo.", lanzar_ag)

    # ── Jarvis se programa a sí mismo ────────────────────────
    m = re.match(r"^(?:agrega(?:le)?|anade(?:le)?|programa(?:le)?|ensena(?:le)?)\s+(?:a|en)\s+jarvis\s+(?P<q>.+)$", t) or \
        re.match(r"^(?:mejora|actualiza)\s+(?:a\s+)?jarvis\s+(?:para que\s+|con\s+|:\s*)?(?P<q>.+)$", t) or \
        re.match(r"^(?:quiero que|necesito que)\s+(?:jarvis\s+|tu\s+)?(?:puedas?|sepas?)\s+(?P<q>.+)$", t)
    if m:
        p = pr.buscar_exacto("jarvis")
        if not p:
            return _ok("No encontré la carpeta del proyecto JARVIS. Agréguela en proyectos.json.")
        pedido = _nombre_original(texto, m.group("q"))
        agente = "jarvis-dev" if pr.buscar_agente(p, "jarvis-dev") else None

        async def mejorar():
            _en_segundo_plano(pr.tarea(p, f"Agrega a Jarvis esta funcionalidad: {pedido}", agente))
            return ("🛠️ Me estoy programando la mejora. Cuando termine, el backend se reinicia solo y le aviso "
                    "qué cambié.")
        return _pedir_confirmacion(f"Claude Code va a modificar el código de Jarvis para: «{pedido}». "
                                   "Antes hago un commit de respaldo.", mejorar)

    # ── Rutinas («vamos a trabajar en caracterización») ──────
    rutina = None
    for patron in (r"^(?:vamos a|voy a|quiero|hora de|empecemos(?: con| a)?|arranquemos(?: con)?|a)\s*"
                   r"(?:trabajar|empezar|arrancar|hacer|darle)?\s*(?:en|con|a)?\s*(?:la|las|el|una)?\s*(?P<r>.+)$",
                   r"^(?:rutina|modo|inicia la rutina)\s+(?:de\s+)?(?P<r>.+)$",
                   rf"^{VERBO_ABRIR}\s+(?:todo\s+)?(?:lo\s+de|lo\s+para|para)\s+(?P<r>.+)$"):
        m = re.match(patron, t)
        if m and (rutina := pc.buscar_rutina(m.group("r"))):
            break
    if rutina:
        if metricas.es_prueba():
            return _ok(f"🧪 Iniciaría la rutina {rutina['nombre']}.")
        return _ok(pc.ejecutar_rutina(rutina))

    # ── Abrir ────────────────────────────────────────────────
    if not re.match(rf"^{VERBO_ABRIR}\b", t):
        return None
    if metricas.es_prueba():
        return _ok("🧪 Abriría lo pedido en el PC.")
    aviso = "" if origen == "pc" else "\n(Se abre en el PC.)"

    mc = re.search(CUENTA, t)
    cuentas = []
    if mc:
        cuentas = ["personal", "trabajo"] if re.search(r"ambas|las dos|dos cuentas", mc.group(0)) \
            else pc.cuentas_en_texto(mc.group(0))
    t2 = re.sub(CUENTA, "", t) if mc else t
    cuerpo = re.sub(rf"^{VERBO_ABRIR}\s+(?:el|la|los|las|mi|mis)?\s*", "", t2).strip()
    nueva = not re.search(r"misma ventana", cuerpo)
    en_editor = re.search(rf"\b(?:en|con)\s+(?:una\s+)?(?:nueva\s+)?(?:ventana\s+)?(?:de\s+)?(?:el\s+)?{EDITOR}\s*$", cuerpo)
    cuerpo_sin_editor = cuerpo[:en_editor.start()].strip() if en_editor else cuerpo
    cuerpo_sin_editor = re.sub(r"\s+en (?:una )?(?:nueva|la misma) ventana$", "", cuerpo_sin_editor)

    # «en finanzas la carpeta frontend» · «la carpeta frontend de finanzas»
    m = re.match(r"^en\s+(?P<p>.+?)\s+(?:la\s+)?(?:carpeta|subcarpeta)\s+(?P<sub>.+)$", cuerpo_sin_editor) or \
        re.match(r"^(?:la\s+)?(?:carpeta|subcarpeta)\s+(?P<sub>.+?)\s+(?:de|del|en)\s+(?:el proyecto\s+)?(?P<p>.+)$",
                 cuerpo_sin_editor)
    if m:
        p = pr.buscar(m.group("p"))
        if p:
            sub = pr.buscar_subcarpeta(p, m.group("sub"))
            if not sub:
                return _ok(f"No encontré la carpeta «{m.group('sub')}» dentro de {p['nombre']}.")
            return _ok((pr.abrir_vscode(sub, nueva) if en_editor else pr.abrir_carpeta(sub)) + aviso)

    # «la carpeta de solidaria» → Explorador
    m = re.match(r"^(?:la\s+)?carpeta\s+(?:de\s+|del\s+)?(?:proyecto\s+)?(?P<p>.+)$", cuerpo_sin_editor)
    if m and not en_editor and (p := pr.buscar(m.group("p"))):
        return _ok(pr.abrir_carpeta(p["ruta"]) + aviso)

    # «finanzas y hub en vs code» (uno o varios proyectos)
    if en_editor:
        nombres = [n.strip() for n in re.split(r",|\s+y\s+", re.sub(r"^(?:el\s+)?proyecto\s+", "", cuerpo_sin_editor)) if n.strip()]
        encontrados, faltan = [], []
        for n in nombres:
            p = pr.buscar(n)
            (encontrados.append(p) if p else faltan.append(n))
        if encontrados:
            msgs = [pr.abrir_vscode(p["ruta"], nueva) for p in encontrados]
            if faltan:
                msgs.append(f"No encontré: {', '.join(faltan)}.")
            return _ok("\n".join(msgs) + aviso)
        if cuerpo_sin_editor in ("", "vs code", "visual"):
            return _ok(pc.abrir(pc.buscar("vs code")) + aviso)
        return _no_encontrado(cuerpo_sin_editor)

    # App o web del catálogo («el jiggler», «gmail», «valorant», «opera»)
    item = pc.buscar(cuerpo_sin_editor)
    if item:
        return _ok("\n".join(pc.abrir(item, c) for c in (cuentas or [None])) + aviso)

    # Proyecto suelto → VS Code
    p = pr.buscar(re.sub(r"^(?:el\s+)?proyecto\s+", "", cuerpo_sin_editor))
    if p:
        return _ok(pr.abrir_vscode(p["ruta"], nueva) + aviso)
    return None                                           # que lo intente la IA


LUGARES = {
    "escritorio": lambda: pr._escritorio(), "el escritorio": lambda: pr._escritorio(),
    "descargas": lambda: Path.home() / "Downloads", "documentos": lambda: Path.home() / "Documents",
    "mi usuario": lambda: Path.home(), "inicio": lambda: Path.home(),
}


def _lugar(texto: str) -> Path | None:
    """«hub» · «hub la carpeta frontend» · «la carpeta frontend de hub» · «el escritorio» → ruta."""
    t = re.sub(r"^(?:en\s+)?(?:la\s+)?(?:carpeta\s+)?(?:del?\s+)?(?:mi\s+)?", "", texto.strip())
    if t in LUGARES or f"el {t}" in LUGARES:
        return (LUGARES.get(t) or LUGARES[f"el {t}"])()
    m = re.match(r"^(?P<sub>.+?)\s+(?:de|del|en)\s+(?:el proyecto\s+)?(?P<p>.+)$", t)
    if m and (p := pr.buscar_exacto(m.group("p"))):
        return pr.buscar_subcarpeta(p, m.group("sub"))
    p, resto = _proyecto_al_inicio(t)
    if not p:
        return None
    resto = re.sub(r"^(?:la\s+)?(?:carpeta|subcarpeta)\s+", "", resto).strip()
    return pr.buscar_subcarpeta(p, resto) if resto else Path(p["ruta"])


def _nombre_original(texto: str, normalizado: str) -> str:
    """Recupera mayúsculas y tildes del texto original para un fragmento normalizado."""
    palabras = texto.split()
    objetivo = normalizado.split()
    if not objetivo:
        return normalizado
    claves = [norm(re.sub(r"[¿?¡!.,;]", "", w)) for w in palabras]
    for i in range(len(claves) - len(objetivo) + 1):
        if claves[i:i + len(objetivo)] == objetivo:
            return " ".join(re.sub(r"[¿?¡!,;]$", "", w) for w in palabras[i:i + len(objetivo)]).rstrip(".")
    return normalizado