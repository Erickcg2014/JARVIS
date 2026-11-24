"""
backend/services/actas_service.py — Agente de actas (Fase 14)

«Jarvis, haz el acta del último audio» (o mandar el audio por Telegram con «acta» en el texto):
  1. Transcribe con TU proyecto Transcripciones (main_faster.py, large-v3, GPU si hay), usando su
     propio venv. Jarvis no modifica ese proyecto: lo llama con un script puente.
  2. Claude redacta el acta con TU prompt (backend/data/prompt_acta.txt).
  3. Genera el Word en Escritorio/ACTAS, lo abre en el PC y lo manda por Telegram.
Todo corre en segundo plano y avisa en cada paso.

backend/data/actas.json (se crea solo):
  transcripciones: carpeta del proyecto · python: su venv · salida_actas: carpeta de las actas
  modelo: modelo de Claude para redactar (por defecto el de Jarvis) · plantilla: .docx opcional
"""
import asyncio
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

from . import documentos
from . import productividad_db as pdb
from . import proyectos as pr

DATA = Path(__file__).resolve().parents[1] / "data"
CONFIG = DATA / "actas.json"
PROMPT = DATA / "prompt_acta.txt"
EJEMPLO = DATA / "acta_ejemplo.docx"      # tu acta de ejemplo: estructura para Claude y diseño para el Word
PUENTE = Path(__file__).resolve().parents[1] / "externos" / "transcribir_uno.py"
EXT_AUDIO = (".mp3", ".m4a", ".wav", ".ogg", ".opus", ".mp4", ".webm", ".aac", ".flac")
MAX_CARACTERES = 350_000          # ~90k tokens; más largo se resume por partes

PROMPT_INICIAL = """Eres un asistente experto en redactar actas de reunión formales en español (Colombia).
A partir de la transcripción (con marcas de tiempo), redacta el acta completa y profesional.

Estructura obligatoria:
# Acta de reunión: <tema principal>
- **Fecha:** <si se menciona; si no, la fecha indicada abajo>
- **Hora:** <inicio – fin según las marcas de tiempo>
- **Modalidad:** <presencial / virtual, si se deduce>
- **Asistentes:** <nombres mencionados; si no hay, «No se identificaron en el audio»>

## Objetivo de la reunión
## Temas tratados
(Un subtítulo ### por tema con un resumen claro y los puntos clave en viñetas.)
## Decisiones
## Compromisos
| Compromiso | Responsable | Fecha |
## Pendientes y riesgos
## Próxima reunión

Reglas: no inventes nombres, cifras ni fechas; si algo no está claro, escribe «Por confirmar».
Corrige muletillas y errores de transcripción sin cambiar el sentido. Tono formal y conciso.
"""


def config() -> dict:
    escritorio = pr._escritorio()
    base = {"transcripciones": str(escritorio / "Transcripciones"),
            "python": str(escritorio / "Transcripciones" / "venv" / "Scripts" / "python.exe"),
            "salida_actas": str(escritorio / "ACTAS"), "modelo": "", "plantilla": "",
            "max_horas_transcripcion": 3}
    if not CONFIG.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps(base, ensure_ascii=False, indent=2), encoding="utf-8")
    if not PROMPT.exists():
        PROMPT.write_text(PROMPT_INICIAL, encoding="utf-8")
    try:
        return {**base, **json.loads(CONFIG.read_text(encoding="utf-8"))}
    except Exception:
        return base


_notify = None
_en_curso: dict = {}


def set_notify(fn):
    global _notify
    _notify = fn


async def _avisar(mensaje: str):
    if _notify:
        await _notify({"tipo": "notificacion", "mensaje": mensaje, "botones": []})


def estado() -> str:
    if not _en_curso:
        return "No hay actas en proceso."
    minutos = int((time.time() - _en_curso["inicio"]) / 60)
    return f"📝 Acta de «{_en_curso['audio']}»: {_en_curso['paso']} (hace {minutos} min)."


def ultimo_audio() -> Path | None:
    carpeta = Path(config()["transcripciones"]) / "audios"
    audios = [a for a in carpeta.glob("*") if a.suffix.lower() in EXT_AUDIO] if carpeta.exists() else []
    return max(audios, key=lambda a: a.stat().st_mtime) if audios else None


def buscar_audio(nombre: str) -> Path | None:
    carpeta = Path(config()["transcripciones"]) / "audios"
    from .music_service import norm
    q = norm(nombre)
    for a in sorted(carpeta.glob("*"), key=lambda a: -a.stat().st_mtime) if carpeta.exists() else []:
        if a.suffix.lower() in EXT_AUDIO and q in norm(a.stem):
            return a
    return None


