"""
backend/services/pc_control.py — Abrir aplicaciones, sitios web y carpetas en el PC (Fase 13)

Catálogo en backend/data/apps.json (lo editas tú):
  - "apps":  programas con apodos ("jiggler", "el mouse"…). tipo exe | lnk | comando
  - "webs":  sitios con su cuenta de Chrome por defecto (personal | trabajo)
  - "chrome_perfiles": qué perfil de Chrome es "personal" y cuál "trabajo"
Además encuentra solo los accesos directos del menú Inicio (Opera, Discord, Spotify…).

Seguridad: solo abre lo que está en el catálogo o en el menú Inicio. Nunca ejecuta
comandos que alguien le dicte.

Como el backend corre como administrador, los programas se abren a través del
Explorador para que arranquen como usuario normal (VS Code y Chrome no deben correr
como administrador).
"""
import ctypes
import difflib
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .music_service import norm

DATA = Path(__file__).resolve().parents[1] / "data"
ARCHIVO_APPS = DATA / "apps.json"
ES_WINDOWS = sys.platform == "win32"

VERSION_CATALOGO = 4
_SM_USUARIO = r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"
_SM_TODOS = r"%PROGRAMDATA%\Microsoft\Windows\Start Menu\Programs"


def _repo(nombre: str, url: str, apodos: list[str]) -> dict:
    """Repositorio de GitHub: «abre el repo de jarvis», «github de finanzas»…"""
    alias = []
    for a in apodos:
        alias += [f"repo {a}", f"repo de {a}", f"repositorio {a}", f"repositorio de {a}",
                  f"github {a}", f"github de {a}", f"git de {a}"]
    return {"nombre": f"Repositorio {nombre}", "url": url, "perfil": "personal", "alias": alias}


