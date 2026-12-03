"""Fase ESTUDIO · Etapa 6: cierre semanal del viernes (2:00 p. m.) y fechas estimadas (ETA) por ruta.

· `resumen_semana()`: franjas de estudio planeadas y cumplidas, horas por ruta, capítulos terminados,
  recall, refuerzos y conceptos pendientes, avance y ETA de cada ruta, y alerta de Coursera (si el ritmo no
  alcanza antes de que venza).
· `estimados()`: ETA por ruta con el ritmo real (últimas 4 semanas, si ya hay al menos una semana de bitácora)
  o con el ritmo planeado (intensidad × reparto principal/secundaria/complemento).
· El bloque «Cierre semanal de estudio» usa la guía de microbloques (estudio_guia, protocolo «cierre»).
"""
from __future__ import annotations

import math
import re
from datetime import date, timedelta

from . import productividad_db as pdb
from . import estudio_service as es

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
HECHA = "(estado IN ('hecho', 'parcial') OR verificado IN ('si', 'parcial') OR estado = 'iniciado')"


def _fecha(d: date) -> str:
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"


def _lunes(d: date) -> date:
    return d - timedelta(days=d.weekday())


# ── Ritmos ────────────────────────────────────────────────

def ritmo_planeado() -> dict[int, float]:
    """Horas por semana que el plan le da a cada ruta."""
    from . import estudio_franjas as fr
    h = fr.meta_semanal() * fr.FRANJA_H
    out: dict[int, float] = {}
    p = fr._por_papel("principal")
    s = fr._por_papel("secundaria")
    c = fr._por_papel("complemento")
    if p:
        out[p["id"]] = h * fr.PARTE_PRINCIPAL
        if es._norm(p["nombre"]).startswith("datacamp"):     # + los bloques de DataCamp fuera de las franjas
            lunes = _lunes(pdb.hoy())
            extra = pdb.fila("SELECT COALESCE(SUM(duracion), 0) AS m FROM bloques_dia WHERE clave = 'datacamp' AND "
                             "fecha BETWEEN ? AND ? AND estado NOT IN ('omitido', 'reemplazado')",
                             (lunes.isoformat(), (lunes + timedelta(days=6)).isoformat()))["m"]
            out[p["id"]] += extra / 60
    resto = h * (1 - fr.PARTE_PRINCIPAL) if p else h
    if s and c and not fr._coursera_activo(s["id"]):
        out[s["id"]] = resto * 2 / 3
        out[c["id"]] = resto / 3
    elif s:
        out[s["id"]] = resto
        if c:
            out[c["id"]] = 0.0
    elif c:
        out[c["id"]] = resto
    return out


def horas_hechas_entre(ruta_id: int, desde: date, hasta: date) -> float:
    """Horas de temario avanzadas (capítulos terminados + sesiones) según la bitácora."""
    total = 0.0
    try:
        filas = pdb.filas("SELECT b.accion, e.horas, e.sesiones FROM estudio_bitacora b JOIN estudio_bloques e "
                          "ON e.id = b.bloque_id WHERE b.ruta_id = ? AND b.fecha BETWEEN ? AND ? AND "
                          "b.accion IN ('hecho', 'sesion')", (ruta_id, desde.isoformat(), hasta.isoformat()))
    except Exception:
        return 0.0
    for f in filas:
        total += float(f["horas"] or 0) / (max(1, int(f["sesiones"] or 1)) if f["accion"] == "sesion" else 1)
    return total


def ritmo_real(ruta_id: int) -> float | None:
    """Horas por semana de las últimas 4 semanas (None si aún no hay una semana de datos)."""
    try:
        primera = pdb.fila("SELECT MIN(fecha) AS f FROM estudio_bitacora WHERE ruta_id = ?", (ruta_id,))["f"]
    except Exception:
        return None
    if not primera:
        return None
    hoy = pdb.hoy()
    desde = max(date.fromisoformat(primera), hoy - timedelta(days=27))
    dias = (hoy - desde).days + 1
    if (hoy - date.fromisoformat(primera)).days < 7:
        return None
    return horas_hechas_entre(ruta_id, desde, hoy) / (dias / 7)


def _restante(ruta_id: int) -> float:
    filas = pdb.filas("SELECT horas, horas_hechas, estado FROM estudio_bloques WHERE ruta_id = ? AND estado IN "
                      "('pendiente', 'en_curso') AND estado_csv <> 'DUPLICADO' AND cubierto = 0", (ruta_id,))
    return sum(max(0.0, float(f["horas"] or 0) - float(f["horas_hechas"] or 0)) for f in filas)