def texto_de_docx(ruta: Path, limite: int = 15000) -> str:
    """Texto de un .docx (párrafos y tablas en orden), marcando títulos y tablas para que Claude vea la estructura."""
    from docx import Document
    doc = Document(str(ruta))
    partes = []
    for bloque in doc.element.body.iterchildren():
        if bloque.tag.endswith("}p"):
            from docx.text.paragraph import Paragraph
            p = Paragraph(bloque, doc)
            if p.text.strip():
                estilo = (p.style.name or "").lower()
                marca = "# " if "title" in estilo or "título" in estilo else \
                        "## " if "heading" in estilo or "título" in estilo else ""
                partes.append(marca + p.text.strip())
        elif bloque.tag.endswith("}tbl"):
            from docx.table import Table
            for fila in Table(bloque, doc).rows:
                partes.append("| " + " | ".join(c.text.strip() for c in fila.cells) + " |")
    return "\n".join(partes)[:limite]


# ════════════════════════════════════════════════════════════
#  Pasos
# ════════════════════════════════════════════════════════════

async def _transcribir(audio: Path) -> Path:
    cfg = config()
    base = Path(cfg["transcripciones"])
    salida = base / "salida"
    for candidato in (salida / f"{audio.stem}_minutos.txt", salida / f"{audio.stem}.txt"):
        if candidato.exists():
            return candidato                                  # ya estaba transcrito
    python = cfg["python"] if Path(cfg["python"]).exists() else "python"
    log = DATA / "actas_transcripcion.log"
    with open(log, "wb") as salida_log:
        proc = await asyncio.create_subprocess_exec(
            python, str(PUENTE), str(base), str(audio), cwd=str(base),
            stdout=salida_log, stderr=asyncio.subprocess.STDOUT)
        try:
            await asyncio.wait_for(proc.wait(), float(cfg["max_horas_transcripcion"]) * 3600)
        except asyncio.TimeoutError:
            proc.kill()
            raise RuntimeError("La transcripción tardó demasiado y la detuve.")
    for candidato in (salida / f"{audio.stem}_minutos.txt", salida / f"{audio.stem}.txt"):
        if candidato.exists():
            return candidato
    cola = log.read_text(encoding="utf-8", errors="replace")[-500:]
    raise RuntimeError(f"La transcripción no generó archivo. Últimas líneas:\n{cola}")


