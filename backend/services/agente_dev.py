"""
backend/services/agente_dev.py — Agente programador de Jarvis (Claude Code en el PC)

Jarvis le encarga trabajo cuando:
  • el señor pide algo que Jarvis todavía no sabe hacer (herramienta «agente_programador»), o lo
    pide directo: «Jarvis, pídele al agente que …»;
  • de noche hubo errores nuevos (scheduler.revisar_errores → encargar(tipo="errores")).

Cómo trabaja (seguro por diseño):
  1. Crea una COPIA del repo en una rama nueva (git worktree en %LOCALAPPDATA%/JarvisAgente/<id>),
     desde origin/main. Nunca toca la carpeta desde la que corre Jarvis.
  2. Lanza Claude Code sin pantalla (claude -p), con CLAUDE.md como contexto, permisos limitados
     (leer/editar, python, git local; sin push) y tope de tiempo y de costo. Corre como proceso
     aparte: si el agente de Jarvis se reinicia, el aviso llega igual al volver.
  3. Al terminar avisa por Telegram con el resumen y los botones
        [✅ Aplicar] [🔍 Ver cambios] [🗑️ Descartar]
  4. Solo con «Aplicar»: rebase sobre origin/main y push a main → el servidor se despliega solo
     (y vuelve atrás solo si el backend no arranca). Luego actualiza la carpeta del PC y, si cambió
     algo del backend, reinicia el agente.

La copia NO tiene .env ni backend/data: el agente programador nunca ve claves ni datos personales.
Por defecto usa la sesión de Claude Code del señor (su plan); con "usar_api_key": true usa la API.

Configuración: backend/data/agente_dev.json (se crea sola).
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from .music_service import norm

RAIZ = Path(__file__).resolve().parents[2]
DATA = RAIZ / "backend" / "data"
ARCHIVO = DATA / "agente_dev.json"
TAREAS = DATA / "agente_dev"
ES_WINDOWS = sys.platform == "win32"
SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)

CONFIG_INICIAL = {
    "presupuesto_usd": 2.0,          # tope por tarea (si su versión de Claude Code lo admite)
    "minutos_max": 30,
    "max_turnos": 80,
    "modelo": "",                    # vacío = el de su Claude Code
    "usar_api_key": False,           # False = su sesión de Claude Code; True = ANTHROPIC_API_KEY de Jarvis
    "rama_principal": "main",
    "tarea_programada": "Jarvis Agente",
}

PERMITIDOS = ["Read", "Edit", "Write", "Glob", "Grep", "WebSearch", "WebFetch",
              "Bash(git status*)", "Bash(git diff*)", "Bash(git log*)", "Bash(git show*)", "Bash(git add*)",
              "Bash(git commit*)", "Bash(git restore*)", "Bash(git mv*)", "Bash(git rm*)",
              "Bash(python *)", "Bash(py *)", "Bash(ls*)", "Bash(dir*)"]
PROHIBIDOS = ["Bash(git push*)", "Bash(git remote*)", "Bash(git checkout main*)", "Bash(git reset --hard*)",
              "Bash(curl*)", "Bash(pip *)", "Bash(npm *)", "Bash(rm -rf*)"]

SECRETOS = re.compile(r"(^|/)(\.env(\.(?!example$).+)?|credentials?(/|\.json)|.*\.pem|.*\.key|secrets?\..+|"
                      r".*\.db|backend/data/)", re.IGNORECASE)

INSTRUCCION = """Eres el AGENTE PROGRAMADOR de Jarvis, el asistente personal del señor Erick. Lee CLAUDE.md antes de \
empezar: ahí está cómo funciona Jarvis y sus reglas.