def estimados() -> list[dict]:
    plan = ritmo_planeado()
    out = []
    for r in es.rutas():
        falta = _restante(r["id"])
        real = ritmo_real(r["id"])
        ritmo = real if real and real > 0.2 else plan.get(r["id"], 0.0)
        semanas = math.ceil(falta / ritmo) if ritmo > 0 and falta > 0 else (0 if falta <= 0 else None)
        eta = pdb.hoy() + timedelta(weeks=semanas) if semanas is not None else None
        out.append({"ruta_id": r["id"], "ruta": r["nombre"], "papel": r["papel"], "avance_pct": r["avance_pct"],
                    "horas_hechas": r["horas_hechas"], "horas_total": r["horas_total"], "horas_restantes": round(falta, 1),
                    "ritmo": round(ritmo, 1), "ritmo_tipo": "real" if real and real > 0.2 else "planeado",
                    "semanas": semanas, "eta": eta.isoformat() if eta else None})
    return out


def texto_estimados(ruta: str | None = None) -> str:
    lineas = []
    for e in estimados():
        if ruta and not es._norm(e["ruta"]).startswith(es._norm(ruta)[:5]):
            continue
        if e["semanas"] == 0:
            cuando = "¡ya terminó lo pendiente!"
        elif e["semanas"] is None:
            cuando = "en pausa (sin horas en el plan" + (" mientras Coursera está activo)" if e["papel"] ==
                                                         "complemento" else ")")
        else:
            cuando = f"≈ {e['semanas']} semanas → {_fecha(date.fromisoformat(e['eta']))}"
        lineas.append(f"📘 {e['ruta']}: {e['avance_pct']}% · faltan {e['horas_restantes']:g} h · ritmo "
                      f"{e['ritmo']:g} h/sem ({e['ritmo_tipo']}) · {cuando}")
    lineas += _alerta_coursera()
    return "\n".join(lineas) or "No encontré esa ruta de estudio."


def _alerta_coursera() -> list[str]:
    """Si hay una fuente de pago activa con fecha de vencimiento: ¿alcanza el ritmo?"""
    out = []
    for f in pdb.filas("SELECT ef.*, r.nombre FROM estudio_fuentes ef JOIN estudio_rutas r ON r.id = ef.ruta_id "
                       "WHERE ef.estado = 'activa' AND ef.requiere_pago = 1 AND ef.activa_hasta IS NOT NULL"):
        hasta = date.fromisoformat(f["activa_hasta"])
        dias = (hasta - pdb.hoy()).days
        falta = sum(max(0.0, float(b["horas"] or 0) - float(b["horas_hechas"] or 0)) for b in pdb.filas(
            "SELECT horas, horas_hechas FROM estudio_bloques WHERE ruta_id = ? AND fuente = ? AND estado IN "
            "('pendiente', 'en_curso')", (f["ruta_id"], f["fuente"])))
        if falta <= 0 or dias < 0:
            continue
        necesita = falta / max(1, dias / 7)
        plan = ritmo_planeado().get(f["ruta_id"], 0)
        estado = "✅ alcanza" if plan >= necesita else "⚠️ no alcanza: suba la intensidad o pase franjas de trabajo a estudio"
        out.append(f"💳 {f['fuente']} vence el {_fecha(hasta)} ({dias} días): faltan {falta:g} h → necesita "
                   f"{necesita:.1f} h/sem; su plan da {plan:.1f} h/sem. {estado}.")
    return out


# ── Resumen de la semana (cierre del viernes) ─────────────

