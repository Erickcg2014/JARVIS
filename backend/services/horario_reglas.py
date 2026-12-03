"""
backend/services/horario_reglas.py — Reglas que el horario nunca rompe

1. NUNCA dos bloques al mismo tiempo. Si se cruzan, se queda el de más prioridad y el otro se corre a un
   hueco libre DENTRO de su ventana; si no hay hueco, ese día no va (incumplido o, si lo canceló un evento,
   justificado). Nada se encima ni se amontona.
2. Cada actividad tiene ventanas (planificador.ventanas_para). Pasado su plazo no se posterga: queda incumplida.
   El domingo es descanso total: nada de estudio ni ejercicio.
3. Desde las 7:30 p. m. es descanso: ninguna actividad con ventana pasa de esa hora.
4. Un evento («tengo un evento de 5 a 7») es fijo: cancela lo que había en ese rato (o lo corre si cabe en su
   ventana) y nada se programa encima. Dos eventos no se cruzan.

Prioridad cuando dos cosas compiten por el mismo rato:
  en curso > fijos (anclas, reuniones, eventos, lo que el señor puso a mano) > rutina y comidas > trabajo >
  entre semana: estudio > ejercicio > hogar · fin de semana: hogar > estudio > ejercicio > espacios libres.
"""
import asyncio
from datetime import date, timedelta

from . import planificador as pl
from . import productividad_db as pdb

ACTIVOS = ("pendiente", "reprogramado", "pospuesto", "iniciado")
SISTEMA = {"despertar", "revision", "verificacion", "plan_semanal", "cama"}   # avisos, no ocupan tiempo
TIPOS_FIJOS = {"ancla", "reunion", "evento"}
# Actividades con ventana estricta: fuera de ella no pueden quedar
ESTRICTAS = {"gimnasio", "datacamp", "ingles", "versatil", "cicla_trote", "aseo_general", "almuerzo"}
HOGAR = {"aseo_general", "aseo_sencillo", "almuerzo", "loza", "aseo"}
ESTUDIO = {"datacamp", "ingles", "versatil"}
EJERCICIO = {"gimnasio", "cicla_trote", "trote"}
DURACION_MIN_TRABAJO = 20
PASO = 5


def _m(h: str) -> int:
    return pl._m(h)


def _h(t: int) -> str:
    return pl._hhmm(t)


def es_fijo(b: dict) -> bool:
    return b.get("tipo") in TIPOS_FIJOS


def prioridad(b: dict, fecha: date) -> int:
    clave, tipo = b.get("clave") or "", b.get("tipo") or ""
    if b.get("estado") == "iniciado":
        return 100
    if es_fijo(b):
        return 90
    if b.get("origen") == "extra" and b.get("fijo") and tipo not in ("hueco",) and clave not in ESTRICTAS:
        return 85                                     # lo que el señor puso a mano
    if tipo in ("rutina", "comida") and clave != "loza":
        return 80
    if clave == "trabajo" or tipo == "trabajo":
        return 70
    if tipo == "hueco":
        return 0
    grupos = (HOGAR, ESTUDIO, EJERCICIO) if pl._es_finde(pl.tipo_dia(fecha)) else (ESTUDIO, EJERCICIO, HOGAR)
    for i, g in enumerate(grupos):
        if clave in g:
            return 60 - 10 * i
    return 20


FRANJAS = ("trabajo", "cierre_estudio")     # Fase ESTUDIO: terminan a su hora aunque empiecen tarde


def intervalo(b: dict) -> tuple[int, int]:
    ini = _m(b.get("inicio_real") or b["hora"]) if b.get("estado") == "iniciado" else _m(b["hora"])
    if b.get("clave") in FRANJAS:
        fin = _m(b["hora"]) + int(b.get("duracion") or 0)
        return min(ini, fin), fin
    return ini, ini + int(b.get("duracion") or 0)


