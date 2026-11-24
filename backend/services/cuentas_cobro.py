"""
backend/services/cuentas_cobro.py — Cuenta de cobro + Informe de gestión (GBA)

Cada mes:
  · Día 24 (10:00): «¿Hay novedades para la cuenta de cobro?» → [Sin novedad] [Hay novedad]
  · Día 25 (08:00): genera ambos documentos (o antes si el señor dice «realiza la cuenta de cobro»).
    Si el contrato termina dentro del mes (15/12), se generan ESE día con 15 días prorrateados.
  · Después: recordatorio diario de subirlos al Drive hasta «ya subí la cuenta de cobro».

Documentos (Word, con el formato de las plantillas de octubre, y PDF si hay Word/LibreOffice):
  GBA/CuentasDeCobro/<MES>/CUENTA_DE_COBRO_<MES>_ERICK.docx|pdf
  GBA/CuentasDeCobro/<MES>/<AAAAMMDD>_V001_FTO_GBA_DS_Informe de Gestión de Actividades.docx|pdf

REGLAS DE FECHAS (verificadas antes de entregar, ver validar()):
  · Periodo = del día 1 (o inicio del contrato) al último día REAL del mes (o fin del contrato).
  · Pago en mes comercial de 30 días: días = min(día_fin, 30) − día_inicio + 1 → valor = mensual × días / 30.
  · Fecha de los documentos = último día del periodo. Número de cuenta consecutivo.
  · Balance: pagado + a pagar + saldo = valor total del contrato.
  · Festivos y cumpleaños NO se descuentan (cláusula octava).
"""
import asyncio
import calendar
import json
import os
import re
import shutil
import subprocess
from copy import deepcopy
from datetime import date, datetime, timedelta
from pathlib import Path

from . import productividad_db as pdb

GBA_DIR = Path(os.getenv("GBA_DIR", r"C:\Users\Erick\OneDrive\Escritorio\GBA"))
CONFIG = Path(__file__).resolve().parent.parent / "data" / "gba.json"

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]

CONFIG_INICIAL = {
    "contratista": {"nombre": "Erick Santiago Camargo García", "cedula": "1091965444", "celular": "3208880658",
                    "direccion": "Calle 44 #8-63", "email": "ercamargog@gmail.com"},
    "contratante": {"razon_social": "SMART MARKETING LATAM SAS", "nit": "901.150.462-0", "entidad": "GBA Latam"},
    "contrato": {
        "numero": "2026-1", "inicio": "2026-09-16", "fin": "2026-12-15",
        "valor_total": 15000000, "valor_mensual": 5000000, "supervisor": "Óscar Caicedo",
        "dependencia": "Gobierno de Datos",
        "obligaciones": [
            "Apoyar la identificación, inventario y caracterización técnica de las bases de datos, sistemas, esquemas, tablas, vistas, archivos y demás fuentes de información priorizadas en el proyecto.",
            "Analizar y documentar las estructuras y los metadatos técnicos de las fuentes de información, incluyendo tablas, campos, tipos de datos, formatos, relaciones, restricciones, llaves, dominios y periodicidad de actualización.",
            "Elaborar, actualizar y validar diccionarios de datos, catálogos, fichas de caracterización, matrices de inventario y demás artefactos requeridos para la gestión de metadatos y activos de información.",
            "Apoyar el diseño, construcción, ejecución, prueba y documentación de procesos de extracción, transformación y carga de datos, ETL/ELT, de acuerdo con las especificaciones y estándares técnicos establecidos.",
            "Ejecutar consultas, perfilamientos y validaciones sobre las fuentes de información para identificar inconsistencias, duplicidades, valores nulos, formatos no estandarizados y demás hallazgos relacionados con la calidad de los datos.",
            "Apoyar la definición, implementación, ejecución y seguimiento de reglas y controles de calidad de datos, documentando sus resultados, incidencias, evidencias y acciones de mejora.",
            "Contribuir a la documentación del linaje, los flujos de información, las integraciones y las relaciones entre sistemas, fuentes, procesos y consumidores de datos.",
            "Mantener actualizada la documentación técnica de las actividades realizadas, incluyendo consultas, scripts, configuraciones, procedimientos, resultados, incidencias, controles de versiones y evidencias de ejecución.",
            "Participar en las reuniones técnicas, funcionales y de seguimiento del proyecto, reportando avances, hallazgos, riesgos, dependencias y necesidades de información, y atendiendo las observaciones formuladas por los líderes del equipo.",
            "Atender oportunamente las actividades, análisis, validaciones, mesas de trabajo y solicitudes técnicas o funcionales asignadas por la Gerencia del Proyecto, siempre que se relacionen con el objeto contractual y contribuyan al cumplimiento de los entregables y del cronograma del proyecto.",
        ],
    },
    # Lo ya cobrado (para el consecutivo y el balance). El agente agrega una entrada por cada cuenta generada.
    "cuentas": [
        {"numero": 1, "desde": "2026-09-16", "hasta": "2026-09-30", "valor": 2500000, "fecha": "2026-10-05"},
        {"numero": 2, "desde": "2026-10-01", "hasta": "2026-10-31", "valor": 5000000, "fecha": "2026-10-31"},
    ],
    "firma": "PERSONAL/FIRMA MIA.jpg",          # relativa a GBA_DIR
    "adjuntar_rut": False,                       # solo se adjuntó el primer mes
    "plantillas": {"cuenta": "CuentasDeCobro/PLANTILLAS/cuenta_de_cobro.docx",
                   "informe": "CuentasDeCobro/PLANTILLAS/informe_de_gestion.docx",
                   "desde_mes": "OCTUBRE"},
}