Trabajas en una COPIA del repositorio, en una rama propia. Reglas:
- Haz el cambio mínimo y limpio que resuelve la tarea, siguiendo el estilo del código (español, docstrings).
- Verifica: `python -m py_compile` en cada .py que cambies y, si puedes, una prueba corta con python \
(sin .env: no llames APIs reales). No hay node_modules: revisa el frontend con mucho cuidado a mano.
- Al terminar haz UN commit (git add + git commit) con mensaje en español que empiece por «Agente: ». NO hagas push.
- Nunca crees ni leas .env, credenciales, claves ni backend/data. Nunca automatices pagos ni el envío de correos.
- Si la tarea es imposible, riesgosa o ambigua, no cambies nada y explica por qué.
- Tu respuesta final es para el señor (la leerá en Telegram), en español, máximo 10 líneas: qué cambiaste, \
cómo usarlo (la frase exacta para decirle a Jarvis) y si hay algo que él deba hacer."""

_notify = None
_soporta: dict = {}
_procesos: dict = {}                 # id → Popen (mientras este proceso siga vivo)


def set_notify(fn):
    global _notify
    _notify = fn


async def _avisar(mensaje: str, botones: list | None = None):
    if _notify:
        await _notify({"tipo": "privado", "mensaje": mensaje, "botones": botones or []})


def config() -> dict:
    DATA.mkdir(parents=True, exist_ok=True)
    if not ARCHIVO.exists():
        ARCHIVO.write_text(json.dumps(CONFIG_INICIAL, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        return {**CONFIG_INICIAL, **json.loads(ARCHIVO.read_text(encoding="utf-8"))}
    except Exception:
        return dict(CONFIG_INICIAL)


def _base_copias() -> Path:
    return Path(os.getenv("LOCALAPPDATA") or Path.home()) / "JarvisAgente"


# ── git ───────────────────────────────────────────────────────

def _git_sync(ruta: Path, args: list[str], timeout: int = 120) -> tuple[int, str]:
    r = subprocess.run(["git", "-C", str(ruta), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, creationflags=SIN_VENTANA)
    return r.returncode, (r.stdout + r.stderr).strip()


async def git(ruta: Path, *args: str, timeout: int = 120) -> tuple[int, str]:
    return await asyncio.to_thread(_git_sync, Path(ruta), list(args), timeout)


# ── Tareas ────────────────────────────────────────────────────

def _metas() -> list[tuple[Path, dict]]:
    if not TAREAS.exists():
        return []
    res = []
    for p in sorted(TAREAS.glob("*.meta.json")):
        try:
            res.append((p, json.loads(p.read_text(encoding="utf-8"))))
        except Exception:
            pass
    return res


def _meta(tid: str) -> tuple[Path, dict] | tuple[None, None]:
    ruta = TAREAS / f"{tid}.meta.json"
    if not ruta.exists():
        return None, None
    return ruta, json.loads(ruta.read_text(encoding="utf-8"))


def _guardar(ruta: Path, meta: dict):
    ruta.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def en_curso() -> dict | None:
    return next((m for _, m in _metas() if m.get("estado") == "trabajando"), None)


def _slug(texto: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", norm(texto))[:30].strip("-") or "tarea"


def _soporta_bandera(claude: str, bandera: str) -> bool:
    if "ayuda" not in _soporta:
        try:
            r = subprocess.run([claude, "--help"], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=30, creationflags=SIN_VENTANA)
            _soporta["ayuda"] = r.stdout + r.stderr
        except Exception:
            _soporta["ayuda"] = ""
    return bandera in _soporta["ayuda"]


def _entorno(cfg: dict) -> dict:
    """Sin las claves del .env de Jarvis (el agente programador no las necesita ni debe verlas)."""
    env = dict(os.environ)
    try:
        from dotenv import dotenv_values
        for clave in dotenv_values(RAIZ / ".env"):
            if not (cfg.get("usar_api_key") and clave == "ANTHROPIC_API_KEY"):
                env.pop(clave, None)
    except Exception:
        pass
    if not cfg.get("usar_api_key"):
        env.pop("ANTHROPIC_API_KEY", None)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _prompt_errores(errores: list[dict]) -> str:
    partes = ["Revisa estos errores que tuvo Jarvis en las últimas horas y arregla los que sean bugs del código.",
              "Para cada uno decide: (a) bug de Jarvis → arréglalo; (b) externo o pasajero (red, PC apagado, "
              "servicio caído, límite de la API, mensaje mal entendido) → NO cambies código, solo explícalo.",
              "Si ninguno necesita cambios, no hagas commit.", ""]
    for i, e in enumerate(errores, 1):
        partes.append(f"### Error {i} · {e.get('origen', '?')} · {e.get('veces', 1)} veces · último {e.get('ultima', '')}")
        partes.append(e.get("texto", ""))
        if e.get("detalle"):
            partes.append("```\n" + e["detalle"][-2500:] + "\n```")
    return "\n".join(partes)


async def encargar(tarea: str, tipo: str = "mejora", errores: list[dict] | None = None) -> str:
    """Lanza Claude Code en una copia del repo. Devuelve el texto para el señor."""
    from .metricas import es_prueba
    if es_prueba():
        return "🧪 (prueba) Le encargaría la tarea al agente programador."
    actual = en_curso()
    if actual:
        return (f"🤖 El agente programador ya está trabajando en «{actual['titulo']}» (desde las "
                f"{actual['inicio'][11:16]}). Le aviso cuando termine; luego le encargo esto.")
    cfg = config()
    claude = shutil.which("claude")
    if not claude:
        return "⚠️ No encontré Claude Code («claude») en el PATH del PC."
    if not shutil.which("git"):
        return "⚠️ No encontré git en el PC."
    principal = cfg["rama_principal"]
    codigo, salida = await git(RAIZ, "fetch", "-q", "origin", principal, timeout=180)
    if codigo != 0:
        return f"⚠️ No pude traer lo último de GitHub: {salida[-200:]}"

    TAREAS.mkdir(parents=True, exist_ok=True)
    tid = datetime.now().strftime("%m%d%H%M%S")
    titulo = (tarea if tipo == "mejora" else f"Revisar {len(errores or [])} errores")[:90]
    rama = f"agente/{tid}-{_slug(titulo)}"
    copia = _base_copias() / tid
    copia.parent.mkdir(parents=True, exist_ok=True)
    codigo, salida = await git(RAIZ, "worktree", "add", "-b", rama, str(copia), f"origin/{principal}")
    if codigo != 0:
        return f"⚠️ No pude preparar la copia de trabajo: {salida[-300:]}"

    encargo = tarea if tipo == "mejora" else _prompt_errores(errores or [])
    # Instrucciones + tarea por stdin (no como argumento: en Windows, con claude.cmd, los saltos de línea se dañan)
    (TAREAS / f"{tid}.prompt").write_text(f"{INSTRUCCION}\n\n## Tarea\n{encargo}\n", encoding="utf-8")
    args = [claude, "-p", "--output-format", "json", "--permission-mode", "acceptEdits",
            "--allowedTools", ",".join(PERMITIDOS), "--disallowedTools", ",".join(PROHIBIDOS),
            "--max-turns", str(cfg["max_turnos"])]
    if cfg.get("modelo"):
        args += ["--model", cfg["modelo"]]
    if cfg.get("presupuesto_usd") and _soporta_bandera(claude, "--max-budget-usd"):
        args += ["--max-budget-usd", str(cfg["presupuesto_usd"])]
    banderas = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | SIN_VENTANA) if ES_WINDOWS else 0
    with open(TAREAS / f"{tid}.prompt", "rb") as entrada, open(TAREAS / f"{tid}.salida.json", "wb") as sal, \
            open(TAREAS / f"{tid}.error.txt", "wb") as err:
        proc = subprocess.Popen(args, cwd=str(copia), stdin=entrada, stdout=sal, stderr=err, env=_entorno(cfg),
                                creationflags=banderas, **({} if ES_WINDOWS else {"start_new_session": True}))
    _procesos[tid] = proc
    meta = {"id": tid, "tipo": tipo, "titulo": titulo, "rama": rama, "copia": str(copia), "pid": proc.pid,
            "inicio": datetime.now().isoformat(timespec="seconds"), "limite_min": int(cfg["minutos_max"]),
            "estado": "trabajando", "firmas": [e["firma"] for e in (errores or []) if e.get("firma")]}
    _guardar(TAREAS / f"{tid}.meta.json", meta)
    if tipo == "errores":
        return f"🛠️ Hubo {len(errores or [])} errores nuevos: el agente programador ya los está revisando."
    return f"🤖 Listo, señor: el agente programador empezó con «{titulo}». Le aviso por Telegram cuando termine."


def _vivo(meta: dict) -> bool:
    proc = _procesos.get(meta["id"])
    if proc is not None:
        return proc.poll() is None
    try:
        import psutil
        return psutil.pid_exists(meta["pid"]) and psutil.Process(meta["pid"]).status() != psutil.STATUS_ZOMBIE
    except ImportError:                    # sin psutil: terminó cuando ya escribió su respuesta
        salida = TAREAS / f"{meta['id']}.salida.json"
        return not (salida.exists() and salida.stat().st_size > 0)
    except Exception:
        return False


def _matar(pid: int):
    try:
        import psutil
        p = psutil.Process(pid)
        for h in p.children(recursive=True):
            h.kill()
        p.kill()
    except Exception:
        pass


async def _limpiar(meta: dict):
    await git(RAIZ, "worktree", "remove", "--force", meta["copia"])
    await git(RAIZ, "branch", "-D", meta["rama"])
    await git(RAIZ, "worktree", "prune")


async def _cerrar(ruta: Path, meta: dict, cortada: bool = False):
    tid = meta["id"]
    try:
        datos = json.loads((TAREAS / f"{tid}.salida.json").read_text(encoding="utf-8", errors="replace"))
    except Exception:
        err = TAREAS / f"{tid}.error.txt"
        datos = {"is_error": True, "result": (err.read_text(encoding="utf-8", errors="replace")[-500:]
                                              if err.exists() else "") or "Sin respuesta de Claude Code."}
    if cortada:
        datos = {"is_error": True, "result": f"Tardó más de {meta['limite_min']} min y lo detuve."}
    costo = datos.get("total_cost_usd") or 0
    resumen = (datos.get("result") or "").strip()[:1500]
    copia = Path(meta["copia"])
    principal = config()["rama_principal"]

    # Lo que haya quedado sin commit también cuenta
    _, pendientes = await git(copia, "status", "--porcelain")
    if pendientes.strip() and not cortada:
        await git(copia, "add", "-A")
        await git(copia, "commit", "-m", f"Agente: {meta['titulo'][:60]}")
    _, commits = await git(copia, "log", "--oneline", f"origin/{principal}..HEAD")
    _, stat = await git(copia, "diff", "--stat", f"origin/{principal}...HEAD")
    commits = [c for c in commits.splitlines() if c.strip()]
    meta["costo"] = costo

    if not commits or cortada:
        meta["estado"] = "sin_cambios"
        _guardar(ruta, meta)
        await _limpiar(meta)
        if meta["tipo"] == "errores":
            from . import errores
            errores.silenciar(meta.get("firmas") or [], dias=3)      # ya revisados: no insistir mañana
        icono = "⚠️" if datos.get("is_error") else "🤖"
        await _avisar(f"{icono} Agente programador — {meta['titulo']} (sin cambios en el código, ~${costo:.2f}):\n"
                      f"{resumen}")
        return

    _, archivos = await git(copia, "diff", "--name-only", f"origin/{principal}...HEAD")
    peligro = [a for a in archivos.splitlines() if SECRETOS.search(a)]
    meta.update(estado="listo", archivos=archivos.splitlines(), commits=commits)
    _guardar(ruta, meta)
    ultima = stat.splitlines()[-1].strip() if stat else ""
    aviso = (f"\n🛑 OJO: toca archivos sensibles ({', '.join(peligro[:3])}). No lo aplique." if peligro else "")
    await _avisar(
        f"✅ Agente programador — {meta['titulo']} (~${costo:.2f})\n\n{resumen}\n\n📝 {ultima}{aviso}",
        [[{"texto": "✅ Aplicar", "data": f"chat:agente aplicar {tid}"},
          {"texto": "🔍 Ver cambios", "data": f"chat:agente cambios {tid}"}],
         [{"texto": "🗑️ Descartar", "data": f"chat:agente descartar {tid}"}]])


async def vigilar():
    """Cada 15 s: avisa las tareas terminadas y corta las que se pasan de tiempo."""
    while True:
        try:
            for ruta, meta in _metas():
                if meta.get("estado") != "trabajando":
                    continue
                minutos = (datetime.now() - datetime.fromisoformat(meta["inicio"])).total_seconds() / 60
                if _vivo(meta):
                    if minutos > meta["limite_min"]:
                        _matar(meta["pid"])
                        await _cerrar(ruta, meta, cortada=True)
                    continue
                await _cerrar(ruta, meta)
        except Exception as e:
            print(f"⚠️ Vigilando al agente programador: {e!r}")
        await asyncio.sleep(15)


# ── Aplicar · ver · descartar ─────────────────────────────────

async def cambios(tid: str) -> str:
    ruta, meta = _meta(tid)
    if not meta or meta.get("estado") != "listo":
        return "Esa propuesta ya no está disponible."
    principal = config()["rama_principal"]
    _, stat = await git(Path(meta["copia"]), "diff", "--stat", f"origin/{principal}...HEAD")
    _, diff = await git(Path(meta["copia"]), "diff", f"origin/{principal}...HEAD")
    archivo = TAREAS / f"{tid}.diff"
    archivo.write_text(diff, encoding="utf-8")
    try:
        from . import telegram_bot
        await telegram_bot.send_document_to_owner(str(archivo), f"Cambios de «{meta['titulo'][:60]}»")
    except Exception:
        pass
    corto = diff if len(diff) < 2500 else diff[:2500] + "\n… (el resto en el archivo adjunto)"
    return f"🔍 {meta['titulo']}\n{stat}\n\n{corto}"


async def descartar(tid: str) -> str:
    ruta, meta = _meta(tid)
    if not meta or meta.get("estado") not in ("listo", "trabajando"):
        return "Esa propuesta ya no está disponible."
    if meta["estado"] == "trabajando":
        _matar(meta["pid"])
    await _limpiar(meta)
    meta["estado"] = "descartado"
    _guardar(ruta, meta)
    if meta.get("firmas"):
        from . import errores
        errores.silenciar(meta["firmas"], dias=7)
    return f"🗑️ Descarté «{meta['titulo']}». No se cambió nada."


async def aplicar(tid: str) -> str:
    ruta, meta = _meta(tid)
    if not meta or meta.get("estado") != "listo":
        return "Esa propuesta ya no está disponible (¿ya la aplicó o la descartó?)."
    if any(SECRETOS.search(a) for a in meta.get("archivos", [])):
        return "🛑 No la aplico: toca archivos sensibles. Descártela."
    cfg = config()
    principal = cfg["rama_principal"]
    copia = Path(meta["copia"])
    codigo, salida = await git(copia, "fetch", "-q", "origin", principal, timeout=180)
    if codigo != 0:
        return f"⚠️ No pude conectarme a GitHub: {salida[-200:]}"
    codigo, salida = await git(copia, "rebase", f"origin/{principal}")
    if codigo != 0:
        await git(copia, "rebase", "--abort")
        return ("⚠️ Mientras el agente trabajaba, main cambió en los mismos archivos y no encajan. "
                "Descártela y vuelva a pedírselo.")
    codigo, salida = await git(copia, "push", "origin", f"HEAD:{principal}", timeout=180)
    if codigo != 0:
        return f"⚠️ No pude subir el cambio a GitHub: {salida[-300:]}"
    _, commit = await git(copia, "rev-parse", "--short", "HEAD")
    archivos = meta.get("archivos", [])
    await _limpiar(meta)
    meta.update(estado="aplicado", commit=commit)
    _guardar(ruta, meta)

    partes = [f"✅ Aplicado ({commit}). El servidor se actualiza en ~2 min "
              "(si algo falla al arrancar, vuelve solo a la versión anterior)."]
    # La carpeta del PC: traer el cambio (si no hay conflicto con lo que el señor esté editando)
    _, rama_pc = await git(RAIZ, "branch", "--show-current")
    reiniciar = False
    if rama_pc.strip() == principal:
        codigo, salida = await git(RAIZ, "pull", "--ff-only", "origin", principal, timeout=180)
        if codigo == 0:
            reiniciar = any(a.startswith("backend/") for a in archivos)
        else:
            partes.append("⚠️ No pude actualizar la carpeta del PC (tiene cambios propios). Haga «git pull» "
                          "cuando termine y reinicie el agente.")
    else:
        partes.append(f"ℹ️ La carpeta del PC está en la rama «{rama_pc.strip()}»: haga «git pull» en main.")
    if reiniciar:
        partes.append("🔄 Reinicio el agente del PC en unos segundos para cargar el cambio.")
        asyncio.get_running_loop().call_later(6, _reiniciar_agente)
    return "\n".join(partes)


def _reiniciar_agente():
    """Vuelve a lanzar la tarea programada y cierra este proceso (Windows). Fuera de Windows no hace nada."""
    from .seguridad import ROL
    if not ES_WINDOWS or ROL != "agente":
        return
    tarea = config().get("tarea_programada", "Jarvis Agente")
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
                          f"Start-Sleep 4; Start-ScheduledTask -TaskName '{tarea}'"],
                         creationflags=subprocess.DETACHED_PROCESS | SIN_VENTANA)
    except Exception as e:
        print(f"⚠️ No pude reiniciar el agente: {e!r}")
        return
    os._exit(0)


def estado() -> str:
    actual = en_curso()
    if actual:
        minutos = int((datetime.now() - datetime.fromisoformat(actual["inicio"])).total_seconds() / 60)
        return f"🤖 El agente programador lleva {minutos} min con «{actual['titulo']}»."
    listos = [m for _, m in _metas() if m.get("estado") == "listo"]
    if listos:
        return "🤖 Propuestas esperando su aprobación:\n" + "\n".join(f"• {m['titulo']} (id {m['id']})" for m in listos)
    return "🤖 El agente programador está libre."


async def cancelar() -> str:
    actual = en_curso()
    if not actual:
        return "El agente programador no está trabajando en nada."
    return await descartar(actual["id"])


# ── Atajos (corren en el PC) ──────────────────────────────────

async def manejar(texto: str, origen: str = "pc") -> dict | None:
    t = norm(texto)
    t = re.sub(r"^(?:oye |hey )?jarvis,? ", "", t)
    m = re.fullmatch(r"agente (aplicar|cambios|descartar) ([\w-]+)", t)
    if m:
        fn = {"aplicar": aplicar, "cambios": cambios, "descartar": descartar}[m.group(1)]
        return {"respuesta": await fn(m.group(2)), "accion": None}
    m = re.match(r"(?:pidele|pide|encargale|encarga|dile|ordenale)(?: le)? al agente(?: programador)?"
                 r"(?: que| de| para)?\s+(.{6,})", t)
    if m:
        crudo = re.split(r"agente(?: programador)?(?: que| de| para)?\s+", texto, maxsplit=1, flags=re.I)
        return {"respuesta": await encargar((crudo[1] if len(crudo) > 1 else m.group(1)).strip()), "accion": None}
    if re.fullmatch(r"(?:que (?:esta haciendo|hace)|como va|estado del) (?:el )?agente(?: programador)?", t):
        return {"respuesta": estado(), "accion": None}
    if re.fullmatch(r"(?:cancela|deten|para) (?:la tarea del |al )?agente(?: programador)?", t):
        return {"respuesta": await cancelar(), "accion": None}
    return None