def activos(fecha: date) -> list[dict]:
    """Lo que ocupa tiempo ese día (sin avisos de sistema ni la lista de familia)."""
    return [dict(f) for f in pdb.filas(
        "SELECT * FROM bloques_dia WHERE fecha = ? AND estado IN ('pendiente', 'reprogramado', 'pospuesto', "
        "'iniciado') AND tipo <> 'lista' AND COALESCE(duracion, 0) > 0 ORDER BY hora, id", (fecha.isoformat(),))
        if f["clave"] not in SISTEMA]


def ventanas(b: dict, fecha: date) -> list[list[str]] | None:
    """None = sin restricción de ventana (fijos y lo que el señor puso a mano)."""
    clave = b.get("clave") or ""
    if es_fijo(b) or clave in SISTEMA or b.get("fijo"):
        return None                                   # fijo = lo puso el señor a mano: se respeta
    if (b.get("tipo") in ("rutina", "comida", "trabajo") and clave != "loza") or clave == "trabajo":
        return None                                   # rutina, comidas y trabajo: sin ventana de actividad
    return pl.ventanas_para(clave, fecha)


def _ahora_min(fecha: date) -> int:
    hoy = pdb.hoy()
    if fecha < hoy:
        return 24 * 60
    if fecha > hoy:
        return 0
    a = pdb.ahora()
    return a.hour * 60 + a.minute


def hueco(b: dict, fecha: date, desde: int, duracion: int | None = None) -> int | None:
    """Primer inicio libre (de 5 en 5) desde `desde`, dentro de las ventanas de `b`, sin cruzarse con nada."""
    dur = int(duracion or b.get("duracion") or 30)
    v = ventanas(b, fecha)
    if v is None:
        v = [["00:00", pl.DESCANSO]] if _m(b.get("hora") or "00:00") < _m(pl.DESCANSO) else [["00:00", "23:59"]]
    ocupado = [intervalo(x) for x in activos(fecha) if x["id"] != b.get("id") and x.get("tipo") != "hueco"]
    desde = max(desde, _ahora_min(fecha))
    for a, z in v:
        t = max(_m(a), desde)
        t += (PASO - t % PASO) % PASO
        while t + dur <= _m(z):
            choque = next((f for i, f in ocupado if i < t + dur and t < f), None)
            if choque is None:
                return t
            t = choque + (PASO - choque % PASO) % PASO
    return None


# ── Cambios (cada uno anota qué sincronizar con Google Calendar) ─────────

class Cambios:
    def __init__(self):
        self.ids: list[int] = []
        self.borrar: list[str] = []
        self.textos: list[str] = []

    def sync(self):
        ids = [i for i in dict.fromkeys(self.ids) if pl._toca_calendario(i)]
        if ids or self.borrar:
            try:
                asyncio.get_running_loop().create_task(pl.sincronizar_eventos(ids, self.borrar))
            except RuntimeError:
                pass


def cancelar(b: dict, motivo: str, justificado: bool, c: Cambios):
    """Ese día no va. Se borra del calendario para que no quede «fantasma»."""
    pdb.ejecutar("UPDATE bloques_dia SET estado = 'omitido', motivo = ?, evento_id = NULL WHERE id = ?",
                 (("justificado: " if justificado else "incumplido: ") + motivo, b["id"]))
    if b.get("evento_id"):
        c.borrar.append(b["evento_id"])
    if b.get("tipo") == "hueco":
        pdb.ejecutar("DELETE FROM bloques_dia WHERE id = ?", (b["id"],))
        return
    dia = "hoy" if b.get("fecha") in (None, pdb.hoy().isoformat()) else \
        ("mañana" if b["fecha"] == (pdb.hoy() + timedelta(days=1)).isoformat() else
         "el " + ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"][
             date.fromisoformat(b["fecha"]).weekday()])
    c.textos.append(f"✖️ {b.get('emoji') or ''} {b['titulo']}: {dia} ya no va ({motivo}).".replace("  ", " "))


