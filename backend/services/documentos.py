"""
backend/services/documentos.py — Crear Word (.docx) y Excel (.xlsx) (Fase 14)

- markdown_a_docx(): convierte el Markdown que escribe la IA (títulos #, viñetas -, listas 1.,
  tablas |a|b|, **negrita**) en un Word con estilo sobrio. Lo usan las actas y «crea un documento».
- crear_excel(): hojas con encabezados y filas, columnas ajustadas y encabezado congelado.

Requiere en el venv de Jarvis:  pip install python-docx openpyxl
"""
import re
from datetime import datetime
from pathlib import Path

from . import proyectos as pr

AZUL = (0x1F, 0x3A, 0x5F)


def carpeta_documentos() -> Path:
    c = pr._escritorio() / "Documentos Jarvis"
    c.mkdir(parents=True, exist_ok=True)
    return c


def nombre_archivo(titulo: str, extension: str) -> str:
    limpio = re.sub(r'[<>:"/\\|?*\n\r]+', " ", titulo).strip()[:80] or "Documento"
    return f"{limpio}.{extension}"


def _sin_pisar(ruta: Path) -> Path:
    if not ruta.exists():
        return ruta
    return ruta.with_name(f"{ruta.stem} ({datetime.now():%H%M%S}){ruta.suffix}")


# ════════════════════════════════════════════════════════════
#  Word
# ════════════════════════════════════════════════════════════

def _texto_con_negrita(parrafo, texto: str):
    for i, parte in enumerate(re.split(r"\*\*(.+?)\*\*", texto)):
        if parte:
            r = parrafo.add_run(parte.replace("*", "") if i % 2 == 0 else parte)
            r.bold = i % 2 == 1


def markdown_a_docx(markdown: str, destino: Path, plantilla: Path | None = None) -> Path:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    doc = Document(str(plantilla)) if plantilla and plantilla.exists() else Document()
    if plantilla and plantilla.exists():
        # De la plantilla se conservan estilos, márgenes, encabezado/pie y logos; su contenido se borra
        cuerpo = doc.element.body
        for hijo in list(cuerpo):
            if not hijo.tag.endswith("sectPr"):
                cuerpo.remove(hijo)
    estilo = doc.styles["Normal"]
    estilo.font.name = "Calibri"
    estilo.font.size = Pt(11)

    lineas = markdown.replace("\r", "").split("\n")
    i = 0
    primero = True
    while i < len(lineas):
        linea = lineas[i].rstrip()
        if not linea.strip():
            i += 1
            continue
        # Tabla Markdown
        if linea.strip().startswith("|") and i + 1 < len(lineas) and re.match(r"^\s*\|?[\s:-]+\|", lineas[i + 1]):
            filas = []
            while i < len(lineas) and lineas[i].strip().startswith("|"):
                if not re.match(r"^\s*\|?[\s:|-]+$", lineas[i]):
                    filas.append([c.strip() for c in lineas[i].strip().strip("|").split("|")])
                i += 1
            ncol = max(len(f) for f in filas)
            tabla = doc.add_table(rows=len(filas), cols=ncol)
            tabla.style = "Table Grid"
            for r, fila in enumerate(filas):
                for c in range(ncol):
                    celda = tabla.cell(r, c)
                    celda.text = ""
                    _texto_con_negrita(celda.paragraphs[0], fila[c] if c < len(fila) else "")
                    if r == 0:
                        for run in celda.paragraphs[0].runs:
                            run.bold = True
            doc.add_paragraph()
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", linea)
        if m:
            nivel = len(m.group(1))
            if primero and nivel == 1:
                p = doc.add_heading(m.group(2).replace("*", ""), level=0)
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            else:
                p = doc.add_heading(m.group(2).replace("*", ""), level=min(nivel, 3))
            for run in p.runs:
                run.font.color.rgb = RGBColor(*AZUL)
        elif re.match(r"^\s*[-*•]\s+", linea):
            sangria = len(linea) - len(linea.lstrip())
            p = doc.add_paragraph(style="List Bullet 2" if sangria >= 2 else "List Bullet")
            _texto_con_negrita(p, re.sub(r"^\s*[-*•]\s+", "", linea))
        elif re.match(r"^\s*\d+[.)]\s+", linea):
            p = doc.add_paragraph(style="List Number")
            _texto_con_negrita(p, re.sub(r"^\s*\d+[.)]\s+", "", linea))
        elif re.match(r"^-{3,}$", linea.strip()):
            pass
        else:
            _texto_con_negrita(doc.add_paragraph(), linea.strip())
        primero = False
        i += 1
    destino = _sin_pisar(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(destino))
    return destino


# ════════════════════════════════════════════════════════════
#  Excel
# ════════════════════════════════════════════════════════════

def crear_excel(titulo: str, hojas: list[dict], carpeta: Path | None = None) -> Path:
    """hojas = [{"nombre": "Gastos", "columnas": ["Fecha", "Concepto", "Valor"], "filas": [[…], …]}]"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    wb.remove(wb.active)
    for h in hojas or [{"nombre": "Hoja1", "columnas": [], "filas": []}]:
        ws = wb.create_sheet(str(h.get("nombre") or "Hoja")[:31])
        cols = h.get("columnas") or []
        if cols:
            ws.append(cols)
            for c in ws[1]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor="1F3A5F")
                c.alignment = Alignment(horizontal="center")
            ws.freeze_panes = "A2"
        for fila in h.get("filas") or []:
            ws.append(fila)
        for i, col in enumerate(ws.columns, start=1):
            ancho = max((len(str(c.value)) for c in col if c.value is not None), default=8)
            ws.column_dimensions[col[0].column_letter].width = min(max(10, ancho + 2), 60)
    destino = _sin_pisar((carpeta or carpeta_documentos()) / nombre_archivo(titulo, "xlsx"))
    wb.save(str(destino))
    return destino


def crear_word(titulo: str, contenido_markdown: str, carpeta: Path | None = None) -> Path:
    md = contenido_markdown if contenido_markdown.lstrip().startswith("#") else f"# {titulo}\n\n{contenido_markdown}"
    return markdown_a_docx(md, (carpeta or carpeta_documentos()) / nombre_archivo(titulo, "docx"))