async def _redactar(transcripcion: str, audio: Path, titulo: str | None) -> str:
    from . import ai_service
    cfg = config()
    sistema = PROMPT.read_text(encoding="utf-8")
    if EJEMPLO.exists():
        sistema += ("\n\nACTA DE EJEMPLO (sigue EXACTAMENTE su estructura, orden de secciones, títulos, tablas y "
                    "estilo de redacción; el contenido es solo de muestra, no lo copies):\n" + texto_de_docx(EJEMPLO))
    sistema += ("\n\nFORMATO DE SALIDA (obligatorio para convertirlo a Word): Markdown simple. "
                "# título, ## secciones, ### subtemas, viñetas con «- », listas numeradas «1. », tablas con «|», "
                "negrita con **texto**. Sin bloques de código ni emojis.")
    fecha = datetime.fromtimestamp(audio.stat().st_mtime).strftime("%d/%m/%Y")
    texto = transcripcion
    if len(texto) > MAX_CARACTERES:                           # reunión muy larga: notas por partes
        partes = [texto[i:i + MAX_CARACTERES // 2] for i in range(0, len(texto), MAX_CARACTERES // 2)]
        notas = []
        for n, parte in enumerate(partes, 1):
            r = await ai_service._claude_llamar(
                model=cfg["modelo"] or None, max_tokens=3000, timeout=240,
                system="Extrae notas detalladas (temas, decisiones, compromisos con responsable y fecha, cifras) de "
                       "este fragmento de transcripción de una reunión. En español, en viñetas.",
                messages=[{"role": "user", "content": f"Fragmento {n}/{len(partes)}:\n{parte}"}])
            notas.append("".join(b.text for b in r.content if b.type == "text"))
        texto = "NOTAS POR PARTES DE LA REUNIÓN:\n\n" + "\n\n".join(notas)
    pedido = (f"Fecha del audio: {fecha}. Archivo: {audio.name}."
              + (f" Título sugerido: {titulo}." if titulo else "")
              + f"\n\nTRANSCRIPCIÓN:\n{texto}")
    r = await ai_service._claude_llamar(model=cfg["modelo"] or None, max_tokens=8000, timeout=300,
                                        system=sistema, messages=[{"role": "user", "content": pedido}])
    return "".join(b.text for b in r.content if b.type == "text").strip()


async def _proceso(audio: Path, titulo: str | None, origen: str):
    cfg = config()
    _en_curso.update(audio=audio.name, inicio=time.time(), paso="transcribiendo")
    try:
        await _avisar(f"📝 Empecé el acta de «{audio.name}». Primero la transcripción (con GPU suele tardar "
                      "una fracción de la duración del audio). Le aviso al terminar.")
        txt = await _transcribir(audio)
        _en_curso["paso"] = "redactando el acta"
        await _avisar("📝 Transcripción lista. Ahora redacto el acta…")
        md = await _redactar(txt.read_text(encoding="utf-8", errors="replace"), audio, titulo)
        m = re.search(r"^#\s+(.+)$", md, re.M)
        nombre = f"{datetime.fromtimestamp(audio.stat().st_mtime):%Y-%m-%d} " + \
                 (titulo or (m.group(1).replace("Acta de reunión:", "").strip() if m else audio.stem))
        carpeta = Path(cfg["salida_actas"])
        (carpeta / documentos.nombre_archivo(nombre, "md")).parent.mkdir(parents=True, exist_ok=True)
        (carpeta / documentos.nombre_archivo(nombre, "md")).write_text(md, encoding="utf-8")
        plantilla = Path(cfg["plantilla"]) if cfg.get("plantilla") else (EJEMPLO if EJEMPLO.exists() else None)
        docx = documentos.markdown_a_docx(md, carpeta / documentos.nombre_archivo(nombre, "docx"), plantilla)
        if origen == "pc":
            from . import pc_control
            pc_control.abrir_ruta(str(docx))
        await _avisar(f"✅ Acta lista: {docx.name}\n📁 {docx.parent}")
        from . import telegram_bot
        if hasattr(telegram_bot, "send_document_to_owner"):
            await telegram_bot.send_document_to_owner(docx, f"📝 {docx.stem}")
    except Exception as e:
        await _avisar(f"⚠️ No pude terminar el acta de «{audio.name}»: {e}")
    finally:
        _en_curso.clear()


def iniciar(audio: Path | None = None, titulo: str | None = None, origen: str = "pc") -> str:
    if _en_curso:
        return estado() + " Espere a que termine."
    audio = audio or ultimo_audio()
    if not audio or not audio.exists():
        carpeta = Path(config()["transcripciones"]) / "audios"
        return f"No encontré audios. Ponga el archivo en {carpeta} o envíemelo por Telegram con la palabra «acta»."
    _en_curso.update(audio=audio.name, inicio=time.time(), paso="en cola")
    asyncio.create_task(_proceso(audio, titulo, origen))
    return f"📝 Listo, señor: preparo el acta de «{audio.name}». Le aviso en cada paso."


# ════════════════════════════════════════════════════════════
#  Atajos de chat/voz
# ════════════════════════════════════════════════════════════

async def manejar(texto: str, origen: str = "pc") -> dict | None:
    from .music_service import norm
    from . import metricas
    t = re.sub(r"[¿?¡!.,;]+", " ", norm(texto)).strip()
    t = re.sub(r"^(?:oye |hey )?jarvis\s+", "", t)
    if re.fullmatch(r"(?:estado del acta|como va el acta|ya esta el acta|va el acta)", t):
        return {"respuesta": estado(), "accion": None}
    m = re.match(r"^(?:haz|hazme|crea|creame|genera|prepara|arma|redacta)\s+(?:el|un|una|la)?\s*acta"
                 r"(?:\s+de\s+la\s+reunion)?(?:\s+de\s+(?:hoy|ayer))?"
                 r"(?:\s+(?:del|con el)\s+(?:ultimo\s+)?audio(?:\s+(?P<n>.+))?)?(?:\s+titulada\s+(?P<t>.+))?$", t)
    if not m:
        return None
    if metricas.es_prueba():
        return {"respuesta": "🧪 Iniciaría el acta del último audio.", "accion": None}
    audio = buscar_audio(m.group("n")) if m.group("n") else None
    if m.group("n") and not audio:
        return {"respuesta": f"No encontré un audio que se llame «{m.group('n')}» en la carpeta de Transcripciones.",
                "accion": None}
    return {"respuesta": iniciar(audio, m.group("t"), origen), "accion": None}