def limpiar_huecos(fecha: date, a: int, z: int, c: Cambios, excluir: int | None = None):
    """Los «espacios libres» ceden su lugar: si algo se pone ahí, el espacio desaparece."""
    for x in activos(fecha):
        if x.get("tipo") == "hueco" and x["id"] != excluir:
            i, f = intervalo(x)
            if i < z and a < f:
                cancelar(x, "ocupado", True, c)


def mover_a(b: dict, t: int, c: Cambios):
    ahora = _ahora_min(date.fromisoformat(b["fecha"]))
    limpiar_huecos(date.fromisoformat(b["fecha"]), t, t + int(b["duracion"]), c, b["id"])
    pdb.ejecutar("UPDATE bloques_dia SET hora = ?, avisos = 0, preaviso = ?, estado = CASE WHEN estado = 'iniciado' "
                 "THEN estado ELSE 'reprogramado' END WHERE id = ?", (_h(t), 1 if t - ahora < 6 else 0, b["id"]))
    c.ids.append(b["id"])
    if _h(t) != b["hora"]:
        c.textos.append(f"🔄 {b.get('emoji') or ''} {b['titulo']} → {pl.h12(_h(t))}".replace("  ", " "))


def colocar(b: dict, fecha: date, desde: int, motivo: str, c: Cambios, justificado: bool = False) -> bool:
    """Corre `b` al primer hueco libre de su ventana desde `desde`. Si no hay, ese día no va."""
    t = hueco(b, fecha, desde)
    if t is not None:
        mover_a(b, t, c)
        return True
    cancelar(b, motivo or "no hubo espacio en su horario", justificado, c)
    return False


def _recortar_trabajo(b: dict, a: int, z: int, c: Cambios):
    """El trabajo no se corre: se recorta (o se parte en dos) alrededor de lo que se le cruzó."""
    ini, fin = intervalo(b)
    antes, despues = max(0, a - ini), max(0, fin - z)
    if antes < DURACION_MIN_TRABAJO and despues < DURACION_MIN_TRABAJO:
        pdb.ejecutar("UPDATE bloques_dia SET estado = 'reemplazado', motivo = 'cruzado', evento_id = NULL WHERE id = ?",
                     (b["id"],))
        if b.get("evento_id"):
            c.borrar.append(b["evento_id"])
        return
    if antes >= DURACION_MIN_TRABAJO:
        pdb.ejecutar("UPDATE bloques_dia SET duracion = ? WHERE id = ?", (antes, b["id"]))
        c.ids.append(b["id"])
        if despues >= DURACION_MIN_TRABAJO:                 # la parte de después queda como otro bloque
            nid = pdb.ejecutar(
                "INSERT INTO bloques_dia (bloque_id, fecha, titulo, objetivo_id, hora, hora_plan, duracion, modo, "
                "clave, tipo, emoji, color, minima, origen, verificado, verificar, fijo) "
                "VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?,?,?, '', NULL, 0)",
                (b["fecha"], b["titulo"], b.get("objetivo_id"), _h(z), _h(z), despues, b.get("modo"), b.get("clave"),
                 b.get("tipo"), b.get("emoji"), b.get("color"), b.get("minima") or "", b.get("origen") or "plan"))
            c.ids.append(nid)
    else:
        pdb.ejecutar("UPDATE bloques_dia SET hora = ?, duracion = ? WHERE id = ?", (_h(z), despues, b["id"]))
        c.ids.append(b["id"])


