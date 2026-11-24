"""
backend/pruebas/google_calendario.py — Revisa (o renueva) la conexión con Google Calendar

    python backend/pruebas/google_calendario.py               → cuenta conectada, permisos y calendarios
    python backend/pruebas/google_calendario.py --reautorizar → pide permiso completo de Calendar
                                                                (para crear el calendario «Jarvis»)
"""
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from backend.services import gcal, productividad_db as pdb  # noqa: E402


def reautorizar():
    from google_auth_oauthlib.flow import InstalledAppFlow
    if gcal.TOKEN.exists():
        respaldo = gcal.TOKEN.with_suffix(".respaldo.json")
        shutil.copy(gcal.TOKEN, respaldo)
        print(f"💾 Respaldo del token anterior: {respaldo.name}")
    flujo = InstalledAppFlow.from_client_secrets_file(str(gcal.CLIENTE), [gcal.ALCANCE_COMPLETO])
    creds = flujo.run_local_server(port=0, prompt="consent")
    gcal.TOKEN.write_text(creds.to_json(), encoding="utf-8")
    print("✅ Token renovado con permiso completo de Calendar. Elija la cuenta PERSONAL en el navegador.")


def main():
    pdb.init()
    if "--reautorizar" in sys.argv:
        reautorizar()
    try:
        i = gcal.info()
    except Exception as e:
        print(f"❌ No pude conectar: {e}")
        return
    print(f"👤 Cuenta conectada: {i['cuenta']}")
    print(f"🔑 Permisos: {', '.join(s.rsplit('/', 1)[-1] for s in i['alcances']) or '(no indicados)'}")
    print(f"🗓️ ¿Puede crear el calendario «Jarvis»?: {'sí' if i['puede_crear_calendarios'] else 'no (use --reautorizar)'}")
    print("\nCalendarios visibles:")
    for c in i["calendarios"]:
        print(f"  • {c['nombre']}  [{c['acceso']}]  {c['id']}")
    print(f"\n💼 Calendario(s) del trabajo detectados: {i['trabajo'] or 'ninguno'}")
    if i["trabajo"]:
        ahora = datetime.now(pdb.TZ)
        ocupado = gcal.ocupado(ahora, ahora + timedelta(days=7))
        print(f"   Ocupado en los próximos 7 días: {len(ocupado)} bloque(s)")
        for a, b in ocupado[:8]:
            print(f"   - {a:%a %d %H:%M}–{b:%H:%M}")


main()