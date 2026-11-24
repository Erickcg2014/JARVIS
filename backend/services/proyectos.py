"""
backend/services/proyectos.py — Proyectos: VS Code, carpetas, git y Claude Code (Fase 13)

Cómo encuentra los proyectos (backend/data/proyectos.json):
  - "activos": carpetas donde están los proyectos actuales (por defecto, el Escritorio).
    Solo cuentan las subcarpetas que parecen proyecto (.git, package.json, requirements.txt,
    CLAUDE.md, src/, frontend/…). Así ACTAS o FOTOS no se confunden con proyectos.
  - "archivo": carpetas de proyectos viejos (PROYECTOS). Ahí toda subcarpeta cuenta.
  - "alias": apodos → nombre de carpeta ("crm": "CRM - GBA").
  - "nuevos_en": dónde se crean los proyectos nuevos.

Claude Code:
  - preguntar(): solo lectura. Jarvis le pregunta y te resume la respuesta (voz/Telegram).
  - tarea(): edita código. Antes hace un commit de respaldo y te pide confirmación.
  - Cada proyecto guarda su conversación con Claude Code para poder seguirla.
"""
import asyncio
import difflib
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

from . import pc_control as pc
from . import productividad_db as pdb
from .music_service import norm

DATA = Path(__file__).resolve().parents[1] / "data"
ARCHIVO = DATA / "proyectos.json"


def _escritorio() -> Path:
    for p in [Path.home() / "OneDrive" / "Escritorio", Path.home() / "OneDrive" / "Desktop",
              Path.home() / "Escritorio", Path.home() / "Desktop"]:
        if p.exists():
            return p
    return Path.home()


CONFIG_INICIAL = {
    "activos": [str(_escritorio())],
    "archivo": [str(_escritorio() / "PROYECTOS")],
    "nuevos_en": str(_escritorio()),
    # Proyectos nuevos: nombre en MAYÚSCULAS, lo más corto posible (máx. 2 palabras): «AGENDA-PERSONAL»
    # Sinónimos: «data solidaria» abre HUB. Mayúsculas y tildes dan igual.
    "alias": {
        "data solidaria": "HUB", "datasolidaria": "HUB", "data solidaria hub": "HUB", "el hub": "HUB",
        "crm": "CRM - GBA", "crm gba": "CRM - GBA", "crm de gba": "CRM - GBA",
        "geo": "geo-solidaria", "geosolidaria": "geo-solidaria", "geo solidaria": "geo-solidaria",
        "solidar ia": "SolidarIA",
        "bot de finanzas": "FINANZAS", "finanzas bot": "FINANZAS",
        "yarvis": "JARVIS", "el asistente": "JARVIS",
    },
    # Qué cuenta como proyecto en "activos": "mayusculas" (nombre en MAYÚSCULAS), "marcas"
    # (.git, package.json…) o "ambas". Cuando todos tus proyectos estén en mayúsculas, usa "mayusculas".
    "deteccion": "ambas",
    "ignorar": ["ACTAS", "Aplicaciones", "CARACTERIZACIÓN", "CARPETAS", "DOCUMENTOS_PERSONALES",
                "FOTOS_GRADO_ERICK", "Transcripciones", "LENGUAJES", "ESTUDIO", "PROYECTOS", "GBA"],
    "version": 2,
    "claude_code": {
        "presupuesto_tarea_usd": 2.0,
        "minutos_max_tarea": 30,
    },
}

MARCAS = {".git", "package.json", "requirements.txt", "pyproject.toml", "angular.json", "CLAUDE.md",
          ".vscode", "src", "frontend", "backend", "main.py", "index.html", "Dockerfile", "go.mod",
          "Cargo.toml", "manage.py", "app.py", "notebooks", ".venv", "venv"}
NO_ENTRAR = {"node_modules", ".git", "venv", ".venv", "__pycache__", "dist", "build", ".angular",
             ".next", "env", ".idea", ".mypy_cache", ".pytest_cache", "site-packages"}

_notify = None


def set_notify(fn):
    global _notify
    _notify = fn


async def _avisar(mensaje: str, botones: list | None = None):
    if _notify:
        await _notify({"tipo": "notificacion", "mensaje": mensaje, "botones": botones or []})