def despejar(fecha: date, a: int, z: int, nuevo_id: int, motivo: str, cancelar_fijos: bool,
             c: Cambios) -> list[dict]:
    """Saca todo lo que se cruza con [a, z) para dejar el espacio a `nuevo_id`. Devuelve los fijos que no se
    pudieron quitar (solo si cancelar_fijos=False)."""
    quedan = []
    for b in activos(fecha):
        if b["id"] == nuevo_id or b["estado"] == "iniciado":
            continue
        i, f = intervalo(b)
        if not (i < z and a < f):
            continue
        if b.get("tipo") == "hueco":
            cancelar(b, motivo, True, c)
        elif b.get("clave") == "trabajo" or b.get("tipo") == "trabajo":
            _recortar_trabajo(b, a, z, c)
        elif es_fijo(b) or prioridad(b, fecha) >= 80:
            if cancelar_fijos:
                cancelar(b, motivo, True, c)
            else:
                quedan.append(b)
        else:
            colocar(b, fecha, _ahora_min(fecha), motivo, c, justificado=cancelar_fijos)
    return quedan


def choque_fijo(fecha: date, a: int, z: int, excluir: int | None = None) -> dict | None:
    """¿Hay algo que no se mueve (ancla, reunión, evento, comida, algo en curso) en ese rato?"""
    for b in activos(fecha):
        if b["id"] == excluir or b.get("tipo") == "hueco":
            continue
        i, f = intervalo(b)
        if i < z and a < f and (prioridad(b, fecha) >= 80):
            return b
    return None


def primer_libre(fecha: date, duracion: int, desde: int = 0) -> int | None:
    falso = {"id": -1, "clave": "extra", "tipo": "extra", "fijo": 1, "duracion": duracion, "hora": "08:00"}
    return hueco(falso, fecha, desde)


def insertar_evento(fecha: date, a: int, z: int, titulo: str) -> dict:
    """«Tengo un evento de 5 a 7»: queda fijo; lo que estaba en ese rato se corre dentro de su ventana o se
    cancela (justificado). Dos eventos no se cruzan."""
    for b in activos(fecha):
        i, f = intervalo(b)
        if b.get("tipo") == "evento" and i < z and a < f:
            return {"id": None, "texto": f"⚠️ Ese rato ya tiene «{b['titulo']}» ({pl.h12(b['hora'])}–{pl.h12(_h(f))}). "
                                         "Dos eventos no pueden ir al mismo tiempo: ¿cuál dejo?"}
    nid = pdb.ejecutar(
        "INSERT INTO bloques_dia (bloque_id, fecha, titulo, hora, hora_plan, duracion, clave, tipo, emoji, color, "
        "origen, verificado, fijo, estado) VALUES (NULL,?,?,?,?,?, 'evento', 'evento', '📅', 'familia', 'extra', '', 1, "
        "'pendiente')", (fecha.isoformat(), titulo[:80], _h(a), _h(a), z - a))
    c = Cambios()
    c.ids.append(nid)
    despejar(fecha, a, z, nid, f"cancelado por «{titulo[:40]}»", True, c)
    ordenar_dia(fecha, c)
    c.sync()
    texto = f"📅 Listo: {titulo} el {pl.fecha_txt(fecha)}, de {pl.h12(_h(a))} a {pl.h12(_h(z))}"
    if c.textos:
        texto += "\n" + "\n".join(dict.fromkeys(c.textos))
    return {"id": nid, "texto": texto}


def resto_descanso(fecha: date, desde: int) -> list[str]:
    """«El resto del día es descanso»: se quita lo que queda desde `desde` (menos lo fijo y los avisos)."""
    c = Cambios()
    for b in activos(fecha):
        i, _ = intervalo(b)
        if i >= desde and b["estado"] != "iniciado" and not es_fijo(b) and prioridad(b, fecha) < 80:
            cancelar(b, "el resto del día es descanso", True, c)
    c.sync()
    return list(dict.fromkeys(c.textos))


# ── Revisión de seguridad (la llama el horario cada minuto y cada cambio) ─────

