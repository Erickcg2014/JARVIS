"""
backend/pruebas/bateria.py — Batería de pruebas de Jarvis (Fase 11)

Envía ~40 mensajes típicos y revisa, para cada uno:
  • si entró por la RUTA correcta (atajo rápido o IA),
  • si usó la HERRAMIENTA esperada,
  • cuánto TARDÓ, comparado con la meta de su tipo.
Todo corre en MODO PRUEBA: nada se abre, bloquea ni registra de verdad, y la
conversación de prueba no se mezcla con la tuya.

Uso (con el backend encendido, desde la raíz del proyecto):
    python backend/pruebas/bateria.py              → todas (≈ 30 llamadas a Claude, unos 2 centavos de dólar)
    python backend/pruebas/bateria.py --atajos     → solo atajos (gratis)
    python backend/pruebas/bateria.py --repetir 3  → repite cada mensaje para medir mejor
"""
import argparse
import os
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

API = os.getenv("JARVIS_API_URL", "http://127.0.0.1:8000")
REPORTES = Path(__file__).resolve().parents[1] / "data" / "reportes"

MUTANTES = {"crear_objetivo", "editar_objetivo", "registrar_avance", "deshacer_registro", "crear_bloque",
            "eliminar_bloque", "accion_bloque", "iniciar_modo", "crear_tarea", "recordar", "olvidar"}

# Metas de tiempo (ms)
META = {"atajo": 500, "ia": 3000, "ia_herramientas": 5000}

# (mensaje, ruta esperada, herramientas aceptadas o None)
CASOS = [
    # ── Atajos (sin IA) ──
    ("Jarvis, actívame", "musica", None),
    ("pon la radio", "musica", None),
    ("ponme algo relajante", "musica", None),
    ("pon mi playlist reggaeton en aleatorio", "musica", None),
    ("pausa", "musica", None),
    ("modo estudio por 25 minutos", "modos", None),
    ("modo trabajo para el proyecto", "modos", None),
    ("¿cuánto falta del modo?", "modos", None),
    ("termina el modo", "modos", None),
    ("estado del filtro", "modos", None),
    ("SOS", "bienestar", None),
    ("estoy tentado", "bienestar", None),
    ("días limpio", "bienestar", None),
    ("me voy a dormir", "bienestar", None),
    ("lectura de hoy", "lecturas", None),
    ("evangelio de hoy", "lecturas", None),
    ("dame una lectura sobre la ira", "lecturas", None),
    # ── Falsas alarmas: NO deben tomarse como atajos ──
    ("la radio del carro se dañó", "ia", None),
    ("me encanta la salsa de tomate", "ia", None),
    ("¿cuál es el siguiente paso del proyecto?", "ia", None),
    ("la tentación de comprar dulces es fuerte, jaja", "ia", None),
    ("tengo que estudiar para el examen de mañana", "ia", None),
    # ── IA conversación ──
    ("hola Jarvis, ¿cómo estás?", "ia", []),
    ("dame un consejo para concentrarme mejor", "ia", []),
    ("explícame en dos líneas qué es la técnica pomodoro", "ia", []),
    ("no tengo ganas de estudiar hoy", "ia", None),
    # ── IA con herramientas ──
    ("¿cómo voy esta semana con mis objetivos?", "ia", ["ver_progreso"]),
    ("fui al gym", "registro", None),
    ("estudié inglés una hora y media", "registro", None),
    ("ayer lavé la losa", "registro", None),
    ("ya saqué a Sacha", "registro", None),
    ("trabajé 3 horas en el proyecto", "registro", None),
    ("abre el jiggler", "pc", None),
    ("abre gmail en la cuenta de trabajo", "pc", None),
    ("abre en finanzas la carpeta frontend en vs code", "pc", None),
    ("lista mis proyectos", "pc", None),
    ("fui a comprar pan", "ia", None),
    ("no fui al gym hoy", "ia", None),
    ("trabajé en el proyecto", "ia", None),
    ("hice 45 minutos de datacamp y luego fui a misa", "ia", None),
    ("¿qué tengo en el horario de hoy?", "ia", ["ver_horario"]),
    ("agrega DataCamp lunes y miércoles a las 7 pm por una hora", "ia", ["crear_bloque"]),
    ("recuerda que los martes tengo clase de 6 a 8 pm", "ia", ["recordar"]),
    ("crea una tarea para pagar el internet el viernes, prioridad alta", "ia", ["crear_tarea"]),
    ("estoy con mucha rabia, dame algo para leer", "ia", ["lectura_para"]),
]