def resumen_semana(d: date | None = None) -> str:
    d = d or pdb.hoy()
    lunes, domingo = _lunes(d), _lunes(d) + timedelta(days=6)
    rango = (lunes.isoformat(), min(d, domingo).isoformat())
    franjas = pdb.filas("SELECT * FROM bloques_dia WHERE clave = 'trabajo' AND franja_tipo = 'estudio' AND fecha "
                        "BETWEEN ? AND ? AND estado NOT IN ('omitido', 'reemplazado')", rango)
    hechas = [f for f in franjas if f["estado"] in ("hecho", "parcial", "iniciado") or
              f.get("verificado") in ("si", "parcial")]
    partes = [f"📝 Cierre semanal de estudio · semana del {lunes.day} de {MESES[lunes.month - 1]}",
              f"Franjas de estudio: {len(hechas)} de {len(franjas)} planeadas hasta hoy."]
    rutas = {r["id"]: r for r in es.rutas()}
    for rid, r in rutas.items():
        mins = sum(int(f["duracion"]) for f in hechas if f.get("ruta_id") == rid)
        caps = []
        try:
            caps = pdb.filas("SELECT texto FROM estudio_bitacora WHERE ruta_id = ? AND accion = 'hecho' AND fecha "
                             "BETWEEN ? AND ? ORDER BY id", (rid, *rango))
        except Exception:
            pass
        if not mins and not caps:
            continue
        partes.append(f"\n📘 {r['nombre']}: {mins // 60} h {mins % 60:02d} min en franjas · {len(caps)} capítulos "
                      f"terminados · {r['avance_pct']}% de la ruta")
        partes += [f"   ✅ {c['texto']}" for c in caps[:6]]
        if len(caps) > 6:
            partes.append(f"   … y {len(caps) - 6} más")
    try:
        rec = pdb.filas("SELECT estado FROM estudio_recall WHERE fecha BETWEEN ? AND ?", rango)
        if rec:
            hechos = sum(1 for x in rec if x["estado"] in ("hecho", "fallo"))
            partes.append(f"\n🧠 Recall: {hechos} de {len(rec)} mañanas.")
    except Exception:
        pass
    from .estudio_franjas import refuerzos_pendientes
    refs = refuerzos_pendientes()
    if refs:
        partes.append("📌 Por reforzar: " + " · ".join(r["tema"] for r in refs[:8]))
    try:
        from .estudio_avance import conceptos_pendientes
        cps = conceptos_pendientes()
        if cps:
            partes.append("❓ Conceptos por aclarar: " + " · ".join(c["concepto"] for c in cps[:8]))
    except Exception:
        pass
    partes += ["", "🗓️ Fechas estimadas:", texto_estimados()]
    partes.append("\nEn el cierre (1 h 30 min): conceptos → refuerzos → mapa de la semana → plan de la próxima "
                  "→ bitácora. Le guío paso a paso cuando lo arranque.")
    return "\n".join(partes)


async def enviar_cierre():
    """Viernes 2:00 p. m. (scheduler): el resumen, si hoy hay cierre en el horario."""
    hoy = pdb.hoy()
    if not pdb.fila("SELECT id FROM bloques_dia WHERE fecha = ? AND clave = 'cierre_estudio' AND estado NOT IN "
                    "('omitido', 'reemplazado')", (hoy.isoformat(),)):
        return
    from . import horario_service
    await horario_service._avisar(resumen_semana(hoy), [[{"texto": "▶️ Empiezo el cierre",
                                                          "data": _boton_cierre(hoy)}]], tipo="notificacion")


def _boton_cierre(hoy: date) -> str:
    b = pdb.fila("SELECT id FROM bloques_dia WHERE fecha = ? AND clave = 'cierre_estudio' ORDER BY id DESC LIMIT 1",
                 (hoy.isoformat(),))
    return f"blq:{b['id']}:empezar" if b else "noop"


# ── Frases ────────────────────────────────────────────────

def manejar(texto: str) -> str | None:
    t = re.sub(r"^(?:jarvis )+", "", es._norm(texto))
    m = re.fullmatch(r"(?:cuando|para cuando) (?:termino|acabo|termine|acabe|terminare|voy a terminar) (?:la ruta de |"
                     r"el |la |mi )?(.+?)", t)
    if m and not re.search(r"\b(?:estudio|todo|las rutas|rutas)\b", m.group(1)):
        r = es.ruta_por_nombre(m.group(1))
        if r:
            return texto_estimados(r["nombre"])
        return None
    if re.fullmatch(r"(?:fechas estimadas|estimados|eta|cuando termino (?:el estudio|todo|las rutas)|"
                    r"cuando acabo (?:el estudio|todo|las rutas)|a que ritmo voy(?: en el estudio)?)", t):
        return texto_estimados()
    if re.fullmatch(r"(?:resumen|cierre|balance) (?:de la semana de estudio|semanal de estudio|del estudio(?: de la "
                    r"semana)?|de estudio)|como me fue (?:en el estudio )?esta semana", t):
        return resumen_semana()
    return None