def config() -> dict:
    if not ARCHIVO.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        ARCHIVO.write_text(json.dumps(CONFIG_INICIAL, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        cfg = json.loads(ARCHIVO.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"⚠️ proyectos.json tiene un error de formato: {e}")
        return CONFIG_INICIAL
    if cfg.get("version", 1) < CONFIG_INICIAL["version"]:
        cfg["alias"] = {**CONFIG_INICIAL["alias"], **cfg.get("alias", {})}     # los tuyos mandan
        for k, v in CONFIG_INICIAL.items():
            cfg.setdefault(k, v)
        cfg["version"] = CONFIG_INICIAL["version"]
        _guardar_config(cfg)
    return {**CONFIG_INICIAL, **cfg}


def _guardar_config(cfg: dict):
    DATA.mkdir(parents=True, exist_ok=True)
    ARCHIVO.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def agregar_raiz(ruta: str, tipo: str = "activos") -> str:
    if not Path(ruta).exists():
        return f"⚠️ No existe la carpeta {ruta}."
    cfg = json.loads(ARCHIVO.read_text(encoding="utf-8")) if ARCHIVO.exists() else dict(CONFIG_INICIAL)
    lista = cfg.setdefault(tipo, [])
    if ruta not in lista:
        lista.append(ruta)
    _guardar_config(cfg)
    return f"✅ Ahora busco proyectos también en {ruta} ({tipo})."


def agregar_alias(apodo: str, carpeta: str):
    cfg = json.loads(ARCHIVO.read_text(encoding="utf-8")) if ARCHIVO.exists() else dict(CONFIG_INICIAL)
    cfg.setdefault("alias", {})[apodo] = carpeta
    _guardar_config(cfg)


# ════════════════════════════════════════════════════════════
#  Encontrar proyectos y subcarpetas
# ════════════════════════════════════════════════════════════

def _parece_proyecto(c: Path) -> bool:
    try:
        nombres = {h.name for h in c.iterdir()}
    except OSError:
        return False
    return bool(nombres & MARCAS) or any(n.endswith((".sln", ".ipynb", ".code-workspace")) for n in nombres)


def _en_mayusculas(nombre: str) -> bool:
    letras = [c for c in nombre if c.isalpha()]
    return bool(letras) and all(c.isupper() for c in letras)


def listar() -> list[dict]:
    cfg = config()
    regla = cfg.get("deteccion", "ambas")
    ignorar = {norm(x) for x in cfg.get("ignorar", [])}
    vistos, res = set(), []
    for tipo in ("activos", "archivo"):
        for raiz in cfg.get(tipo, []):
            r = Path(raiz)
            if not r.exists():
                continue
            for c in sorted(r.iterdir()):
                if not c.is_dir() or c.name.startswith(".") or norm(c.name) in ignorar:
                    continue
                if tipo == "activos":
                    es = {"mayusculas": _en_mayusculas(c.name), "marcas": _parece_proyecto(c)}
                    ok = es.get(regla) if regla in es else (es["mayusculas"] or es["marcas"])
                    if not ok:
                        continue
                if str(c).lower() in vistos:
                    continue
                vistos.add(str(c).lower())
                res.append({"nombre": c.name, "ruta": str(c), "tipo": tipo, "git": (c / ".git").exists()})
    return res


def _clave(t: str) -> str:
    return re.sub(r"[\s_\-]+", " ", norm(t)).strip()


def buscar_exacto(nombre: str) -> dict | None:
    """Solo coincidencia exacta de nombre o apodo (sin parecidos)."""
    q = _clave(nombre)
    alias = {_clave(k): v for k, v in config().get("alias", {}).items()}
    q = _clave(alias.get(q, q))
    for p in listar():
        k = _clave(p["nombre"])
        if k == q or k.replace(" ", "") == q.replace(" ", ""):
            return p
    return None


def buscar(nombre: str) -> dict | None:
    """Proyecto por nombre o apodo. Los activos ganan a los archivados con el mismo nombre."""
    q = _clave(nombre)
    if not q:
        return None
    alias = {_clave(k): v for k, v in config().get("alias", {}).items()}
    if q in alias:
        q = _clave(alias[q])
    proyectos = listar()
    for p in proyectos:                                     # exacto
        if _clave(p["nombre"]) == q or _clave(p["nombre"]).replace(" ", "") == q.replace(" ", ""):
            return p
    mejor, puntaje = None, 0.0
    for p in proyectos:
        k = _clave(p["nombre"])
        s = difflib.SequenceMatcher(None, q, k).ratio()
        if len(q) >= 3 and (k.startswith(q + " ") or k.startswith(q)):
            s = max(s, 0.88)
        if p["tipo"] == "activos":
            s += 0.02
        if s > puntaje:
            mejor, puntaje = p, s
    return mejor if puntaje >= 0.78 else None


def buscar_subcarpeta(proyecto: dict, nombre: str, profundidad: int = 4) -> Path | None:
    """'frontend' dentro de FINANZAS → la más cercana a la raíz que coincida."""
    q = _clave(nombre)
    nivel = [Path(proyecto["ruta"])]
    for _ in range(profundidad):
        siguiente, candidatos = [], []
        for carpeta in nivel:
            try:
                hijos = [h for h in carpeta.iterdir() if h.is_dir() and h.name not in NO_ENTRAR]
            except OSError:
                continue
            for h in hijos:
                k = _clave(h.name)
                if k == q:
                    return h
                if difflib.SequenceMatcher(None, q, k).ratio() >= 0.85:
                    candidatos.append(h)
                siguiente.append(h)
        if candidatos:
            return candidatos[0]
        nivel = siguiente
    return None


# ════════════════════════════════════════════════════════════
#  Abrir
# ════════════════════════════════════════════════════════════

def abrir_vscode(ruta: str | Path, nueva_ventana: bool = True) -> str:
    code = shutil.which("code")
    if not code:
        return "⚠️ No encontré el comando «code». En VS Code: Ctrl+Shift+P → «Shell Command: Install 'code' command»."
    pc.lanzar([code, *(["-n"] if nueva_ventana else ["-r"]), str(ruta)])
    return f"💻 Abriendo {Path(ruta).name} en VS Code."


def abrir_carpeta(ruta: str | Path) -> str:
    pc.abrir_ruta(str(ruta))
    return f"📁 Abriendo la carpeta {Path(ruta).name}."


def abrir_claude_code(ruta: str | Path) -> str:
    """Terminal en la carpeta con Claude Code listo para escribirle."""
    claude = shutil.which("claude")
    if not claude:
        return "⚠️ No encontré «claude» en el PATH."
    wt = shutil.which("wt")
    if wt:
        pc.lanzar([wt, "-d", str(ruta), "--title", f"Claude Code · {Path(ruta).name}", "cmd", "/k", claude])
    else:
        pc.lanzar(["cmd", "/k", claude], cwd=str(ruta))
    return f"🤖 Abriendo Claude Code en {Path(ruta).name}."


def abrir_terminales(ruta: str | Path, cantidad: int = 1, shell: str = "cmd") -> str:
    """Una o varias terminales (pestañas de Windows Terminal) en la carpeta."""
    cantidad = max(1, min(cantidad, 6))
    exe = {"powershell": shutil.which("pwsh") or "powershell", "cmd": "cmd"}[shell]
    wt = shutil.which("wt")
    for i in range(cantidad):
        if wt:
            pc.lanzar([wt, "-w", "jarvis", *(["nt"] if i else []), "-d", str(ruta), exe])
        else:
            pc.lanzar(["cmd", "/c", "start", "", "/D", str(ruta), exe])
    nombre = "PowerShell" if shell == "powershell" else "CMD"
    return f"🖥️ Abriendo {cantidad} {nombre} en {Path(ruta).name}."


CLAUDE_MD = """# {nombre}

Proyecto creado por Jarvis el {fecha}.

## Instrucciones para Claude Code
- Responde y comenta en español.
- Antes de cambios grandes, explica el plan en pocas líneas.
- No subas a git archivos de secretos (.env, claves, credenciales).

## Descripción
(Describe aquí de qué trata el proyecto, la tecnología y cómo se ejecuta.)
"""

GITIGNORE = ".env\n.env.*\nvenv/\n.venv/\nnode_modules/\n__pycache__/\ndist/\n*.log\n"


VACIAS = {"de", "del", "la", "el", "los", "las", "y", "e", "para", "un", "una", "con", "en", "por", "al", "mi", "mis",
          "proyecto", "nuevo", "nueva"}


def nombre_corto(nombre: str) -> str:
    """«agenda personal de tareas» → «AGENDA-PERSONAL». En MAYÚSCULAS, sin tildes, máx. 2 palabras."""
    t = re.sub(r"[^a-z0-9 ]+", " ", norm(nombre))
    palabras = [w for w in t.split() if w not in VACIAS] or t.split()
    return "-".join(palabras[:2]).upper()[:24].strip("-")


def crear(nombre: str, git: bool = True) -> dict:
    limpio = nombre_corto(nombre)
    if not limpio:
        return {"ok": False, "respuesta": "⚠️ Ese nombre no sirve para una carpeta."}
    destino = Path(config().get("nuevos_en") or _escritorio()) / limpio
    if destino.exists():
        return {"ok": False, "existe": True, "ruta": str(destino),
                "respuesta": f"Ya existe la carpeta {limpio}. La abro en lugar de crearla."}
    destino.mkdir(parents=True)
    (destino / "CLAUDE.md").write_text(CLAUDE_MD.format(nombre=limpio, fecha=pdb.hoy().isoformat()), encoding="utf-8")
    (destino / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    if git and shutil.which("git"):
        _git_sync(destino, ["init", "-b", "main"])
    largo = re.sub(r"\s+", " ", norm(nombre)).strip()
    if largo and _clave(largo) != _clave(limpio):
        agregar_alias(largo, limpio)                     # «agenda personal de tareas» también lo encuentra
    return {"ok": True, "ruta": str(destino), "respuesta": f"📂 Creé el proyecto {limpio} en el Escritorio."}


# ════════════════════════════════════════════════════════════
#  Git (comandos fijos; commit y push piden confirmación)
# ════════════════════════════════════════════════════════════

def _git_sync(ruta: Path, args: list[str]) -> tuple[int, str]:
    import subprocess
    r = subprocess.run(["git", "-C", str(ruta), *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    return r.returncode, (r.stdout + r.stderr).strip()


async def git(ruta: str | Path, *args: str) -> tuple[int, str]:
    codigo, salida = await asyncio.to_thread(_git_sync, Path(ruta), list(args))
    if "dubious ownership" in salida:
        salida += ("\n💡 Git no confía en la carpeta porque el backend corre como administrador. Ejecuta una vez: "
                   f'git config --global --add safe.directory "{Path(ruta).as_posix()}"')
    return codigo, salida


async def git_estado(p: dict) -> str:
    if not (Path(p["ruta"]) / ".git").exists():
        return f"📁 {p['nombre']} no es un repositorio git. ¿Quiere que lo inicialice?"
    _, rama = await git(p["ruta"], "branch", "--show-current")
    _, cortos = await git(p["ruta"], "status", "--porcelain")
    _, sync = await git(p["ruta"], "status", "-sb")
    _, ultimo = await git(p["ruta"], "log", "-1", "--format=%s (%cr)")
    lineas = [l for l in cortos.splitlines() if l.strip()]
    nuevos = sum(1 for l in lineas if l.startswith("??"))
    modificados = len(lineas) - nuevos
    cabecera = sync.splitlines()[0] if sync else ""
    adelante = re.search(r"ahead (\d+)", cabecera)
    atras = re.search(r"behind (\d+)", cabecera)
    partes = [f"🌿 {p['nombre']} · rama {rama or '?'}"]
    if not lineas:
        partes.append("✅ Sin cambios pendientes.")
    else:
        partes.append(f"✏️ {modificados} modificados · 🆕 {nuevos} nuevos sin seguimiento.")
        partes.append("\n".join(f"   {l}" for l in lineas[:8]) + ("\n   …" if len(lineas) > 8 else ""))
    if adelante:
        partes.append(f"⬆️ {adelante.group(1)} commits sin subir.")
    if atras:
        partes.append(f"⬇️ {atras.group(1)} commits por bajar (git pull).")
    if ultimo:
        partes.append(f"🕘 Último commit: {ultimo}")
    return "\n".join(partes)


SECRETOS = re.compile(r"(^|/)(\.env(\..+)?|credentials?\.json|.*\.pem|.*\.key|secrets?\..+)$", re.IGNORECASE)


async def secretos_sin_ignorar(ruta: str | Path) -> list[str]:
    """Archivos de secretos que entrarían en un commit (no están en .gitignore)."""
    _, cambios = await git(ruta, "status", "--porcelain", "-uall")
    archivos = [l[3:].strip().strip('"') for l in cambios.splitlines() if len(l) > 3]
    return [a for a in archivos if SECRETOS.search(a)]


async def git_commit(p: dict, mensaje: str) -> str:
    peligro = await secretos_sin_ignorar(p["ruta"])
    if peligro:
        return (f"🛑 No hice el commit: {', '.join(peligro[:3])} quedaría subido a git. "
                "Agrégalo al .gitignore y vuelve a pedirlo.")
    await git(p["ruta"], "add", "-A")
    codigo, salida = await git(p["ruta"], "commit", "-m", mensaje)
    if codigo != 0:
        return "ℹ️ No había nada que guardar." if "nothing to commit" in salida else f"⚠️ {salida[-300:]}"
    return f"✅ Commit en {p['nombre']}: «{mensaje}»."


async def git_push(p: dict) -> str:
    codigo, salida = await git(p["ruta"], "push")
    return f"⬆️ Cambios subidos de {p['nombre']}." if codigo == 0 else f"⚠️ No pude subir: {salida[-300:]}"


async def git_pull(p: dict) -> str:
    codigo, salida = await git(p["ruta"], "pull", "--ff-only")
    return f"⬇️ {p['nombre']} actualizado.\n{salida[-200:]}" if codigo == 0 else f"⚠️ No pude bajar: {salida[-300:]}"


# ════════════════════════════════════════════════════════════
#  Claude Code (sin ventana)
# ════════════════════════════════════════════════════════════

INSTRUCCION_VOZ = ("Responde en español. Tu respuesta la lee en voz alta un asistente llamado Jarvis: "
                   "máximo 6 líneas, sin bloques de código, sin tablas ni rutas largas.")
INSTRUCCION_TAREA = ("Responde en español. Al terminar, resume en 3 a 5 viñetas cortas qué cambiaste y si "
                     "falta algo por hacer. Nunca hagas git push ni borres el historial de git.")


def _sesion_clave(p: dict) -> str:
    return f"cc_sesion:{p['ruta'].lower()}"


def olvidar_sesion(p: dict):
    pdb.guardar_ajuste(_sesion_clave(p), None)


async def _claude(p: dict, prompt: str, args: list[str], limite_seg: int, seguir: bool) -> dict:
    claude = shutil.which("claude")
    if not claude:
        return {"ok": False, "texto": "⚠️ No encontré «claude» en el PATH."}
    sesion = pdb.ajuste(_sesion_clave(p)) if seguir else None
    cmd = [claude, "-p", "--output-format", "json", *args, *(["--resume", sesion] if sesion else [])]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=p["ruta"], stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        # La pregunta va por stdin: así no hay problemas con comillas ni tildes en Windows
        out, err = await asyncio.wait_for(proc.communicate(prompt.encode("utf-8")), limite_seg)
    except asyncio.TimeoutError:
        proc.kill()
        return {"ok": False, "texto": f"⏱️ Claude Code tardó más de {limite_seg // 60} min y lo detuve."}
    try:
        datos = json.loads(out.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return {"ok": False, "texto": f"⚠️ Claude Code no respondió bien: {(err or out).decode('utf-8', 'replace')[-300:]}"}
    if datos.get("session_id"):
        pdb.guardar_ajuste(_sesion_clave(p), datos["session_id"])
    costo = datos.get("total_cost_usd") or 0
    print(f"🤖 Claude Code · {p['nombre']} · {datos.get('duration_ms', 0) / 1000:.0f} s · ~${costo:.3f}")
    return {"ok": not datos.get("is_error"), "texto": (datos.get("result") or "").strip(), "costo": costo}


async def preguntar(p: dict, pregunta: str, seguir: bool = True, agente: str | None = None) -> str:
    """Solo lectura: puede leer archivos y usar git status/log/diff, pero no cambiar nada."""
    r = await _claude(p, pregunta, ["--permission-mode", "dontAsk", "--permission-prompts", "none",
                                    "--append-system-prompt", INSTRUCCION_VOZ, *(["--agent", agente] if agente else [])],
                      300, seguir and not agente)
    quien = f"Agente {agente}" if agente else "Claude Code"
    return f"🤖 {quien} ({p['nombre']}):\n{r['texto']}" if r["texto"] else "⚠️ Sin respuesta de Claude Code."


TAREAS = DATA / "cc_tareas"
PERMITIDOS_TAREA = ["Bash(git status *)", "Bash(git diff *)", "Bash(git log *)", "Bash(npm *)", "Bash(npx *)",
                    "Bash(ng *)", "Bash(python *)", "Bash(pip *)", "Bash(pytest *)"]


async def tarea(p: dict, encargo: str, agente: str | None = None):
    """Edita el proyecto con Claude Code y avisa al terminar. Llamar solo tras confirmación.

    Corre como proceso aparte que escribe su resultado en data/cc_tareas/: si el backend se
    reinicia (p. ej. porque la tarea editó el propio Jarvis), el aviso llega igual al volver."""
    cfg = config().get("claude_code", {})
    claude = shutil.which("claude")
    if not claude:
        await _avisar("⚠️ No encontré «claude» en el PATH.")
        return
    respaldo = ""
    if (Path(p["ruta"]) / ".git").exists():
        _, cambios = await git(p["ruta"], "status", "--porcelain")
        if cambios.strip():
            peligro = await secretos_sin_ignorar(p["ruta"])
            if peligro:
                await _avisar(f"🛑 No lancé Claude Code en {p['nombre']}: {', '.join(peligro[:3])} no está en el "
                              ".gitignore y el respaldo lo metería en git. Agrégalo y vuelve a pedirlo.")
                return
            await git(p["ruta"], "add", "-A")
            await git(p["ruta"], "commit", "-m", f"Jarvis: respaldo antes de Claude Code ({datetime.now():%Y-%m-%d %H:%M})")
        _, respaldo = await git(p["ruta"], "rev-parse", "--short", "HEAD")

    TAREAS.mkdir(parents=True, exist_ok=True)
    tid = datetime.now().strftime("%Y%m%d-%H%M%S")
    (TAREAS / f"{tid}.prompt").write_text(encargo, encoding="utf-8")
    args = [claude, "-p", "--output-format", "json", "--permission-mode", "acceptEdits", "--permission-prompts", "none",
            "--allowedTools", ",".join(PERMITIDOS_TAREA),
            "--max-budget-usd", str(cfg.get("presupuesto_tarea_usd", 2.0)),
            "--append-system-prompt", INSTRUCCION_TAREA, *(["--agent", agente] if agente else [])]
    import subprocess
    banderas = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW) \
        if pc.ES_WINDOWS else 0
    with open(TAREAS / f"{tid}.prompt", "rb") as entrada, open(TAREAS / f"{tid}.salida.json", "wb") as salida, \
            open(TAREAS / f"{tid}.error.txt", "wb") as error:
        proc = subprocess.Popen(args, cwd=p["ruta"], stdin=entrada, stdout=salida, stderr=error,
                                creationflags=banderas, **({} if pc.ES_WINDOWS else {"start_new_session": True}))
    meta = {"id": tid, "proyecto": p["nombre"], "ruta": p["ruta"], "encargo": encargo, "agente": agente,
            "respaldo": respaldo, "pid": proc.pid, "inicio": datetime.now().isoformat(timespec="seconds"),
            "limite_min": int(cfg.get("minutos_max_tarea", 30)), "avisado": False}
    (TAREAS / f"{tid}.meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    quien = f"El agente «{agente}»" if agente else "Claude Code"
    await _avisar(f"🤖 {quien} empezó en {p['nombre']}: «{encargo[:120]}». Le aviso cuando termine.")


def _vivo(pid: int) -> bool:
    try:
        import psutil
        return psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except Exception:
        return False


async def _cerrar_tarea(meta: dict, ruta_meta: Path, cortada: bool = False):
    salida = TAREAS / f"{meta['id']}.salida.json"
    try:
        datos = json.loads(salida.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        err = (TAREAS / f"{meta['id']}.error.txt")
        datos = {"is_error": True, "result": (err.read_text(encoding="utf-8", errors="replace")[-400:]
                                              if err.exists() else "") or "Sin respuesta."}
    if cortada:
        datos = {"is_error": True, "result": f"Tardó más de {meta['limite_min']} min y la detuve."}
    n = 0
    if meta.get("respaldo"):
        _, cambios = await git(meta["ruta"], "status", "--porcelain")
        n = len([l for l in cambios.splitlines() if l.strip()])
    pie = (f"\n\n📝 {n} archivos cambiados (sin commit). Revíselos en VS Code. Para deshacer: "
           f"«Jarvis, deshaz los cambios de {meta['proyecto']}»." if n else "")
    costo = datos.get("total_cost_usd") or 0
    quien = f"El agente «{meta['agente']}»" if meta.get("agente") else "Claude Code"
    await _avisar(f"{'⚠️' if datos.get('is_error') else '✅'} {quien} terminó en {meta['proyecto']} (~${costo:.2f}):\n"
                  f"{(datos.get('result') or '').strip()[:1500]}{pie}")
    meta["avisado"] = True
    ruta_meta.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


async def vigilar_tareas():
    """Cada 10 s revisa las tareas de Claude Code: avisa las terminadas y corta las que se pasan de tiempo."""
    while True:
        try:
            for ruta_meta in sorted(TAREAS.glob("*.meta.json")) if TAREAS.exists() else []:
                meta = json.loads(ruta_meta.read_text(encoding="utf-8"))
                if meta.get("avisado"):
                    continue
                minutos = (datetime.now() - datetime.fromisoformat(meta["inicio"])).total_seconds() / 60
                if _vivo(meta["pid"]):
                    if minutos > meta["limite_min"]:
                        import psutil
                        try:
                            for h in psutil.Process(meta["pid"]).children(recursive=True):
                                h.kill()
                            psutil.Process(meta["pid"]).kill()
                        except Exception:
                            pass
                        await _cerrar_tarea(meta, ruta_meta, cortada=True)
                    continue
                await _cerrar_tarea(meta, ruta_meta)
        except Exception as e:
            print(f"⚠️ Vigilando tareas de Claude Code: {e}")
        await asyncio.sleep(10)


def tareas_en_curso() -> list[dict]:
    res = []
    for ruta_meta in TAREAS.glob("*.meta.json") if TAREAS.exists() else []:
        meta = json.loads(ruta_meta.read_text(encoding="utf-8"))
        if not meta.get("avisado"):
            res.append(meta)
    return res


# ════════════════════════════════════════════════════════════
#  Agentes por proyecto (subagentes de Claude Code en .claude/agents/)
# ════════════════════════════════════════════════════════════

def agentes(p: dict) -> list[dict]:
    """Subagentes del proyecto: [{nombre, descripcion}] leídos del encabezado de cada .md."""
    res = []
    carpeta = Path(p["ruta"]) / ".claude" / "agents"
    for f in sorted(carpeta.glob("*.md")) if carpeta.exists() else []:
        texto = f.read_text(encoding="utf-8", errors="replace")
        enc = re.match(r"^---\s*\n(.*?)\n---", texto, re.S)
        datos = dict(re.findall(r"^(\w+):\s*(.+)$", enc.group(1), re.M)) if enc else {}
        res.append({"nombre": datos.get("name", f.stem).strip(), "descripcion": datos.get("description", "").strip()})
    return res


def buscar_agente(p: dict, nombre: str) -> dict | None:
    q = _clave(nombre)
    mejor, puntaje = None, 0.0
    for a in agentes(p):
        for c in (a["nombre"], a["nombre"].replace("-", " ")):
            s = difflib.SequenceMatcher(None, q, _clave(c)).ratio()
            if _clave(c).startswith(q) or q in _clave(c):
                s = max(s, 0.85)
            if s > puntaje:
                mejor, puntaje = a, s
    return mejor if puntaje >= 0.7 else None


def _slug(texto: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", norm(texto)).strip("-")[:40] or "agente"


async def crear_agente(p: dict, nombre: str, proposito: str):
    """Claude Code analiza el proyecto y escribe el subagente con el contexto necesario."""
    slug = _slug(nombre)
    encargo = (f"Crea un subagente de Claude Code llamado «{slug}» en .claude/agents/{slug}.md. Su propósito: "
               f"{proposito}.\nAntes, analiza este proyecto (estructura, tecnologías, convenciones, CLAUDE.md) y "
               "escribe en el prompt del subagente el contexto que necesita para trabajar bien aquí. Usa el formato "
               "oficial: encabezado YAML con name, description (clara, para que se sepa cuándo usarlo) y tools si "
               "conviene limitarlas; después el prompt en español. No modifiques ningún otro archivo.")
    await tarea(p, encargo)


async def deshacer_cambios(p: dict) -> str:
    """Vuelve al último commit guardando lo deshecho en un stash (se puede recuperar).
    Llamar solo tras confirmación."""
    codigo, salida = await git(p["ruta"], "stash", "push", "-u", "-m", f"Jarvis: deshecho {datetime.now():%Y-%m-%d %H:%M}")
    if codigo != 0:
        return f"⚠️ No pude deshacer: {salida[-200:]}"
    if "No local changes" in salida:
        return f"ℹ️ {p['nombre']} no tenía cambios sin guardar."
    return (f"↩️ {p['nombre']} volvió al último commit. Lo deshecho quedó guardado; si lo quiere de vuelta: "
            "`git stash pop`.")