# Conversaciones de varios mensajes: prueban la MEMORIA
CONVERSACIONES = [
    [("crea un objetivo", "ia", []),
     ("meditar 10 minutos todos los días", "ia", ["crear_objetivo"])],
    [("quiero agregar un bloque al horario", "ia", []),
     ("ajedrez los sábados a las 4 pm, 30 minutos", "ia", ["crear_bloque"])],
]

VERDE, ROJO, AMARILLO, GRIS, FIN = "\033[92m", "\033[91m", "\033[93m", "\033[90m", "\033[0m"
if os.name == "nt":
    os.system("")   # activa colores en la consola de Windows


def enviar(cliente: httpx.Client, mensaje: str) -> dict:
    t0 = time.perf_counter()
    try:
        r = cliente.post("/chat/", json={"mensaje": mensaje, "origen": "pc"}, headers={"X-Jarvis-Prueba": "1"})
        ms = (time.perf_counter() - t0) * 1000
        if r.status_code != 200:
            return {"ok": False, "ms": ms, "error": f"HTTP {r.status_code}: {r.text[:120]}"}
        data = r.json()
        m = data.get("_metricas") or {}
        return {"ok": True, "ms": ms, "ruta": m.get("ruta"), "herramientas": m.get("herramientas", []),
                "llamadas_ia": m.get("llamadas_ia", 0), "ia_ms": m.get("ia_ms", 0),
                "respuesta": (data.get("respuesta") or "").replace("\n", " ")}
    except Exception as e:
        return {"ok": False, "ms": (time.perf_counter() - t0) * 1000, "error": str(e)}


def evaluar(caso, res) -> dict:
    mensaje, ruta_esp, herr_esp = caso
    if not res["ok"]:
        return {**res, "mensaje": mensaje, "ruta_ok": False, "herr_ok": False, "tiempo_ok": False, "tipo": "error"}
    ruta_ok = res["ruta"] == ruta_esp
    if herr_esp is None:
        herr_ok = True
    elif herr_esp == []:
        herr_ok = not res["herramientas"]
    else:
        herr_ok = any(h in res["herramientas"] for h in herr_esp)
    # Si solo se esperaba consultar, cambiar algo (registrar, crear…) es un error
    solo_lectura = herr_esp == [] or (herr_esp and not any(h in MUTANTES for h in herr_esp))
    if solo_lectura and any(h in MUTANTES for h in res.get("herramientas", [])):
        herr_ok = False
    tipo = "atajo" if res["ruta"] != "ia" else ("ia_herramientas" if res["herramientas"] else "ia")
    return {**res, "mensaje": mensaje, "ruta_esp": ruta_esp, "herr_esp": herr_esp, "ruta_ok": ruta_ok,
            "herr_ok": herr_ok, "tiempo_ok": res["ms"] <= META[tipo], "tipo": tipo}