# Cada entrada es una app ("tipo" + "ruta") o una web ("url"). "perfil" = cuenta de Chrome por defecto.
# Con "cuentas" la misma orden abre cosas distintas según la cuenta (Calendar: app personal / web trabajo).
APPS_INICIALES = {
    "version": VERSION_CATALOGO,
    "chrome_perfiles": {
        "personal": "Erick santiago",       # nombre del perfil o parte del correo
        "trabajo": "gbalatam.com",
        "por_defecto": "personal",
    },
    "apps": [
        {"nombre": "Mouse Jiggler", "tipo": "exe",
         "ruta": r"%USERPROFILE%\OneDrive\Escritorio\Aplicaciones\mouse-jiggler-2-0-25\MouseJiggler-portable\MouseJiggler.exe",
         "alias": ["jiggler", "jigler", "jiggle", "yigler", "yiggler", "chigler", "jingler", "mouse jiggler",
                   "el mouse", "mover el mouse", "que no se apague", "que no se bloquee", "el jiggler"]},
        {"nombre": "Valorant", "tipo": "exe", "ruta": r"C:\Riot Games\Riot Client\RiotClientServices.exe",
         "args": ["--launch-product=valorant", "--launch-patchline=live"],
         "alias": ["valorant", "valo", "balorant", "valoran"]},
        {"nombre": "Visual Studio Code", "tipo": "comando", "ruta": "code",
         "alias": ["vs code", "visual studio code", "visual", "vscode", "el editor", "bisual"]},
        {"nombre": "Opera", "tipo": "exe", "ruta": r"%LOCALAPPDATA%\Programs\Opera\opera.exe",
         "alias": ["opera", "opera gx", "el navegador opera"]},
        {"nombre": "Explorador de archivos", "tipo": "comando", "ruta": "explorer",
         "alias": ["explorador", "mis archivos", "el explorador"]},
        {"nombre": "Bloc de notas", "tipo": "comando", "ruta": "notepad",
         "alias": ["txt", "un txt", "bloc de notas", "block de notas", "notepad", "notas rapidas", "un archivo de texto"]},
        {"nombre": "YouTube Music", "tipo": "lnk", "ruta": _SM_USUARIO + r"\Aplicaciones de Chrome\YouTube Music.lnk",
         "alias": ["youtube music", "yt music", "la app de musica", "musica de youtube"]},
        {"nombre": "Pomodoro Timer", "tipo": "lnk", "ruta": _SM_USUARIO + r"\Aplicaciones de Chrome\Pomodoro Timer.lnk",
         "alias": ["pomodoro", "el pomodoro", "pomodoro timer", "temporizador pomodoro", "el temporizador"]},
        {"nombre": "Word", "tipo": "lnk", "ruta": _SM_TODOS + r"\Word.lnk",
         "alias": ["word", "guord", "uord", "microsoft word", "un word"]},
        {"nombre": "Excel", "tipo": "lnk", "ruta": _SM_TODOS + r"\Excel.lnk",
         "alias": ["excel", "microsoft excel", "un excel", "exel", "ecsel"]},
        {"nombre": "Notion", "tipo": "lnk", "ruta": _SM_USUARIO + r"\Notion.lnk",
         "alias": ["notion", "nocion", "noshon", "noushon", "mis notas"]},
        {"nombre": "FortiClient VPN", "tipo": "lnk", "ruta": _SM_TODOS + r"\FortiClient VPN\FortiClient VPN.lnk",
         "alias": ["forticlient", "forti client", "forti", "la vpn", "vpn", "fortinet"]},
        {"nombre": "SQL Server Management Studio", "tipo": "lnk",
         "ruta": _SM_TODOS + r"\Microsoft SQL Server Tools 22\SQL Server Management Studio 22.lnk",
         "alias": ["sql server", "sql", "management studio", "ssms", "la base de datos", "sequel server"]},
        {"nombre": "Libro de finanzas", "tipo": "lnk",
         "ruta": r"%USERPROFILE%\OneDrive\Escritorio\Finanzas_2026 - Acceso directo.lnk",
         "alias": ["libro de mis finanzas", "libro de finanzas", "mis finanzas", "excel de finanzas",
                   "excel de mis finanzas", "finanzas 2026", "mi presupuesto"]},
    ],
    "webs": [
        {"nombre": "Google", "url": "https://www.google.com", "alias": ["google", "chrome", "el navegador"]},
        {"nombre": "Google Calendar", "alias": ["calendario", "calendar", "la agenda", "mi agenda", "google calendar"],
         "por_defecto": "personal",
         "cuentas": {"personal": {"tipo": "lnk", "ruta": _SM_USUARIO + r"\Aplicaciones de Chrome\Google Calendar.lnk"},
                     "trabajo": {"url": "https://calendar.google.com/calendar/u/0/r"}}},
        # Gmail: el de trabajo vive en el perfil de GBA; los dos personales, en el perfil «Erick santiago».
        # authuser=<correo> abre la cuenta exacta aunque cambie el orden de las sesiones (u/0, u/1…).
        {"nombre": "Gmail", "alias": ["gmail", "correo", "el correo", "mi correo", "email", "el mail", "bandeja"],
         "por_defecto": "trabajo",
         "cuentas": {
             "trabajo": {"url": "https://mail.google.com/mail/u/0/#inbox", "perfil": "trabajo",
                         "etiqueta": "trabajo"},
             "personal": {"url": "https://mail.google.com/mail/?authuser=erick.santiago.camargo2004@gmail.com",
                          "perfil": "personal", "etiqueta": "personal 1 · erick.santiago.camargo2004"},
             "personal2": {"url": "https://mail.google.com/mail/?authuser=ercamargog@gmail.com",
                           "perfil": "personal", "etiqueta": "personal 2 · ercamargog"}}},
        {"nombre": "Google Meet", "url": "https://meet.google.com/home?authuser=0", "perfil": "trabajo",
         "alias": ["meet", "google meet", "mit", "una reunion", "la reunion", "videollamada"]},
        {"nombre": "Google Drive", "url": "https://drive.google.com", "alias": ["drive", "google drive", "mi drive"]},
        {"nombre": "Plan de trabajo (caracterización)", "perfil": "trabajo",
         "url": "https://docs.google.com/spreadsheets/d/11fVZxZUHOeMB4zTv6LjT1UZe1QZDhDgb/edit?gid=1656274692#gid=1656274692",
         "alias": ["plan de trabajo", "excel de plan de trabajo", "excel del plan de trabajo", "sheet de plan de trabajo",
                   "excel de caracterizacion", "plan de caracterizacion", "hoja de caracterizacion",
                   "el plan de trabajo", "la caracterizacion"]},
        {"nombre": "Drive de caracterización", "perfil": "trabajo",
         "url": "https://drive.google.com/drive/folders/14Q2k2oZ9rfU8bUxLtDOaEbY_FeKm3f9c?usp=drive_link",
         "alias": ["drive de caracterizacion", "drive de los modelos", "modelos entidad relacion",
                   "drive de los modelos entidad relacion", "archivos de caracterizacion", "drive del trabajo",
                   "carpeta de caracterizacion en drive", "los modelos", "modelo entidad relacion", "el mer"]},
        {"nombre": "Supabase", "url": "https://supabase.com/dashboard/project/ltvftepldsyqnbtclcle/settings/general",
         "perfil": "trabajo", "alias": ["supabase", "supa base", "subabase", "supabeis", "la base de supabase"]},
        {"nombre": "GitHub", "url": "https://github.com/", "perfil": "personal",
         "alias": ["github", "git hub", "guithub", "githab", "mis repositorios"]},
        _repo("SolidarIA", "https://github.com/Fabiotriana07/SolidarIA", ["solidaria", "solidar ia", "solidaridad ia"]),
        _repo("Data Solidaria (HUB)", "https://github.com/Erickcg2014/data-solidaria-hub",
              ["data solidaria", "datasolidaria", "hub", "data solidaria hub"]),
        _repo("JARVIS", "https://github.com/Erickcg2014/JARVIS", ["jarvis", "yarvis"]),
        _repo("FINANZAS", "https://github.com/Erickcg2014/finanzas-bot",
              ["finanzas", "bot de finanzas", "finanzas bot"]),
        {"nombre": "Gemini", "url": "https://gemini.google.com/app?hl=es", "perfil": "personal",
         "alias": ["gemini", "geminai", "yeminai", "jemini", "yemini", "geminis", "llemini"]},
        {"nombre": "LinkedIn", "url": "https://www.linkedin.com/feed/", "perfil": "personal",
         "alias": ["linkedin", "linkedln", "linkedin", "linquedin", "linkein", "lincoln"]},
        {"nombre": "Platzi", "url": "https://platzi.com/mis-rutas/", "perfil": "personal",
         "alias": ["platzi", "platsi", "plazi", "platzy"]},
        {"nombre": "DataCamp", "url": "https://app.datacamp.com/", "perfil": "personal",
         "alias": ["datacamp", "data camp", "dei camp", "datacam"]},
        {"nombre": "WhatsApp", "url": "https://web.whatsapp.com/", "perfil": "personal",
         "alias": ["whatsapp", "wasap", "guasap", "whats", "wpp", "el whatsapp", "whatsapp web"]},
        {"nombre": "YouTube", "url": "https://www.youtube.com", "perfil": "personal", "alias": ["youtube", "yutub"]},
    ],
    # Rutinas: una frase abre varias cosas. «abrir» usa los mismos nombres o apodos de arriba.
    "rutinas": [
        {"nombre": "Caracterización",
         "alias": ["caracterizacion", "caracterizaciones", "la caracterizacion", "caracterizar",
                   "bases de datos", "la base de datos del cliente"],
         "abrir": [{"que": "forticlient"}, {"que": "sql server"}, {"que": "correo", "cuenta": "trabajo"}],
         "mensaje": "Listo para caracterizar, señor. Conecte la VPN y entre a SQL Server; el correo del trabajo ya está abierto."},
    ],
}


