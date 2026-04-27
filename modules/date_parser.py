"""
date_parser.py — Convierte lenguaje natural en español a objetos datetime.

Ejemplos:
    "hoy"              → date de hoy
    "mañana"           → date de mañana
    "25 de mayo"       → date(2026, 5, 25)
    "tres de la tarde" → time(15, 0)
    "diez y media"     → time(10, 30)
    "a las 9"          → time(9, 0)
"""

import re
from datetime import date, time, timedelta


#  Tablas de conversión

MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4,
    "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}

NUMEROS = {
    "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4,
    "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9,
    "diez": 10, "once": 11, "doce": 12, "trece": 13,
    "catorce": 14, "quince": 15, "dieciséis": 16, "dieciseis": 16,
    "diecisiete": 17, "dieciocho": 18, "diecinueve": 19,
    "veinte": 20, "veintiuno": 21, "veintidós": 22, "veintidos": 22,
    "veintitrés": 23, "veintitres": 23, "veinticuatro": 24,
    "veinticinco": 25, "veintiséis": 26, "veintiseis": 26,
    "veintisiete": 27, "veintiocho": 28, "veintinueve": 29,
    "treinta": 30, "treinta y uno": 31,
}

MINUTOS_TEXTO = {
    "en punto": 0, "y cuarto": 15, "y media": 30, "menos cuarto": -15,
    "y quince": 15, "y treinta": 30, "y cuarenta y cinco": 45,
}


#  Parser de fecha

def parse_fecha(texto: str) -> date | None:
    """
    Convierte texto en español a un objeto date.
    Retorna None si no puede parsear.
    Año por defecto: 2026.
    """
    t = texto.lower().strip()

    if "hoy" in t:
        return date.today()

    if "mañana" in t or "manana" in t:
        return date.today() + timedelta(days=1)

    if "pasado mañana" in t or "pasado manana" in t:
        return date.today() + timedelta(days=2)

    for nombre_mes, num_mes in MESES.items():
        m = re.search(rf"(\d{{1,2}})\s+de\s+{nombre_mes}", t)
        if m:
            dia = int(m.group(1))
            return _fecha_valida(dia, num_mes)

        for nombre_num, num_dia in NUMEROS.items():
            if re.search(rf"{nombre_num}\s+de\s+{nombre_mes}", t):
                return _fecha_valida(num_dia, num_mes)

    return None


def _fecha_valida(dia: int, mes: int, anio: int = 2026) -> date | None:
    try:
        return date(anio, mes, dia)
    except ValueError:
        return None


def fecha_a_texto(d: date) -> str:
    """Convierte date a texto legible en español."""
    hoy = date.today()
    if d == hoy:
        return "hoy"
    if d == hoy + timedelta(days=1):
        return "mañana"
    meses_es = [
        "", "enero", "febrero", "marzo", "abril", "mayo", "junio",
        "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
    ]
    return f"{d.day} de {meses_es[d.month]} de {d.year}"


#  Parser de hora

def parse_hora(texto: str) -> time | None:
    """
    Convierte texto en español a un objeto time.
    Retorna None si no puede parsear.
    """
    t = texto.lower().strip()

    # Formato digital: "15:30", "9:00"
    m = re.search(r"(\d{1,2}):(\d{2})", t)
    if m:
        h, mn = int(m.group(1)), int(m.group(2))
        return _hora_valida(h, mn)

    # Detecta am/pm
    es_pm = any(w in t for w in ["tarde", "noche", "pm"])
    es_am = any(w in t for w in ["mañana", "madrugada", "am"])

    # Extrae hora base (número)
    hora_base = _extraer_numero_hora(t)
    if hora_base is None:
        return None

    # Aplica am/pm
    if es_pm and hora_base < 12:
        hora_base += 12
    elif es_am and hora_base == 12:
        hora_base = 0

    # Extrae minutos del texto
    minutos = 0
    for frase, mins in MINUTOS_TEXTO.items():
        if frase in t:
            minutos = mins
            break

    hora_final = hora_base
    if minutos < 0:
        hora_final -= 1
        minutos = 60 + minutos

    return _hora_valida(hora_final, minutos)


def _extraer_numero_hora(texto: str) -> int | None:
    m = re.search(r"\b(\d{1,2})\b", texto)
    if m:
        n = int(m.group(1))
        if 0 <= n <= 23:
            return n

    for nombre, num in NUMEROS.items():
        if nombre in texto and num <= 23:
            return num

    return None


def _hora_valida(h: int, m: int) -> time | None:
    try:
        return time(h % 24, m % 60)
    except ValueError:
        return None


def hora_a_texto(t: time) -> str:
    """Convierte time a texto legible en español."""
    h = t.hour
    m = t.minute
    periodo = "AM" if h < 12 else "PM"
    h12 = h % 12 or 12
    if m == 0:
        return f"{h12}:00 {periodo}"
    return f"{h12}:{m:02d} {periodo}"