def imprimir(e: dict):
    ok = e["ruta_ok"] and e["herr_ok"]
    icono = f"{VERDE}✓{FIN}" if ok else f"{ROJO}✗{FIN}"
    color_t = VERDE if e.get("tiempo_ok") else (AMARILLO if e["ms"] < 2 * META.get(e.get("tipo", "ia"), 3000) else ROJO)
    if not e["ok"]:
        print(f" {icono} {e['mensaje'][:48]:48} {ROJO}{e['error'][:60]}{FIN}")
        return
    ruta = e["ruta"] if e["ruta_ok"] else f"{ROJO}{e['ruta']} (esperaba {e['ruta_esp']}){FIN}"
    herr = ", ".join(e["herramientas"]) or "—"
    if not e["herr_ok"]:
        herr = f"{ROJO}{herr} (esperaba {e['herr_esp'] or 'ninguna'}){FIN}"
    print(f" {icono} {e['mensaje'][:48]:48} {color_t}{e['ms']:6.0f} ms{FIN}  {ruta:10} {GRIS}{herr}{FIN}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--atajos", action="store_true", help="solo atajos y falsas alarmas (sin gastar en Claude)")
    ap.add_argument("--repetir", type=int, default=1)
    args = ap.parse_args()

    casos = list(CASOS)
    if args.atajos:
        casos = [c for c in CASOS if c[1] != "ia"] + [c for c in CASOS if c[1] == "ia" and c[2] is None][:5]

    with httpx.Client(base_url=API, timeout=90) as cliente:
        listo, ultimo_error = False, ""
        for _ in range(6):                       # espera hasta ~30 s a que el backend responda
            try:
                r = cliente.get("/", timeout=5)
                listo = r.status_code == 200
                if listo:
                    break
                ultimo_error = f"HTTP {r.status_code}"
            except Exception as e:
                ultimo_error = f"{type(e).__name__}: {e}"
            print(f"{AMARILLO}… esperando al backend ({ultimo_error}){FIN}")
            time.sleep(5)
        if not listo:
            print(f"{ROJO}El backend en {API} no respondió.{FIN}\n  Último error: {ultimo_error}\n"
                  "  • ConnectError → no está encendido o usa otro puerto.\n"
                  "  • ReadTimeout  → está encendido pero ocupado: mira su terminal.")
            sys.exit(1)
        cliente.delete("/metricas/pruebas")

        resultados = []
        print(f"\n🧪 Batería de Jarvis — {len(casos)} mensajes" + (f" × {args.repetir}" if args.repetir > 1 else "") + "\n")
        for _ in range(args.repetir):
            for caso in casos:
                cliente.delete("/metricas/pruebas")      # cada mensaje suelto sin la conversación anterior
                e = evaluar(caso, enviar(cliente, caso[0]))
                resultados.append(e)
                imprimir(e)

        if not args.atajos:
            print("\n🧠 Memoria (conversaciones de varios mensajes)")
            for conv in CONVERSACIONES:
                cliente.delete("/metricas/pruebas")      # cada conversación empieza limpia
                for caso in conv:
                    e = evaluar(caso, enviar(cliente, caso[0]))
                    e["memoria"] = True
                    resultados.append(e)
                    imprimir(e)

        cliente.delete("/metricas/pruebas")

    # ── Resumen ──
    validos = [r for r in resultados if r["ok"]]
    print("\n📊 Resumen")
    aciertos = sum(1 for r in resultados if r["ruta_ok"] and r["herr_ok"])
    print(f"  Entendió bien: {aciertos}/{len(resultados)} ({100 * aciertos // max(len(resultados), 1)} %)")
    lineas_md = []
    for tipo, nombre in [("atajo", "Atajos"), ("ia", "IA sin herramientas"), ("ia_herramientas", "IA con herramientas")]:
        ts = [r["ms"] for r in validos if r["tipo"] == tipo]
        if ts:
            p50 = statistics.median(ts)
            p95 = sorted(ts)[max(0, round(0.95 * (len(ts) - 1)))]
            dentro = sum(1 for t in ts if t <= META[tipo])
            color = VERDE if p50 <= META[tipo] else ROJO
            print(f"  {nombre:22} típico {color}{p50:5.0f} ms{FIN} · lento {p95:5.0f} ms · "
                  f"meta {META[tipo]} ms ({dentro}/{len(ts)} dentro)")
            lineas_md.append(f"| {nombre} | {len(ts)} | {p50:.0f} | {p95:.0f} | {META[tipo]} | {dentro}/{len(ts)} |")
    errores = [r for r in resultados if not (r["ruta_ok"] and r["herr_ok"])]

    # ── Reporte en Markdown ──
    REPORTES.mkdir(parents=True, exist_ok=True)
    nombre = REPORTES / f"bateria_{datetime.now():%Y%m%d_%H%M}.md"
    with open(nombre, "w", encoding="utf-8") as f:
        f.write(f"# Batería de Jarvis — {datetime.now():%Y-%m-%d %H:%M}\n\n")
        f.write(f"Entendió bien: **{aciertos}/{len(resultados)}**\n\n")
        f.write("| Tipo | Mensajes | Típico (ms) | Lento p95 (ms) | Meta (ms) | Dentro de meta |\n|---|---|---|---|---|---|\n")
        f.write("\n".join(lineas_md) + "\n\n## Detalle\n\n")
        f.write("| ✓ | Mensaje | ms | Ruta | Herramientas | Respuesta |\n|---|---|---|---|---|---|\n")
        for r in resultados:
            ok = "✅" if r["ruta_ok"] and r["herr_ok"] else "❌"
            resp = (r.get("respuesta") or r.get("error", ""))[:90].replace("|", "/")
            f.write(f"| {ok} | {r['mensaje']} | {r['ms']:.0f} | {r.get('ruta', '-')} | "
                    f"{', '.join(r.get('herramientas') or []) or '—'} | {resp} |\n")
        if errores:
            f.write("\n## A revisar\n\n" + "\n".join(
                f"- «{r['mensaje']}»: ruta {r.get('ruta')} (esperada {r.get('ruta_esp')}), "
                f"herramientas {r.get('herramientas')} (esperadas {r.get('herr_esp')})" for r in errores) + "\n")
    print(f"\n📝 Reporte guardado en {nombre}")


if __name__ == "__main__":
    main()