# ════════════════════════════════════════════════════════════
#  Configuración
# ════════════════════════════════════════════════════════════

def config() -> dict:
    if not CONFIG.exists():
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps(CONFIG_INICIAL, ensure_ascii=False, indent=2), encoding="utf-8")
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def guardar_config(c: dict):
    CONFIG.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")


def _d(s: str) -> date:
    return date.fromisoformat(s)


# ════════════════════════════════════════════════════════════
#  Cálculos (fechas, prorrateo, balance)
# ════════════════════════════════════════════════════════════

def periodo(anio: int, mes: int, c: dict | None = None) -> dict | None:
    """Periodo cobrable del mes dentro del contrato, o None si el mes no tiene días de contrato."""
    c = c or config()
    ini, fin = _d(c["contrato"]["inicio"]), _d(c["contrato"]["fin"])
    ultimo = calendar.monthrange(anio, mes)[1]
    desde = max(date(anio, mes, 1), ini)
    hasta = min(date(anio, mes, ultimo), fin)
    if desde > hasta:
        return None
    completo = desde.day == 1 and hasta.day == ultimo
    dias = 30 if completo else min(hasta.day, 30) - desde.day + 1           # mes comercial
    valor = round(c["contrato"]["valor_mensual"] * dias / 30)
    pagado = sum(x["valor"] for x in c["cuentas"] if _d(x["hasta"]) < desde)
    previas = [x for x in c["cuentas"] if _d(x["hasta"]) < desde]
    numero = (max((x["numero"] for x in previas), default=0)) + 1
    return {"anio": anio, "mes": mes, "desde": desde, "hasta": hasta, "fecha": hasta, "dias": dias,
            "completo": completo, "valor": valor, "numero": numero, "pagado": pagado,
            "saldo": c["contrato"]["valor_total"] - pagado - valor, "ultimo_del_contrato": hasta == fin}


def validar(p: dict, c: dict) -> list[str]:
    """Revisión de fechas y valores ANTES de entregar. Devuelve los problemas encontrados."""
    errores = []
    ini, fin = _d(c["contrato"]["inicio"]), _d(c["contrato"]["fin"])
    if not (ini <= p["desde"] <= p["hasta"] <= fin):
        errores.append(f"El periodo {p['desde']}–{p['hasta']} se sale del contrato ({ini}–{fin}).")
    ultimo = calendar.monthrange(p["anio"], p["mes"])[1]
    if p["hasta"] != fin and p["hasta"].day != ultimo:
        errores.append(f"El periodo debería terminar el {ultimo} (último día del mes).")
    if p["fecha"] != p["hasta"]:
        errores.append("La fecha del documento no coincide con el último día del periodo.")
    if p["saldo"] < 0:
        errores.append(f"El balance queda negativo ({p['saldo']}): se estaría cobrando más que el contrato.")
    if p["ultimo_del_contrato"] and p["saldo"] != 0:
        errores.append(f"Es la última cuenta del contrato pero queda un saldo de {pesos(p['saldo'])}.")
    ya = [x for x in c["cuentas"] if x["desde"] == p["desde"].isoformat()]
    if ya:
        errores.append(f"Ya existe la cuenta N° {ya[0]['numero']:03d} para este periodo.")
    return errores


# ════════════════════════════════════════════════════════════
#  Formatos
# ════════════════════════════════════════════════════════════

def pesos(v: int) -> str:
    """5000000 → $5’000.000 (estilo de las cuentas de cobro)."""
    s = f"{v:,}".replace(",", ".")
    partes = s.split(".")
    if len(partes) >= 3:                          # millones con apóstrofo
        s = ".".join(partes[:-2]) + "’" + ".".join(partes[-2:])
    return "$" + s


def miles(v: int) -> str:
    """15000000 → 15.000.000"""
    return f"{v:,}".replace(",", ".")