# ════════════════════════════════════════════════════════════
#  Catálogo
# ════════════════════════════════════════════════════════════

def _guardar(cat: dict):
    DATA.mkdir(parents=True, exist_ok=True)
    ARCHIVO_APPS.write_text(json.dumps(cat, ensure_ascii=False, indent=2), encoding="utf-8")


def catalogo() -> dict:
    if not ARCHIVO_APPS.exists():
        _guardar(APPS_INICIALES)
    try:
        cat = json.loads(ARCHIVO_APPS.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"⚠️ apps.json tiene un error de formato: {e}")
        return APPS_INICIALES
    if cat.get("version", 1) < VERSION_CATALOGO:
        # Catálogo viejo: se agregan las entradas nuevas sin tocar las que ya editaste
        for seccion in ("apps", "webs", "rutinas"):
            nombres = {norm(x["nombre"]) for x in cat.get(seccion, [])}
            cat.setdefault(seccion, []).extend(
                x for x in APPS_INICIALES[seccion] if norm(x["nombre"]) not in nombres)
        gmail = next(x for x in APPS_INICIALES["webs"] if x["nombre"] == "Gmail")
        cat["webs"] = [gmail if x.get("nombre") == "Gmail" and "cuentas" not in x else x for x in cat["webs"]]
        cat["version"] = VERSION_CATALOGO
        _guardar(cat)
        print("🗂️ apps.json actualizado con las apps nuevas")
    return cat


