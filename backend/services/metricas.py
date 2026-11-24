"""
backend/services/metricas.py — Medición de Jarvis (Fase 11)

Por cada mensaje del chat registra: ruta (atajo o IA), tiempo total, tiempo en Claude,
número de llamadas, herramientas usadas (y su tiempo), tokens, costo y errores.

Modo prueba: si la petición trae la cabecera  X-Jarvis-Prueba: 1  las acciones con
efectos (abrir música, bloquear, registrar avances, crear cosas…) se SIMULAN y la
conversación de prueba no se mezcla con la tuya.
"""
import contextvars
import json
import statistics
import time
from datetime import timedelta

from . import productividad_db as pdb

_actual: contextvars.ContextVar[dict | None] = contextvars.ContextVar("metricas_actual", default=None)
_prueba: contextvars.ContextVar[bool] = contextvars.ContextVar("modo_prueba", default=False)

PRECIO_IN, PRECIO_OUT = 0.10 / 1e6, 0.50 / 1e6     # Claude Haiku 5.5 (prompts < 100K)
PRECIO_FISH_PAGO = 15 / 1e6                         # Fish s2.1-pro por byte UTF-8 (el modelo -free cuesta 0)


def init():
    with pdb.db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS metricas (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            creado        TEXT NOT NULL,
            canal         TEXT,
            prueba        INTEGER DEFAULT 0,
            mensaje       TEXT,
            ruta          TEXT,              -- bienestar | lecturas | modos | musica | ia | error
            total_ms      INTEGER,
            ia_ms         INTEGER DEFAULT 0,
            llamadas_ia   INTEGER DEFAULT 0,
            herramientas  TEXT DEFAULT '[]',
            tools_ms      INTEGER DEFAULT 0,
            tokens_in     INTEGER DEFAULT 0,
            tokens_out    INTEGER DEFAULT 0,
            costo         REAL DEFAULT 0,
            error         TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_metricas_creado ON metricas(creado);

        -- Voz de Jarvis: una fila por frase pedida
        CREATE TABLE IF NOT EXISTS metricas_voz (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            creado   TEXT NOT NULL,
            origen   TEXT,                   -- cache | fish | fallo
            modelo   TEXT,
            bytes    INTEGER DEFAULT 0,      -- bytes UTF-8 del texto (así cobra Fish)
            ms       INTEGER DEFAULT 0,
            costo    REAL DEFAULT 0,         -- costo real (0 con el modelo gratuito)
            error    TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_metricas_voz_creado ON metricas_voz(creado);
        """)


# ── Modo prueba ─────────────────────────────────────────────

def es_prueba() -> bool:
    return _prueba.get()


def activar_prueba(valor: bool):
    return _prueba.set(valor)


# ── Seguimiento de una petición ─────────────────────────────

def iniciar(mensaje: str, canal: str) -> dict:
    m = {"t0": time.perf_counter(), "mensaje": mensaje, "canal": canal, "ruta": None, "ia_ms": 0.0,
         "llamadas_ia": 0, "herramientas": [], "tools_ms": 0.0, "tokens_in": 0, "tokens_out": 0, "error": ""}
    _actual.set(m)
    return m


def actual() -> dict | None:
    return _actual.get()


def marcar_ruta(ruta: str):
    m = _actual.get()
    if m is not None:
        m["ruta"] = ruta


def sumar_ia(segundos: float, tokens_in: int = 0, tokens_out: int = 0):
    m = _actual.get()
    if m is not None:
        m["ia_ms"] += segundos * 1000
        m["llamadas_ia"] += 1
        m["tokens_in"] += tokens_in
        m["tokens_out"] += tokens_out


def sumar_herramienta(nombre: str, segundos: float):
    m = _actual.get()
    if m is not None:
        m["herramientas"].append(nombre)
        m["tools_ms"] += segundos * 1000


def terminar(error: str = "") -> dict | None:
    m = _actual.get()
    if m is None:
        return None
    total = (time.perf_counter() - m["t0"]) * 1000
    costo = m["tokens_in"] * PRECIO_IN + m["tokens_out"] * PRECIO_OUT
    ruta = m["ruta"] or ("error" if error else "ia")
    try:
        pdb.ejecutar(
            "INSERT INTO metricas (creado, canal, prueba, mensaje, ruta, total_ms, ia_ms, llamadas_ia, herramientas, "
            "tools_ms, tokens_in, tokens_out, costo, error) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pdb.ahora().isoformat(timespec="seconds"), m["canal"], int(es_prueba()), m["mensaje"][:300], ruta,
             round(total), round(m["ia_ms"]), m["llamadas_ia"], json.dumps(m["herramientas"]), round(m["tools_ms"]),
             m["tokens_in"], m["tokens_out"], costo, error[:300]))
    except Exception as e:
        print(f"⚠️ No pude guardar la métrica: {e}")

    herr = f" · 🔧 {', '.join(m['herramientas'])}" if m["herramientas"] else ""
    ia = f" · IA {m['llamadas_ia']}× {m['ia_ms']:.0f} ms" if m["llamadas_ia"] else ""
    marca = "🐢" if total > 4000 else ("⏱️" if total > 1500 else "⚡")
    print(f"{marca} {total:.0f} ms · {ruta}{ia}{herr}" + (f" · ${costo:.5f}" if costo else "") +
          (" · 🧪 prueba" if es_prueba() else "") + (f" · ❌ {error[:80]}" if error else ""))
    _actual.set(None)
    return {"total_ms": round(total), "ruta": ruta, "ia_ms": round(m["ia_ms"]), "llamadas_ia": m["llamadas_ia"],
            "herramientas": m["herramientas"], "costo": costo}


# ── Voz (Fish Audio) ────────────────────────────────────────

def registrar_voz(origen: str, texto: str, modelo: str, ms: float = 0, error: str = ""):
    n = len(texto.encode("utf-8"))
    costo = 0.0 if origen != "fish" or modelo.endswith("-free") else n * PRECIO_FISH_PAGO
    try:
        pdb.ejecutar("INSERT INTO metricas_voz (creado, origen, modelo, bytes, ms, costo, error) VALUES (?,?,?,?,?,?,?)",
                     (pdb.ahora().isoformat(timespec="seconds"), origen, modelo, n if origen == "fish" else 0,
                      round(ms), costo, error[:300]))
    except Exception as e:
        print(f"⚠️ No pude guardar la métrica de voz: {e}")
    if origen == "fish":
        print(f"🎙️ Fish {ms:.0f} ms · {n} bytes · ${costo:.5f} (en el modelo pago serían ${n * PRECIO_FISH_PAGO:.5f})")


def resumen_voz(horas: int = 24) -> dict:
    desde = (pdb.ahora() - timedelta(hours=horas)).isoformat(timespec="seconds")
    try:
        filas = pdb.filas("SELECT * FROM metricas_voz WHERE creado >= ?", (desde,))
    except Exception:
        filas = []
    fish = [f for f in filas if f["origen"] == "fish"]
    bytes_fish = sum(f["bytes"] for f in fish)
    return {
        "frases": len(filas),
        "desde_disco": sum(1 for f in filas if f["origen"] == "cache"),
        "pedidas_a_fish": len(fish),
        "fallos": sum(1 for f in filas if f["origen"] == "fallo"),
        "bytes_enviados": bytes_fish,
        "costo_real": round(sum(f["costo"] for f in fish), 5),
        "costo_si_fuera_pago": round(bytes_fish * PRECIO_FISH_PAGO, 5),
        "ms_fish_tipico": _percentil([f["ms"] for f in fish], 50),
        "ultimo_error": next((f["error"] for f in reversed(filas) if f["error"]), ""),
    }


# ── Resumen ─────────────────────────────────────────────────

def _percentil(valores: list[float], p: float) -> int:
    if not valores:
        return 0
    v = sorted(valores)
    k = min(len(v) - 1, max(0, round(p / 100 * (len(v) - 1))))
    return round(v[k])


def resumen(horas: int = 24, incluir_pruebas: bool = False) -> dict:
    desde = (pdb.ahora() - timedelta(hours=horas)).isoformat(timespec="seconds")
    filas = pdb.filas("SELECT * FROM metricas WHERE creado >= ?" + ("" if incluir_pruebas else " AND prueba = 0"),
                      (desde,))
    por_ruta: dict[str, list[dict]] = {}
    for f in filas:
        por_ruta.setdefault(f["ruta"], []).append(f)
    rutas = {}
    for ruta, fs in sorted(por_ruta.items()):
        tiempos = [f["total_ms"] for f in fs]
        rutas[ruta] = {"mensajes": len(fs), "p50_ms": _percentil(tiempos, 50), "p95_ms": _percentil(tiempos, 95),
                       "max_ms": max(tiempos), "promedio_ia_ms": round(statistics.mean(f["ia_ms"] for f in fs)),
                       "llamadas_ia_prom": round(statistics.mean(f["llamadas_ia"] for f in fs), 1)}
    herramientas: dict[str, int] = {}
    for f in filas:
        for h in json.loads(f["herramientas"] or "[]"):
            herramientas[h] = herramientas.get(h, 0) + 1
    lentos = sorted(filas, key=lambda f: -f["total_ms"])[:8]
    return {
        "horas": horas,
        "mensajes": len(filas),
        "costo_total": round(sum(f["costo"] for f in filas), 5),
        "tokens_in": sum(f["tokens_in"] for f in filas),
        "tokens_out": sum(f["tokens_out"] for f in filas),
        "errores": [{"mensaje": f["mensaje"], "error": f["error"]} for f in filas if f["error"]][:10],
        "por_ruta": rutas,
        "herramientas": dict(sorted(herramientas.items(), key=lambda x: -x[1])),
        "mas_lentos": [{"ms": f["total_ms"], "ruta": f["ruta"], "mensaje": f["mensaje"][:80],
                        "llamadas_ia": f["llamadas_ia"]} for f in lentos],
        "voz": resumen_voz(horas),
    }


def resumen_texto(horas: int = 24) -> str:
    r = resumen(horas)
    v = r["voz"]
    linea_voz = (f"🎙️ Voz: {v['frases']} frases · {v['desde_disco']} del disco · {v['pedidas_a_fish']} a Fish "
                 f"({v['bytes_enviados']} bytes, típico {v['ms_fish_tipico']} ms) · ${v['costo_real']:.4f} "
                 f"(pago serían ${v['costo_si_fuera_pago']:.4f})" + (f" · ❌ {v['fallos']} fallos" if v["fallos"] else "")
                 ) if v["frases"] else ""
    if not r["mensajes"]:
        return f"📊 Sin mensajes en las últimas {horas} h." + (f"\n{linea_voz}" if linea_voz else "")
    nombres = {"bienestar": "SOS / bienestar", "lecturas": "Lecturas", "modos": "Modos", "musica": "Música / radio",
               "ia": "IA (Claude)", "error": "Errores"}
    lineas = [f"📊 Rendimiento últimas {horas} h · {r['mensajes']} mensajes · ${r['costo_total']:.4f}"]
    for ruta, d in r["por_ruta"].items():
        lineas.append(f"• {nombres.get(ruta, ruta)}: {d['mensajes']} · típico {d['p50_ms']} ms · "
                      f"lento {d['p95_ms']} ms" + (f" · {d['llamadas_ia_prom']} llamadas IA" if ruta == "ia" else ""))
    if r["herramientas"]:
        lineas.append("🔧 " + ", ".join(f"{k} ({v})" for k, v in list(r["herramientas"].items())[:6]))
    if r["mas_lentos"]:
        l = r["mas_lentos"][0]
        lineas.append(f"🐢 Más lento: {l['ms']} ms — «{l['mensaje']}»")
    if r["errores"]:
        lineas.append(f"❌ {len(r['errores'])} errores (el último: {r['errores'][0]['error'][:60]})")
    if linea_voz:
        lineas.append(linea_voz)
    return "\n".join(lineas)