_U = ["", "UNO", "DOS", "TRES", "CUATRO", "CINCO", "SEIS", "SIETE", "OCHO", "NUEVE", "DIEZ", "ONCE", "DOCE", "TRECE",
      "CATORCE", "QUINCE", "DIECISÉIS", "DIECISIETE", "DIECIOCHO", "DIECINUEVE", "VEINTE", "VEINTIUNO", "VEINTIDÓS",
      "VEINTITRÉS", "VEINTICUATRO", "VEINTICINCO", "VEINTISÉIS", "VEINTISIETE", "VEINTIOCHO", "VEINTINUEVE"]
_D = ["", "", "", "TREINTA", "CUARENTA", "CINCUENTA", "SESENTA", "SETENTA", "OCHENTA", "NOVENTA"]
_C = ["", "CIENTO", "DOSCIENTOS", "TRESCIENTOS", "CUATROCIENTOS", "QUINIENTOS", "SEISCIENTOS", "SETECIENTOS",
      "OCHOCIENTOS", "NOVECIENTOS"]


def _cientos(n: int) -> str:
    if n == 0:
        return ""
    if n == 100:
        return "CIEN"
    c, r = divmod(n, 100)
    if r < 30:
        resto = _U[r]
    else:
        d, u = divmod(r, 10)
        resto = _D[d] + (f" Y {_U[u]}" if u else "")
    return " ".join(x for x in (_C[c], resto) if x)


def _un(t: str) -> str:
    """«VEINTIUNO MIL» → «VEINTIÚN MIL», «UNO» → «UN» delante de MIL/MILLONES."""
    return re.sub(r"VEINTIUNO$", "VEINTIÚN", re.sub(r"\bUNO$", "UN", t))


def en_letras(n: int) -> str:
    """5000000 → 'CINCO MILLONES DE PESOS' · 2500000 → 'DOS MILLONES QUINIENTOS MIL PESOS'."""
    mill, resto = divmod(n, 1_000_000)
    mil, uni = divmod(resto, 1000)
    partes = []
    if mill:
        partes.append("UN MILLÓN" if mill == 1 else _un(_cientos(mill)) + " MILLONES")
    if mil:
        partes.append("MIL" if mil == 1 else _un(_cientos(mil)) + " MIL")
    if uni:
        partes.append(_cientos(uni))
    texto = " ".join(partes) or "CERO"
    return texto + (" DE PESOS" if mill and not resto else " PESOS")


def fecha_larga(d: date) -> str:
    return f"{d.day:02d} de {MESES[d.month - 1]} de {d.year}"