def _expandir(ruta: str) -> str:
    return os.path.expandvars(os.path.expanduser(ruta))


_menu_cache: dict = {"hora": 0.0, "items": []}


def accesos_menu_inicio() -> list[dict]:
    """Accesos directos (.lnk) del menú Inicio, para abrir apps sin registrarlas. Caché de 1 h."""
    if time.time() - _menu_cache["hora"] < 3600:
        return _menu_cache["items"]
    items = []
    carpetas = [Path(os.getenv("PROGRAMDATA", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs",
                Path(os.getenv("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs"]
    for c in carpetas:
        if c.exists():
            for lnk in c.rglob("*.lnk"):
                nombre = lnk.stem
                if any(p in nombre.lower() for p in ("uninstall", "desinstalar", "readme", "help", "ayuda")):
                    continue
                items.append({"nombre": nombre, "tipo": "lnk", "ruta": str(lnk), "alias": []})
    _menu_cache.update(hora=time.time(), items=items)
    return items


def _puntaje(consulta: str, candidatos: list[str]) -> float:
    mejor = 0.0
    for c in candidatos:
        c = norm(c)
        if not c:
            continue
        if consulta == c:
            return 1.0
        corto, largo = sorted((consulta, c), key=len)
        # «valo» → «valorant» sí; «finanzas» → «finanzas 2026» no (eso es el proyecto FINANZAS)
        if len(corto) >= 4 and largo.startswith(corto) and len(corto) / len(largo) >= 0.75:
            mejor = max(mejor, 0.9)
        mejor = max(mejor, difflib.SequenceMatcher(None, consulta, c).ratio())
    return mejor


def buscar(consulta: str) -> dict | None:
    """App o web por nombre/apodo. Primero el catálogo; luego el menú Inicio."""
    q = norm(consulta).strip()
    if not q:
        return None
    cat = catalogo()
    opciones = [({**a, "_clase": "app"}, [a["nombre"], *a.get("alias", [])]) for a in cat.get("apps", [])]
    opciones += [({**w, "_clase": "web"}, [w["nombre"], *w.get("alias", [])]) for w in cat.get("webs", [])]
    mejor, puntaje = None, 0.0
    for item, nombres in opciones:
        p = _puntaje(q, nombres)
        if p > puntaje:
            mejor, puntaje = item, p
    if puntaje >= 0.82:
        return mejor
    for item in accesos_menu_inicio():                      # Opera, Discord, Spotify…
        p = _puntaje(q, [item["nombre"]])
        if p > puntaje:
            mejor, puntaje = {**item, "_clase": "app"}, p
    return mejor if puntaje >= 0.82 else None


# ════════════════════════════════════════════════════════════
#  Chrome y sus perfiles
# ════════════════════════════════════════════════════════════

def _chrome_exe() -> str | None:
    for c in [r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
              r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
              r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"]:
        if Path(_expandir(c)).exists():
            return _expandir(c)
    return shutil.which("chrome")


def perfiles_chrome() -> list[dict]:
    """[{carpeta: 'Profile 1', nombre: 'Erick santiago', correo: '…'}] leídos de 'Local State'."""
    estado = Path(_expandir(r"%LOCALAPPDATA%\Google\Chrome\User Data\Local State"))
    try:
        info = json.loads(estado.read_text(encoding="utf-8"))["profile"]["info_cache"]
    except Exception:
        return []
    return [{"carpeta": k, "nombre": v.get("name", ""), "correo": v.get("user_name", "")} for k, v in info.items()]


def perfil_chrome(cuenta: str | None) -> str | None:
    """'personal' | 'trabajo' → carpeta del perfil ('Profile 2'…)."""
    conf = catalogo().get("chrome_perfiles", {})
    cuenta = cuenta or conf.get("por_defecto", "personal")
    buscado = norm(conf.get(cuenta, cuenta))
    for p in perfiles_chrome():
        if buscado and (buscado in norm(p["nombre"]) or buscado in norm(p["correo"])):
            return p["carpeta"]
    return None


def cuentas_en_texto(texto: str) -> list[str]:
    """Cuentas mencionadas: ['trabajo'], ['personal'] o las dos («en mi cuenta personal y en la de trabajo»)."""
    t = norm(texto)
    res = []
    if re.search(r"personal (?:2|dos)\b|segund[oa] (?:correo|cuenta)|(?:correo|cuenta) (?:secundari[oa]|2|dos)\b|"
                 r"ercamargog|\bsecundari[oa]\b|\balterno\b", t):
        res.append("personal2")
    elif any(x in t for x in ("personal", "privada", "erick santiago", "camargo2004")):
        res.append("personal")
    if any(x in t for x in ("trabajo", "laboral", "gbalatam", "oficina", "empresa")):
        res.append("trabajo")
    return res


def cuenta_en_texto(texto: str) -> str | None:
    c = cuentas_en_texto(texto)
    return c[0] if len(c) == 1 else None


# ════════════════════════════════════════════════════════════
#  Lanzar (sin permisos de administrador)
# ════════════════════════════════════════════════════════════

def es_admin() -> bool:
    try:
        return ES_WINDOWS and bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def lanzar(args: list[str], cwd: str | None = None):
    """Ejecuta un programa. Si el backend es administrador, lo lanza vía Explorador
    (un .cmd temporal) para que el programa corra como usuario normal."""
    if not ES_WINDOWS:
        subprocess.Popen(args, cwd=cwd)
        return
    if not es_admin():
        subprocess.Popen(args, cwd=cwd, creationflags=subprocess.CREATE_NO_WINDOW)
        return
    script = Path(tempfile.gettempdir()) / f"jarvis_abrir_{int(time.time() * 1000)}.cmd"
    lineas = ["@echo off", "chcp 65001 >nul"]
    if cwd:
        lineas.append(f'cd /d "{cwd}"')
    lineas += [f'start "" {subprocess.list2cmdline(args)}', '(goto) 2>nul & del "%~f0"']   # se borra solo
    script.write_text("\r\n".join(lineas) + "\r\n", encoding="utf-8")
    subprocess.Popen(["explorer.exe", str(script)])


def abrir_ruta(ruta: str):
    """Archivo, carpeta o acceso directo con su programa por defecto."""
    if ES_WINDOWS and es_admin():
        subprocess.Popen(["explorer.exe", ruta])
    elif ES_WINDOWS:
        os.startfile(ruta)
    else:
        subprocess.Popen(["xdg-open", ruta])


def abrir_url(url: str, cuenta: str | None = None) -> str:
    chrome = _chrome_exe()
    perfil = perfil_chrome(cuenta)
    if chrome and perfil:
        lanzar([chrome, f"--profile-directory={perfil}", url])
        return f"cuenta {cuenta or catalogo().get('chrome_perfiles', {}).get('por_defecto', 'personal')}"
    if chrome:
        lanzar([chrome, url])
        return "Chrome (no encontré el perfil)"
    abrir_ruta(url)
    return "navegador predeterminado"


def _resolver(item: dict, cuenta: str | None) -> tuple[dict, str | None]:
    """Si la entrada tiene variantes por cuenta (Calendar), elige la de esa cuenta."""
    if "cuentas" not in item:
        if cuenta == "personal2":                         # el 2.º correo está en el mismo perfil de Chrome
            cuenta = "personal"
        return item, cuenta or item.get("perfil")
    cuenta = cuenta or item.get("por_defecto") or catalogo().get("chrome_perfiles", {}).get("por_defecto", "personal")
    if cuenta not in item["cuentas"] and cuenta == "personal2":
        cuenta = "personal"
    variante = item["cuentas"].get(cuenta) or next(iter(item["cuentas"].values()))
    # «perfil» de la variante = perfil de Chrome donde se abre (personal2 → perfil personal)
    return {**item, **variante, "etiqueta": variante.get("etiqueta", cuenta)}, variante.get("perfil", cuenta)


def abrir(item: dict, cuenta: str | None = None) -> str:
    """Abre una app o web del catálogo. Devuelve el texto de respuesta."""
    item, cuenta = _resolver(item, cuenta)
    if item.get("url"):
        donde = abrir_url(item["url"], cuenta)
        if "cuentas" in item and item.get("etiqueta"):
            return f"🌐 Abriendo {item['nombre']} (cuenta {item['etiqueta']})."
        return f"🌐 Abriendo {item['nombre']} ({donde})."
    tipo, ruta = item.get("tipo", "exe"), _expandir(item.get("ruta", ""))
    if tipo == "lnk":
        if not Path(ruta).exists():
            return f"⚠️ No encontré el acceso directo de {item['nombre']}: {ruta}"
        abrir_ruta(ruta)
    elif tipo == "comando":
        exe = shutil.which(ruta) or ruta
        lanzar([exe, *item.get("args", [])])
    else:
        if not Path(ruta).exists():
            return f"⚠️ No encontré {item['nombre']} en {ruta}. Corrige la ruta en backend/data/apps.json."
        lanzar([ruta, *item.get("args", [])], cwd=str(Path(ruta).parent))
    extra = f" ({'cuenta ' + item.get('etiqueta', cuenta)})" if "cuentas" in item and cuenta else ""
    return f"🚀 Abriendo {item['nombre']}{extra}."


# ════════════════════════════════════════════════════════════
#  Rutinas
# ════════════════════════════════════════════════════════════

def buscar_rutina(texto: str) -> dict | None:
    q = norm(texto).strip()
    mejor, puntaje = None, 0.0
    for r in catalogo().get("rutinas", []):
        p = _puntaje(q, [r["nombre"], *r.get("alias", [])])
        if p > puntaje:
            mejor, puntaje = r, p
    return mejor if puntaje >= 0.82 else None


def ejecutar_rutina(r: dict) -> str:
    """Abre todo lo de la rutina y anota la hora de inicio (servirá para el informe de actividades)."""
    from . import productividad_db as pdb
    lineas = []
    for paso in r.get("abrir", []):
        item = buscar(paso["que"])
        lineas.append(abrir(item, paso.get("cuenta")) if item else f"⚠️ No encontré «{paso['que']}».")
    clave = f"bitacora:{pdb.hoy().isoformat()}"
    bitacora = pdb.ajuste(clave, []) or []
    bitacora.append({"hora": pdb.ahora().strftime("%H:%M"), "actividad": r["nombre"]})
    pdb.guardar_ajuste(clave, bitacora)
    return "\n".join([f"🧭 Rutina {r['nombre']} ({pdb.ahora():%H:%M}):", *lineas, r.get("mensaje", "")]).strip()


# ════════════════════════════════════════════════════════════
#  Configurar el catálogo por voz/chat («agrega la app X con ruta Y»)
# ════════════════════════════════════════════════════════════

def _entrada(nombre: str) -> tuple[str, dict] | tuple[None, None]:
    cat = catalogo()
    for seccion in ("apps", "webs", "rutinas"):
        for x in cat.get(seccion, []):
            if norm(x["nombre"]) == norm(nombre):
                return seccion, x
    return None, None


def agregar_app(nombre: str, ruta: str, alias: list[str] | None = None) -> str:
    ruta = ruta.strip().strip('"')
    tipo = "lnk" if ruta.lower().endswith(".lnk") else "exe" if ruta.lower().endswith(".exe") else "comando"
    if tipo != "comando" and not Path(_expandir(ruta)).exists():
        return f"⚠️ No encontré {ruta}. Revise la ruta."
    cat = catalogo()
    cat["apps"] = [a for a in cat.get("apps", []) if norm(a["nombre"]) != norm(nombre)]
    cat["apps"].append({"nombre": nombre, "tipo": tipo, "ruta": ruta, "alias": [norm(nombre), *(alias or [])]})
    _guardar(cat)
    _menu_cache["hora"] = 0
    return f"✅ Agregué la app {nombre}. Diga «abre {nombre.lower()}»."


def agregar_web(nombre: str, url: str, cuenta: str = "personal", alias: list[str] | None = None) -> str:
    if not url.startswith(("http://", "https://")):
        return "⚠️ El enlace debe empezar por https://"
    cat = catalogo()
    cat["webs"] = [w for w in cat.get("webs", []) if norm(w["nombre"]) != norm(nombre)]
    cat["webs"].append({"nombre": nombre, "url": url, "perfil": cuenta, "alias": [norm(nombre), *(alias or [])]})
    _guardar(cat)
    return f"✅ Agregué {nombre} (cuenta {cuenta}). Diga «abre {nombre.lower()}»."


def agregar_apodo(nombre: str, apodo: str) -> str:
    cat = catalogo()
    for seccion in ("apps", "webs", "rutinas"):
        for x in cat.get(seccion, []):
            if norm(x["nombre"]) == norm(nombre) or norm(nombre) in [norm(a) for a in x.get("alias", [])]:
                x.setdefault("alias", []).append(norm(apodo))
                _guardar(cat)
                return f"✅ Ahora «{apodo}» abre {x['nombre']}."
    return f"⚠️ No encontré «{nombre}» en el catálogo."


def agregar_rutina(nombre: str, abrir_: list[dict], alias: list[str] | None = None, mensaje: str = "") -> str:
    faltan = [p["que"] for p in abrir_ if not buscar(p["que"])]
    if faltan:
        return f"⚠️ No conozco: {', '.join(faltan)}. Agréguelos primero."
    cat = catalogo()
    cat["rutinas"] = [r for r in cat.get("rutinas", []) if norm(r["nombre"]) != norm(nombre)]
    cat["rutinas"].append({"nombre": nombre, "alias": [norm(nombre), *(alias or [])], "abrir": abrir_, "mensaje": mensaje})
    _guardar(cat)
    return f"✅ Rutina {nombre} lista. Diga «vamos a trabajar en {nombre.lower()}»."


def ventana_activa() -> str:
    """Título de la ventana que el señor tiene al frente (para detectar distracciones en bloques de estudio)."""
    if os.name != "nt":
        return ""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        largo = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(largo + 1)
        user32.GetWindowTextW(hwnd, buf, largo + 1)
        return buf.value or ""
    except Exception:
        return ""
