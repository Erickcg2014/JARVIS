"""
backend/services/finanzas_atajos.py — Consultas y registros de finanzas sin pasar por la IA

  «¿cuánto puedo gastar hoy?» · «¿cuánto tengo en nequi?» · «mis cuentas» · «¿cómo van mis tarjetas?»
  «¿qué se cobra esta semana?» · «últimos 5 gastos» · «¿cómo voy con el presupuesto?»
  «metas de ahorro» · «¿cuánto llevo en gustos este mes?» · «resumen financiero»
  «Almuerzo - 18.000 - gustos - nequi»  (formato exacto del bot → vista previa y confirmación)
  «deshaz el último gasto»

Las frases libres para registrar («gasté 25 mil en gasolina con la nu») las arma la IA con la
herramienta registrar_movimiento. Toda escritura pide «sí» antes (decisión D3).
"""
import re

from . import finanzas_service as fin
from . import pc_atajos
from .music_service import norm


def _ok(texto: str, accion=None) -> dict:
    return {"respuesta": texto, "accion": accion}


def _t(texto: str) -> str:
    t = norm(texto)
    t = re.sub(r"[¿?¡!.,;]+", " ", t)
    t = re.sub(r"^(?:oye |hey )?jarvis\s+", "", t)
    return re.sub(r"\s+", " ", t).strip()


async def pedir_confirmacion_registro(movimientos: list | None = None, texto: str | None = None) -> dict:
    """/interpretar → muestra cómo lo entendió → queda pendiente el «sí»."""
    try:
        r = await fin.interpretar(movimientos, texto)
    except fin.ErrorFinanzas as e:
        return _ok(f"💰 {e.texto}")
    vista = r["datos"].get("confirmacion") or r.get("texto", "")
    advert = {a for m in r["datos"].get("movimientos", []) for a in m.get("advertencias", [])}
    notas = []
    if "cuenta_por_defecto" in advert:
        notas.append("(sin cuenta: va a Bancolombia)")
    if "fecha_anterior_al_cuadre" in advert:
        notas.append("(fecha anterior al último cuadre: no mueve saldos)")
    if "avance" in advert:
        notas.append("(⚠️ es un avance de tarjeta)")

    async def guardar():
        try:
            s = await fin.registrar(movimientos, texto)
        except fin.ErrorFinanzas as e:
            return f"💰 ⚠️ {e.texto}"
        return f"💰 {s.get('texto', 'Registrado.')}"
    return pc_atajos._pedir_confirmacion(f"💰 {vista} {' '.join(notas)}".strip(), guardar)


async def pedir_confirmacion_deshacer() -> dict:
    ultimo = fin.pdb.ajuste("finanzas_ultimo_lote")
    if not ultimo:
        return _ok("No tengo registrado ningún movimiento hecho desde Jarvis para deshacer.")

    async def hacer():
        try:
            s = await fin.deshacer_ultimo()
        except fin.ErrorFinanzas as e:
            return f"💰 ⚠️ {e.texto}"
        return f"💰 {s.get('texto', 'Deshecho.')}"
    return pc_atajos._pedir_confirmacion(f"Voy a deshacer lo último registrado desde Jarvis: «{ultimo['texto'][:120]}».",
                                         hacer)


CUENTAS = r"(?P<c>bancolombia|bancol|nequi|neq|efectivo|efe|cash|ahorro nu|ahorros?|nu|tc nu|tarjeta nu|tc bancolombia|tc bco|tarjeta)"


async def manejar(texto: str, origen: str = "pc") -> dict | None:
    t = _t(texto)
    if not t:
        return None

    # Formato exacto del bot: «Almuerzo - 18.000 - gustos - nequi»
    if re.search(r"\s-\s.*\d", texto) and texto.count(" - ") >= 2 and len(texto) < 300:
        if not fin.configurado():
            return None
        return await pedir_confirmacion_registro(texto=texto.strip())

    if not fin.configurado():
        return None
    try:
        if re.search(r"cuanto puedo gastar|puedo gastar hoy|cuanto me queda (para )?(hoy|gastar)", t):
            d = (await fin.consultar("resumen", ligero=1))["datos"]
            return _ok(f"💰 Hoy puede gastar {fin.pesos(d.get('hoy_puedes_gastar'))}, señor "
                       f"({d.get('dias_restantes')} días para fin de mes). Disponible {fin.pesos(d.get('disponible'))}.")

        if re.search(r"(resumen|estado) (financiero|de (mis )?finanzas)|como (estan|van) mis finanzas", t):
            return _ok("💰 " + (await fin.consultar("resumen"))["texto"])

        m = re.search(rf"(?:saldo|cuanto (?:tengo|hay|queda)|cuanta plata (?:tengo|hay)) (?:en|de) (?:la |el |mi )?{CUENTAS}\b", t)
        if m:
            return _ok("💰 " + (await fin.consultar("cuentas", cuenta=m.group("c")))["texto"])

        if re.fullmatch(r"(?:mis |los )?(?:saldos|cuentas)(?: bancarias)?|como estan mis cuentas|saldo de (?:mis )?cuentas", t):
            return _ok("💰 " + (await fin.consultar("cuentas"))["texto"])

        if re.search(r"(?:como (?:van|estan)|estado de) (?:mis |las )?tarjetas|cuanto debo(?: en)?(?: la)? (?:tarjeta|nu|tc)", t):
            return _ok("💰 " + (await fin.consultar("tarjetas"))["texto"])

        if re.search(r"que se (?:cobra|me cobra)|(?:mis )?suscripciones|cobros (?:de|esta) (?:la )?semana", t):
            return _ok("💰 " + (await fin.consultar("suscripciones", dias=7))["texto"])

        m = re.search(r"(?:ultimos|ultimas)\s*(?P<n>\d+)?\s*(?:gastos|movimientos|registros|compras)", t)
        if m:
            return _ok("💰 " + (await fin.consultar("movimientos", limite=int(m.group("n") or 5)))["texto"])

        if re.search(r"como voy (?:con|en) (?:el )?presupuesto|analisis (?:del mes|financiero|de gastos)", t):
            return _ok("💰 " + (await fin.consultar("analisis"))["texto"])

        if re.search(r"metas (?:financieras|de ahorro)|como voy (?:con|en) (?:el )?ahorro|mis bolsillos", t):
            return _ok("💰 " + (await fin.consultar("metas"))["texto"])

        m = re.search(r"cuanto (?:llevo|he gastado|gaste|va) (?:en|de) (?P<cat>[a-z ]+?)(?: (?P<per>este mes|esta semana|hoy))?$", t)
        if m and m.group("cat").strip() not in ("total", "todo"):
            params = {"categoria": m.group("cat").strip()}
            if m.group("per") == "esta semana":
                params["desde"] = fin.pdb.hoy().fromordinal(fin.pdb.hoy().toordinal() - fin.pdb.hoy().weekday()).isoformat()
                params["hasta"] = fin.pdb.hoy().isoformat()
            elif m.group("per") == "hoy":
                params["desde"] = params["hasta"] = fin.pdb.hoy().isoformat()
            return _ok("💰 " + (await fin.consultar("movimientos", **params))["texto"])

        if re.fullmatch(r"(?:deshaz|deshacer|borra|elimina) (?:el |mi )?ultimo (?:gasto|registro|movimiento|ingreso)(?: de finanzas)?", t):
            return await pedir_confirmacion_deshacer()
    except fin.ErrorFinanzas as e:
        return _ok(f"💰 {e.texto}")
    return None