def ordenar_dia(fecha: date | None = None, c: Cambios | None = None) -> list[str]:
    """Deja el día sin bloques cruzados y cada actividad dentro de su ventana. Idempotente: si todo está bien,
    no toca nada. Devuelve qué cambió."""
    fecha = fecha or pdb.hoy()
    propio = c is None
    c = c or Cambios()
    ahora = _ahora_min(fecha)

    # 1) Plazo vencido o día que no corresponde → incumplido / justificado
    for b in activos(fecha):
        clave = b.get("clave") or ""
        if clave not in ESTRICTAS or b["estado"] == "iniciado" or b.get("fijo"):
            continue
        v = pl.ventanas_para(clave, fecha)
        if not v:
            motivo = ("ya cumplió la meta de la semana" if clave == "gimnasio"
                      and pl.gimnasio_en_semana(fecha) >= pl.META_GIMNASIO else "ese día no corresponde")
            cancelar(b, motivo, True, c)
            continue
        if ahora >= max(_m(z) for _, z in v):
            cancelar(b, "pasó su horario", False, c)
            continue
        i, f = intervalo(b)
        dentro = any(_m(x) <= i and f <= _m(z) for x, z in v)
        if not dentro and f > ahora:                       # quedó fuera de su ventana: a su ventana o no va
            colocar(b, fecha, ahora, "no hubo espacio en su horario", c)

    # 2) Cruces: se queda el de más prioridad
    ignorar: set = set()
    for _ in range(80):
        futuros = [b for b in activos(fecha) if intervalo(b)[1] > ahora]
        par = None
        for x in range(len(futuros)):
            for y in range(x + 1, len(futuros)):
                (i1, f1), (i2, f2) = intervalo(futuros[x]), intervalo(futuros[y])
                if i1 < f2 and i2 < f1 and (futuros[x]["id"], futuros[y]["id"]) not in ignorar:
                    par = (futuros[x], futuros[y])
                    break
            if par:
                break
        if not par:
            break
        p0, p1 = prioridad(par[0], fecha), prioridad(par[1], fecha)
        gana, pierde = (par[0], par[1]) if (p0, -par[0]["id"]) >= (p1, -par[1]["id"]) else (par[1], par[0])
        gi, gf = intervalo(gana)
        # Algo que arrancó tarde (o que Jarvis bloqueó solo) no se come lo fijo que sigue: se acorta hasta ahí
        tarde, fijo_ = (par[0], par[1]) if par[0]["estado"] == "iniciado" else (par[1], par[0])
        if tarde["estado"] == "iniciado" and fijo_["estado"] != "iniciado" and prioridad(fijo_, fecha) >= 70 \
                and intervalo(tarde)[0] < intervalo(fijo_)[0] and tarde.get("clave") not in FRANJAS:
            nueva = intervalo(fijo_)[0] - intervalo(tarde)[0]
            if nueva >= 5:
                pdb.ejecutar("UPDATE bloques_dia SET duracion = ? WHERE id = ?", (nueva, tarde["id"]))
                c.ids.append(tarde["id"])
                continue
        if pierde["estado"] == "iniciado" or prioridad(pierde, fecha) >= 80:
            if gana.get("tipo") == "evento" and pierde["estado"] != "iniciado":
                cancelar(pierde, f"cancelado por «{gana['titulo'][:40]}»", True, c)
            else:                                           # dos cosas que no se mueven: se avisa, no se tocan
                ignorar.add((par[0]["id"], par[1]["id"]))
                print(f"⚠️ Horario: «{par[0]['titulo']}» y «{par[1]['titulo']}» se cruzan y ninguno se puede mover")
            continue
        if pierde.get("tipo") == "hueco":
            cancelar(pierde, f"se cruzó con {gana['titulo']}", True, c)
        elif pierde.get("clave") == "trabajo" or pierde.get("tipo") == "trabajo":
            _recortar_trabajo(pierde, gi, gf, c)
        else:
            colocar(pierde, fecha, ahora, f"se cruzó con {gana['titulo']}", c, justificado=es_fijo(gana))

    if propio:
        c.sync()
        for t in c.textos:
            print(f"🗓️ Orden del horario: {t}")
    return list(dict.fromkeys(c.textos))