def fecha_corta(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def texto_periodo(p: dict) -> str:
    """'Noviembre de 2026' o 'diciembre del 1 al 15 del 2026' (como en septiembre)."""
    m = MESES[p["mes"] - 1]
    if p["completo"]:
        return f"{m.capitalize()} de {p['anio']}"
    return f"{m} del {p['desde'].day} al {p['hasta'].day} del {p['anio']}"


def carpeta_mes(p: dict) -> Path:
    return GBA_DIR / "CuentasDeCobro" / MESES[p["mes"] - 1].upper()


# ════════════════════════════════════════════════════════════
#  Seguridad social (planilla pagada)
# ════════════════════════════════════════════════════════════

PENSION = r"PORVENIR|PROTECCI|COLFONDOS|SKANDIA|COLPENSIONES"
ARL = r"\bARL\b|POSITIVA|COLMENA|BOL[IÍ]VAR"
SALUD = r"EPS|SANITAS|COMPENSAR|FAMISANAR|SALUD TOTAL|COOSALUD|MUTUAL|ALIANSALUD|CAPRESOCA"


def _texto_pdf(ruta: Path) -> str:
    try:
        from pypdf import PdfReader
        paginas = PdfReader(str(ruta)).pages
        try:
            return "\n".join(pg.extract_text(extraction_mode="layout") or "" for pg in paginas)
        except TypeError:                                   # pypdf antiguo
            return "\n".join(pg.extract_text() or "" for pg in paginas)
    except Exception:
        try:
            return subprocess.run(["pdftotext", "-layout", str(ruta), "-"], capture_output=True, text=True).stdout
        except Exception:
            return ""


def leer_planilla(ruta: Path) -> dict | None:
    """Del PDF de SuAporte / Enlace Operativo: número de planilla, fecha de pago y valor por concepto."""
    t = _texto_pdf(ruta)
    if not t:
        return None
    num = re.search(r"N[uú]mero\s+Planilla\s*:?\s*(\d{5,})", t, re.I)
    fecha = re.search(r"\bFecha\s*:?\s*(\d{4}-\d{2}-\d{2})", t)
    valores = {}
    for linea in t.splitlines():
        m = re.search(r"\$\s*([\d.,]+)", linea)
        if not m:
            continue
        v = int(re.sub(r"[.,]", "", m.group(1)))
        if re.search(ARL, linea, re.I):
            valores.setdefault("arl", v)
        elif re.search(PENSION, linea, re.I):
            valores.setdefault("pension", v)
        elif re.search(SALUD, linea, re.I):
            valores.setdefault("salud", v)
    total = re.search(r"Total a Pagar\s*:?\s*\$\s*([\d.,]+)", t, re.I)
    if not (num and fecha and len(valores) == 3):
        return None
    datos = {"planilla": num.group(1), "fecha": fecha.group(1), **valores}
    per = re.search(r"Periodo de Cotizaci[oó]n Para Salud\s+(\w+) de (\d{4})", t, re.I)
    if per and per.group(1).lower() in MESES:
        datos["periodo"] = f"{per.group(2)}-{MESES.index(per.group(1).lower()) + 1:02d}"
    if total:
        datos["total"] = int(re.sub(r"[.,]", "", total.group(1)))
    return datos


def buscar_planilla(p: dict) -> tuple[Path | None, dict | None]:
    carpeta = carpeta_mes(p)
    if carpeta.exists():
        for f in sorted(carpeta.glob("*.pdf")):
            if re.search(r"seguridad|planilla|pago", f.name, re.I) and not re.search(r"cuenta|informe", f.name, re.I):
                return f, leer_planilla(f)
    return None, None


def aportes_esperados(valor_mes: int, dias: int = 30) -> dict:
    """Independiente: IBC = 40 % del valor mensual. Pensión 16 %, salud 12,5 %, ARL riesgo I 0,522 %.
    Se redondea al múltiplo de 100 superior, como hace el operador."""
    ibc = round(valor_mes * 0.4)
    r = lambda x: int(-(-x // 100) * 100)
    return {"ibc": ibc, "dias": dias, "pension": r(ibc * 0.16), "salud": r(ibc * 0.125), "arl": r(ibc * 0.00522)}


# ════════════════════════════════════════════════════════════
#  Word: utilidades
# ════════════════════════════════════════════════════════════

def _poner(par, texto: str):
    """Reemplaza el texto del párrafo conservando el formato del primer run."""
    if not par.runs:
        par.add_run(texto)
        return
    par.runs[0].text = texto
    for r in par.runs[1:]:
        r._r.getparent().remove(r._r)


def _celda(cell, texto: str):
    _poner(cell.paragraphs[0], texto)
    for p in cell.paragraphs[1:]:
        p._p.getparent().remove(p._p)


def _celdas(fila):
    vistas, res = set(), []
    for c in fila.cells:
        if id(c._tc) not in vistas:
            vistas.add(id(c._tc))
            res.append(c)
    return res


def _firma(par, ruta: Path, ancho_cm: float = 4.5):
    from docx.shared import Cm
    if ruta and ruta.exists():
        par.add_run().add_picture(str(ruta), width=Cm(ancho_cm))
        return True
    return False


def a_pdf(docx: Path) -> Path | None:
    """Word (docx2pdf, en Windows) o LibreOffice. Si no hay ninguno, solo queda el Word."""
    pdf = docx.with_suffix(".pdf")
    try:
        from docx2pdf import convert
        convert(str(docx), str(pdf))
        return pdf if pdf.exists() else None
    except Exception:
        pass
    for exe in ("soffice", "libreoffice", r"C:\Program Files\LibreOffice\program\soffice.exe"):
        try:
            subprocess.run([exe, "--headless", "--convert-to", "pdf", "--outdir", str(docx.parent), str(docx)],
                           capture_output=True, timeout=120, check=True)
            if pdf.exists():
                return pdf
        except Exception:
            continue
    return None


def _plantilla(tipo: str, c: dict) -> Path:
    ruta = GBA_DIR / c["plantillas"][tipo]
    if not ruta.exists():                                 # primera vez: copia la de octubre como plantilla
        origen = GBA_DIR / "CuentasDeCobro" / c["plantillas"]["desde_mes"]
        patron = "CUENTA_DE_COBRO*.docx" if tipo == "cuenta" else "*Informe de Gesti*.docx"
        encontrados = sorted(origen.glob(patron))
        if not encontrados:
            raise FileNotFoundError(f"No encuentro la plantilla de {tipo} en {origen}")
        ruta.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(encontrados[0], ruta)
    return ruta


# ════════════════════════════════════════════════════════════
#  Cuenta de cobro
# ════════════════════════════════════════════════════════════

def generar_cuenta(p: dict, c: dict, destino: Path, firmar: bool = True) -> Path:
    from docx import Document
    doc = Document(str(_plantilla("cuenta", c)))
    pars = doc.paragraphs
    for i, par in enumerate(pars):
        t = par.text.strip()
        if t.startswith("Bogotá,"):
            _poner(par, f"Bogotá, {fecha_larga(p['fecha'])}\t")
        elif t.startswith("CUENTA DE COBRO"):
            _poner(par, f"CUENTA DE COBRO N° {p['numero']:03d}.")
        elif "m/cte" in t:
            _poner(par, f"{en_letras(p['valor'])} m/cte. ({pesos(p['valor'])}).")
        elif t.startswith("Dicho servicio"):
            _poner(par, f"Dicho servicio fue efectuado en la ciudad de Bogotá, durante el mes de: {texto_periodo(p)}")
        elif t.startswith("Nota: se adjunta copia del RUT") and not c.get("adjuntar_rut"):
            siguiente = pars[i + 1] if i + 1 < len(pars) else None
            par._p.getparent().remove(par._p)
            if siguiente is not None and not siguiente.text.strip():
                siguiente._p.getparent().remove(siguiente._p)
    if firmar:
        pars = doc.paragraphs
        idx = next((i for i, x in enumerate(pars) if x.text.strip().startswith("Firma:")), None)
        if idx:
            hueco = pars[idx - 1] if not pars[idx - 1].text.strip() else pars[idx].insert_paragraph_before("")
            _firma(hueco, GBA_DIR / c["firma"], 4.5)
    nombre = f"CUENTA_DE_COBRO_{MESES[p['mes'] - 1].upper()}_ERICK.docx"
    ruta = destino / nombre
    doc.save(str(ruta))
    return ruta


# ════════════════════════════════════════════════════════════
#  Informe de gestión
# ════════════════════════════════════════════════════════════

SIN_ACTIVIDAD = "Durante el periodo reportado no se ejecutaron actividades asociadas a esta obligación."


def _actividad(cell, item: dict):
    """Celda «Actividad desarrollada»: título en negrita + párrafo, con el formato de la plantilla."""
    pars = cell.paragraphs
    titulo, cuerpo = (item.get("titulo") or "").strip(), (item.get("actividad") or "").strip()
    if not cuerpo:
        _celda(cell, SIN_ACTIVIDAD)
        for r in cell.paragraphs[0].runs:
            r.bold = False
        return
    if len(pars) == 1:                                 # la plantilla traía el texto de «sin actividad»
        nuevo = deepcopy(pars[0]._p)
        pars[0]._p.addnext(nuevo)
        pars = cell.paragraphs
    _poner(pars[0], titulo or cuerpo.split(".")[0])
    for r in pars[0].runs:
        r.bold = True
    _poner(pars[1], cuerpo)
    for r in pars[1].runs:
        r.bold = False
    for extra in pars[2:]:
        extra._p.getparent().remove(extra._p)


def generar_informe(p: dict, c: dict, obligaciones: list[dict], ss: dict, destino: Path,
                    firmar: bool = True) -> Path:
    """obligaciones: 10 dicts {titulo, actividad, producto, alertas}. ss: {planilla, fecha, arl, salud, pension}."""
    from docx import Document
    doc = Document(str(_plantilla("informe", c)))
    f_doc, desde, hasta = fecha_corta(p["fecha"]), fecha_corta(p["desde"]), fecha_corta(p["hasta"])

    # Encabezados: la casilla FECHA del documento (no la del formato, que es de 2021)
    for s in doc.sections:
        for t in s.header.tables:
            for fila in t.rows:
                cs = _celdas(fila)
                for a, b in zip(cs, cs[1:]):
                    if a.text.strip().upper() == "FECHA" and re.fullmatch(r"\d{2}/\d{2}/20(2[6-9]|[3-9]\d)",
                                                                           b.text.strip()):
                        _celda(b, f_doc)

    t0, t1, t2, t3 = doc.tables[:4]
    # Datos del contrato (por si cambian con el contrato nuevo)
    for fila in t0.rows:
        cs = _celdas(fila)
        etiqueta = cs[0].text.strip().lower()
        if etiqueta.startswith("contrato no"):
            _celda(cs[1], c["contrato"]["numero"])
        elif etiqueta.startswith("fecha de inicio"):
            _celda(cs[1], fecha_corta(_d(c["contrato"]["inicio"])))
            _celda(cs[3], fecha_corta(_d(c["contrato"]["fin"])))
    # Periodo
    cs = _celdas(t1.rows[0])
    _celda(cs[2], desde)
    _celda(cs[4], hasta)

    # Obligaciones
    celda = t2.rows[1].cells[0]
    tabla = celda.tables[0]
    for i, fila in enumerate(tabla.rows[1:11]):
        item = obligaciones[i] if i < len(obligaciones) else {}
        cs = _celdas(fila)
        _actividad(cs[2], item)
        _celda(cs[3], (item.get("producto") or "NA").strip() if item.get("actividad") else "NA")
        _celda(cs[4], (item.get("alertas") or "NA").strip())
    for par in celda.paragraphs:
        if par.text.strip().startswith("Fecha:"):
            _poner(par, f"Fecha: {f_doc}")
    if firmar:
        pars = celda.paragraphs
        idx = next((i for i, x in enumerate(pars) if x.text.strip().startswith("____")), None)
        if idx and not pars[idx - 1].text.strip():
            _firma(pars[idx - 1], GBA_DIR / c["firma"], 4.0)

    # Balance económico
    bal = t3.rows[1].cells[0].tables[0]
    cs = _celdas(bal.rows[1])
    _celda(cs[0], f" $     {miles(c['contrato']['valor_total'])}")
    _celda(cs[1], f"$ {miles(p['pagado'])}")
    _celda(cs[2], f"$ {miles(p['valor'])}")
    _celda(cs[3], "$ 0")
    _celda(cs[4], f"$ {miles(p['saldo'])}")

    # Seguridad social
    tss = t3.rows[2].cells[0].tables[0]
    fecha_pago = ss.get("fecha", "PENDIENTE").replace("-", "/")
    for fila in tss.rows[3:6]:
        cs = _celdas(fila)
        concepto = cs[0].text.strip().lower()
        clave = "arl" if concepto.startswith("arl") else "salud" if concepto.startswith("salud") else "pension"
        valor = ss.get(clave)
        _celda(cs[1], str(ss.get("planilla", "PENDIENTE")))
        _celda(cs[2], f"${valor:,}" if valor else "PENDIENTE")
        _celda(cs[3], desde)
        _celda(cs[4], hasta)
        _celda(cs[5], "N/A" if clave == "arl" else fecha_pago)
    for fila in t3.rows:
        for cell in _celdas(fila):
            for par in cell.paragraphs:
                if par.text.strip().startswith("Lugar y Fecha"):
                    _poner(par, f"Lugar y Fecha: Bogotá, {f_doc}")

    nombre = f"{p['fecha'].strftime('%Y%m%d')}_V001_FTO_GBA_DS_Informe de Gestión de Actividades.docx"
    ruta = destino / nombre
    doc.save(str(ruta))
    return ruta


# ════════════════════════════════════════════════════════════
#  Redacción de las actividades (Claude) a partir de ACTIVIDADES/
# ════════════════════════════════════════════════════════════

def texto_informe_anterior(c: dict) -> str:
    """Las actividades del último informe, como ejemplo de estilo."""
    try:
        from docx import Document
        doc = Document(str(_plantilla("informe", c)))
        tabla = doc.tables[2].rows[1].cells[0].tables[0]
        filas = []
        for i, fila in enumerate(tabla.rows[1:11], 1):
            cs = _celdas(fila)
            filas.append(f"{i}. ACTIVIDAD: {cs[2].text.strip()} | PRODUCTO: {cs[3].text.strip()} | "
                         f"ALERTAS: {cs[4].text.strip()}")
        return "\n".join(filas)
    except Exception:
        return ""


async def redactar(p: dict, c: dict, notas: str) -> dict:
    """→ {"obligaciones": [10 × {titulo, actividad, producto, alertas}], "preguntas": [...]}"""
    from . import ai_service
    obligs = "\n".join(f"{i}. {o}" for i, o in enumerate(c["contrato"]["obligaciones"], 1))
    pedido = f"""Redacta el INFORME DE GESTIÓN de un contratista (Ingeniero de Datos Junior, proyecto de Gobierno de \
Datos de Visionamos, contratado por GBA) para el periodo {fecha_corta(p['desde'])} – {fecha_corta(p['hasta'])}.

OBLIGACIONES DEL CONTRATO:
{obligs}

INFORME ANTERIOR (imita el estilo: título corto + 1 párrafo en primera persona, formal y concreto):
{texto_informe_anterior(c)}

REGISTRO DE ACTIVIDADES DEL PERIODO (única fuente de verdad):
{notas}

Reglas estrictas:
- Usa SOLO lo que está en el registro. NO inventes actividades, cifras, bases ni reuniones.
- Si una obligación no tiene evidencia, deja "actividad" vacía (se escribirá «no se ejecutaron actividades»).
- "producto": entregable concreto (ej. «Documentos de caracterización adjuntados en el drive compartido de \
caracterizaciones.»). "alertas": bloqueos o inconvenientes reales del periodo, o "NA".
- No incluyas direcciones IP, contraseñas ni datos sensibles.
- Si algo importante es ambiguo (ej. si hubo perfilamiento de datos), agrégalo a "preguntas" (máx. 3).
Responde SOLO JSON: {{"obligaciones":[{{"titulo":"","actividad":"","producto":"","alertas":"NA"}} ×10],"preguntas":[]}}"""
    resp = await ai_service._claude_llamar(max_tokens=3500, timeout=90,
                                          messages=[{"role": "user", "content": pedido}])
    texto = "".join(b.text for b in resp.content if b.type == "text")
    m = re.search(r"\{.*\}", texto, re.S)
    datos = json.loads(m.group(0)) if m else {"obligaciones": [], "preguntas": ["No pude redactar el informe."]}
    datos["obligaciones"] = (datos.get("obligaciones") or [])[:10] + [{}] * (10 - len(datos.get("obligaciones") or []))
    return datos


# ════════════════════════════════════════════════════════════
#  Proceso completo
# ════════════════════════════════════════════════════════════

def _notify_fn():
    from .scheduler import notify_dict
    return notify_dict


async def generar(anio: int, mes: int, obligaciones: list[dict] | None = None, forzar: bool = False) -> dict:
    """Genera ambos documentos del mes. Devuelve {ok, texto, archivos, preguntas}."""
    from . import actividades_gba
    c = config()
    p = periodo(anio, mes, c)
    if not p:
        return {"ok": False, "texto": f"El contrato no tiene días en {MESES[mes - 1]} de {anio}, señor."}
    errores = validar(p, c)
    if errores and not forzar:
        return {"ok": False, "texto": "No generé la cuenta de cobro; revisé y hay algo raro:\n• " + "\n• ".join(errores)}

    destino = carpeta_mes(p)
    destino.mkdir(parents=True, exist_ok=True)

    ruta_pl, ss = buscar_planilla(p)
    esperado = aportes_esperados(c["contrato"]["valor_mensual"])
    avisos = []
    if not ss:
        avisos.append("Aún no encuentro la planilla de seguridad social pagada en la carpeta del mes: dejé "
                      "«PENDIENTE» en esa tabla. Guárdela ahí y dígame «actualiza el informe».")
        ss = {}
    elif ss.get("periodo") and ss["periodo"] != f"{anio}-{mes:02d}":
        avisos.append(f"¡Cuidado! La planilla de la carpeta es del periodo {ss['periodo']}, no de "
                      f"{anio}-{mes:02d}. Revise que guardó la correcta.")
    if ss and p["completo"] and (ss["pension"], ss["salud"]) != (esperado["pension"], esperado["salud"]):
        avisos.append(f"Ojo: la planilla dice pensión {pesos(ss['pension'])} y salud {pesos(ss['salud'])}; "
                      f"esperaba {pesos(esperado['pension'])} y {pesos(esperado['salud'])}.")

    preguntas = []
    if obligaciones is None:
        notas = actividades_gba.notas_periodo(p["desde"], p["hasta"])
        if not notas.strip():
            return {"ok": False, "texto": "No tengo actividades registradas para este periodo, señor. Cuénteme qué "
                                          "hizo (o anótelo en GBA/ACTIVIDADES) y lo genero."}
        red = await redactar(p, c, notas)
        obligaciones, preguntas = red["obligaciones"], red.get("preguntas") or []
        pdb.guardar_ajuste(f"gba_borrador:{anio}-{mes:02d}", obligaciones)

    # El borrador queda junto a los documentos: «actualiza el informe» lo reutiliza (p. ej. al llegar la planilla)
    (destino / "borrador_informe.json").write_text(json.dumps(obligaciones, ensure_ascii=False, indent=2),
                                                    encoding="utf-8")
    cuenta = generar_cuenta(p, c, destino)
    informe = generar_informe(p, c, obligaciones, ss, destino)
    pdfs = [x for x in (a_pdf(cuenta), a_pdf(informe)) if x]

    # Registro de la cuenta (consecutivo y balance de los próximos meses)
    c["cuentas"] = [x for x in c["cuentas"] if x["desde"] != p["desde"].isoformat()] + [{
        "numero": p["numero"], "desde": p["desde"].isoformat(), "hasta": p["hasta"].isoformat(),
        "valor": p["valor"], "fecha": p["fecha"].isoformat()}]
    guardar_config(c)
    pdb.guardar_ajuste("gba_drive_pendiente", {"mes": f"{anio}-{mes:02d}", "carpeta": str(destino)})

    texto = (f"📄 Cuenta de cobro N° {p['numero']:03d} e informe de gestión de {texto_periodo(p)} listos.\n"
             f"• Periodo: {fecha_corta(p['desde'])} – {fecha_corta(p['hasta'])} ({p['dias']} días)\n"
             f"• Valor: {pesos(p['valor'])}  ·  Pagado: {pesos(p['pagado'])}  ·  Saldo: {pesos(p['saldo'])}\n"
             f"• Carpeta: CuentasDeCobro\\{destino.name}")
    if not pdfs:
        texto += "\n• No pude convertir a PDF (falta Word o LibreOffice): ábralos y guárdelos como PDF."
    if avisos:
        texto += "\n\n⚠️ " + "\n⚠️ ".join(avisos)
    if preguntas:
        texto += "\n\n❓ Antes de enviarlos, confírmeme:\n• " + "\n• ".join(preguntas)
    texto += "\n\nRevíselos y súbalos al Drive. Le recordaré hasta que me diga «ya subí la cuenta de cobro»."
    return {"ok": True, "texto": texto, "archivos": [str(x) for x in (cuenta, informe, *pdfs)],
            "preguntas": preguntas}


def borrador_guardado(anio: int, mes: int) -> list[dict] | None:
    b = pdb.ajuste(f"gba_borrador:{anio}-{mes:02d}")
    if b:
        return b
    p = periodo(anio, mes)
    ruta = carpeta_mes(p) / "borrador_informe.json" if p else None
    return json.loads(ruta.read_text(encoding="utf-8")) if ruta and ruta.exists() else None


async def generar_y_enviar(anio: int, mes: int):
    from . import telegram_bot
    r = await generar(anio, mes)
    await _notify_fn()({"tipo": "notificacion", "mensaje": r["texto"]})
    for a in r.get("archivos", []):
        if a.endswith(".pdf") or not any(x.endswith(".pdf") for x in r["archivos"]):
            await telegram_bot.send_document_to_owner(a, Path(a).name)
    return r


# ════════════════════════════════════════════════════════════
#  Tareas programadas
# ════════════════════════════════════════════════════════════

def _hoy() -> date:
    return pdb.hoy()


def _mes_a_cobrar(d: date) -> tuple[int, int]:
    return d.year, d.month


async def preguntar_novedades():
    """Día 24, 10:00."""
    d = _hoy()
    if not periodo(*_mes_a_cobrar(d)):
        return
    pdb.guardar_ajuste("gba_novedad", {"mes": f"{d.year}-{d.month:02d}", "estado": "preguntado"})
    await _notify_fn()({"tipo": "notificacion", "mensaje":
        "🧾 Señor, mañana preparo la cuenta de cobro y el informe de gestión de "
        f"{MESES[d.month - 1]}. ¿Hay alguna novedad? (días extra, ajuste del contrato, prórroga, suspensión…)",
        "botones": [[{"texto": "✅ Sin novedad", "data": "chat:sin novedad en la cuenta de cobro"},
                     {"texto": "✏️ Hay novedad", "data": "chat:hay novedad en la cuenta de cobro"}]]})


async def tarea_diaria(solo_pendientes: bool = False):
    """08:10 todos los días: desde el 25 genera la del mes (si el PC estuvo apagado, se pone al día);
    si el contrato termina hoy, genera la última; recuerda el Drive.
    solo_pendientes=True (al encender el PC): solo genera lo atrasado, sin recordatorios."""
    d = _hoy()
    c = config()
    fin = _d(c["contrato"]["fin"])
    nov = pdb.ajuste("gba_novedad") or {}
    clave = f"{d.year}-{d.month:02d}"
    ya = any(x["desde"][:7] == clave for x in c["cuentas"])
    toca = d.day >= 25 or (fin.year, fin.month) == (d.year, d.month) and d >= fin
    if not ya and toca and periodo(d.year, d.month, c):
        if nov.get("mes") == clave and nov.get("estado") == "hay_novedad":
            await _notify_fn()({"tipo": "notificacion", "mensaje":
                "🧾 Tengo pendiente la cuenta de cobro: me dijo que había una novedad. Cuéntemela y la genero "
                "(por ejemplo «novedad: 2 días extra» o «la prórroga va hasta el 31 de enero»)."})
        else:
            await generar_y_enviar(d.year, d.month)
    elif solo_pendientes:
        return
    elif d == fin - timedelta(days=1):
        await _notify_fn()({"tipo": "notificacion", "mensaje":
            f"🧾 Recuerde: mañana {fecha_larga(fin)} termina su contrato con GBA. Mañana le genero la última "
            "cuenta de cobro (prorrateada). Si le llegó el contrato nuevo, envíemelo antes."})
    pend = pdb.ajuste("gba_drive_pendiente")
    if pend and d.day != 25 and not solo_pendientes:
        await _notify_fn()({"tipo": "notificacion", "mensaje":
            f"☁️ Recordatorio: suba al Drive la cuenta de cobro y el informe de {pend['mes']}. "
            "Cuando lo haga, dígame «ya subí la cuenta de cobro»."})


def init():
    config()
