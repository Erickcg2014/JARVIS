"""
backend/services/blocker.py — Bloqueo de distracciones y filtro de contenido adulto (Fase 6)

Usa el archivo hosts de Windows con dos secciones independientes:
    # >>> JARVIS ENFOQUE   … sitios de distracción (solo durante un modo)
    # >>> JARVIS FILTRO    … contenido adulto + SafeSearch (siempre activo)
    # >>> JARVIS NOCHE     … horas de riesgo (22:00–05:00)
    # >>> JARVIS SOS       … bloqueo de emergencia de 30 min tras un SOS
Todo lo que está fuera de esas secciones no se toca.

Filtro de contenido adulto: por defecto usa el DNS para familias de Cloudflare (1.1.1.3)
en los adaptadores de red activos — NO una lista gigante en el hosts, que atasca el servicio
DNS de Windows. El hosts solo guarda SafeSearch y los bloqueos pequeños de los modos.
(Con "metodo": "hosts" en bloqueos.json se usa la lista antigua.)

Requiere que el backend corra como ADMINISTRADOR (start-jarvis.bat ya lo pide).
"""
import asyncio
import concurrent.futures
import ctypes
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import httpx

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
CONFIG = DATA_DIR / "bloqueos.json"
LISTA_ADULTOS = DATA_DIR / "filtro_adultos.txt"
ESTADO_FILTRO = DATA_DIR / "filtro_estado.json"

HOSTS = Path(os.getenv(
    "JARVIS_HOSTS_PATH",
    r"C:\Windows\System32\drivers\etc\hosts" if sys.platform == "win32" else "/etc/hosts",
))
BACKUP = DATA_DIR / "hosts.backup"

SECCION_ENFOQUE = "JARVIS ENFOQUE"
SECCION_FILTRO = "JARVIS FILTRO"

# Buscadores con SafeSearch forzado: dominio → host que fuerza la búsqueda segura
SAFE_SEARCH = {
    "forcesafesearch.google.com": [
        "www.google.com", "google.com", "www.google.com.co", "google.com.co",
        "www.google.es", "www.google.com.mx",
    ],
    "strict.bing.com": ["www.bing.com", "bing.com"],
    "safe.duckduckgo.com": ["duckduckgo.com", "www.duckduckgo.com"],
}


# ════════════════════════════════════════════════════════════
#  Utilidades
# ════════════════════════════════════════════════════════════

def config() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def es_admin() -> bool:
    if sys.platform != "win32":
        return os.access(HOSTS, os.W_OK)
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _leer_hosts() -> str:
    raw = HOSTS.read_bytes()
    for enc in ("utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def _quitar_seccion(texto: str, nombre: str) -> str:
    ini, fin = f"# >>> {nombre}", f"# <<< {nombre}"
    salida, dentro = [], False
    for linea in texto.splitlines():
        if linea.strip() == ini:
            dentro = True
            continue
        if linea.strip() == fin:
            dentro = False
            continue
        if not dentro:
            salida.append(linea)
    return "\n".join(salida).rstrip() + "\n"


def _escribir_seccion(nombre: str, lineas: list[str]) -> bool:
    """Reemplaza (o borra si lineas está vacío) una sección de Jarvis en hosts."""
    if not es_admin():
        print("⚠️ Bloqueo: el backend no corre como administrador; no puedo editar hosts.")
        return False
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not BACKUP.exists():
        shutil.copy2(HOSTS, BACKUP)               # copia del hosts original, por si acaso

    original = _leer_hosts()
    texto = _quitar_seccion(original, nombre)
    if lineas:
        texto += f"\n# >>> {nombre}\n" + "\n".join(lineas) + f"\n# <<< {nombre}\n"
    if texto.replace("\r\n", "\n").strip() == original.replace("\r\n", "\n").strip():
        return True                                # nada cambió: no tocar el archivo

    try:
        _guardar_hosts(texto)
    except PermissionError as e:
        print(f"⚠️ Windows no dejó escribir el archivo hosts ({e}). ¿El backend corre como administrador? "
              "¿El antivirus protege el hosts?")
        return False
    _limpiar_dns()
    return True


def _guardar_hosts(texto: str):
    """
    Escribe el hosts EN SU LUGAR. Reemplazarlo con otro archivo (os.replace) falla con
    «Acceso denegado» cuando el servicio DNS o el antivirus lo tienen abierto.
    """
    contenido = texto.replace("\r\n", "\n").replace("\n", "\r\n") if sys.platform == "win32" else texto
    for intento in range(6):                       # el servicio DNS puede tenerlo ocupado un momento
        try:
            _escribir_en_sitio(contenido)
            return
        except PermissionError:
            if intento < 5:
                time.sleep(1)
    try:
        _escribir_en_sitio(contenido)
    except PermissionError:
        # Causa más común: el hosts quedó con atributo «solo lectura». Se lo quitamos y reintentamos.
        try:
            os.chmod(HOSTS, stat.S_IREAD | stat.S_IWRITE)
            _escribir_en_sitio(contenido)
            print("ℹ️ El archivo hosts estaba como «solo lectura»; se lo quité para poder escribirlo.")
        except PermissionError as e:
            raise PermissionError(
                f"{e}. Si el backend corre como administrador, lo más probable es que el antivirus "
                "(Microsoft Defender) esté protegiendo el hosts: revisa Seguridad de Windows → "
                "Historial de protección.") from e


def _escribir_en_sitio(contenido: str):
    with open(HOSTS, "r+", encoding="utf-8", newline="") as f:
        f.seek(0)
        f.write(contenido)
        f.truncate()


def _limpiar_dns():
    if sys.platform == "win32":
        try:
            subprocess.run(["ipconfig", "/flushdns"], capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            print("⚠️ ipconfig /flushdns tardó demasiado; se omite")


def _lineas_bloqueo(dominios: list[str]) -> list[str]:
    lineas = []
    for d in sorted({d.strip().lower() for d in dominios if d.strip()}):
        lineas.append(f"0.0.0.0 {d}")
        lineas.append(f":: {d}")
    return lineas


# ════════════════════════════════════════════════════════════
#  Bloqueo de enfoque (durante un modo)
# ════════════════════════════════════════════════════════════

def bloquear_grupos(grupos: list[str]) -> dict:
    cfg = config()["grupos"]
    sitios, procesos = [], []
    for g in grupos:
        if g in cfg:
            sitios += cfg[g].get("sitios", [])
            procesos += cfg[g].get("procesos", [])
    ok = _escribir_seccion(SECCION_ENFOQUE, _lineas_bloqueo(sitios)) if sitios else True
    return {"ok": ok, "sitios": len(set(sitios)), "procesos": sorted(set(procesos))}


def desbloquear_enfoque() -> bool:
    if not es_admin():
        return False
    if f"# >>> {SECCION_ENFOQUE}" not in _leer_hosts():
        return True
    return _escribir_seccion(SECCION_ENFOQUE, [])


def bloquear_seccion(nombre: str, sitios: list[str]) -> bool:
    """Sección de bloqueo independiente (noche, SOS…)."""
    return _escribir_seccion(nombre, _lineas_bloqueo(sitios)) if sitios else True


def quitar_seccion(nombre: str) -> bool:
    if not es_admin() or not HOSTS.exists():
        return False
    if f"# >>> {nombre}" not in _leer_hosts():
        return True
    return _escribir_seccion(nombre, [])


def youtube_bloqueado() -> bool:
    """¿Alguna sección de Jarvis está bloqueando www.youtube.com ahora mismo?"""
    try:
        return "0.0.0.0 www.youtube.com" in _leer_hosts()
    except Exception:
        return False


def cerrar_procesos(nombres: list[str]) -> list[str]:
    """Cierra los procesos indicados. Devuelve los nombres que cerró."""
    if not nombres:
        return []
    try:
        import psutil
    except ImportError:
        print("⚠️ Falta psutil: pip install psutil")
        return []
    objetivo = {n.lower() for n in nombres}
    cerrados = set()
    for p in psutil.process_iter(["name"]):
        try:
            nombre = (p.info["name"] or "")
            if nombre.lower() in objetivo:
                p.kill()
                cerrados.add(nombre)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return sorted(cerrados)


# ════════════════════════════════════════════════════════════
#  Filtro de contenido adulto (siempre activo)
# ════════════════════════════════════════════════════════════

def _estado_filtro() -> dict:
    try:
        return json.loads(ESTADO_FILTRO.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _guardar_estado_filtro(estado: dict):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ESTADO_FILTRO.write_text(json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8")


async def _descargar_lista(url: str) -> list[str]:
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        r = await client.get(url)
        r.raise_for_status()
    dominios = []
    for linea in r.text.splitlines():
        partes = linea.split("#", 1)[0].split()
        if len(partes) >= 2 and partes[0] in ("0.0.0.0", "127.0.0.1") and partes[1] not in ("0.0.0.0", "localhost"):
            dominios.append(partes[1].lower())
    return dominios


async def _lista_adultos(cfg: dict, forzar=False) -> list[str]:
    dias = cfg.get("actualizar_cada_dias", 7)
    vieja = (not LISTA_ADULTOS.exists()
             or time.time() - LISTA_ADULTOS.stat().st_mtime > dias * 86400)
    if forzar or vieja:
        try:
            dominios = await _descargar_lista(cfg["lista_url"])
            if len(dominios) > 1000:                    # sanidad: no reemplazar con una lista rota
                DATA_DIR.mkdir(parents=True, exist_ok=True)
                LISTA_ADULTOS.write_text("\n".join(dominios), encoding="utf-8")
                print(f"🛡️ Lista del filtro actualizada: {len(dominios):,} dominios")
        except Exception as e:
            print(f"⚠️ No pude descargar la lista del filtro ({e}); uso la guardada.")
    if LISTA_ADULTOS.exists():
        return LISTA_ADULTOS.read_text(encoding="utf-8").split()
    return []


def _lineas_safe_search() -> list[str]:
    """Resuelve las IP de búsqueda segura en paralelo y con tiempo límite (nunca se queda colgado)."""
    lineas = []
    ejecutor = concurrent.futures.ThreadPoolExecutor(max_workers=len(SAFE_SEARCH))
    futuros = {destino: ejecutor.submit(socket.gethostbyname, destino) for destino in SAFE_SEARCH}
    limite = time.monotonic() + 6                       # 6 s en total para los tres buscadores
    for destino, futuro in futuros.items():
        try:
            ip = futuro.result(timeout=max(0.1, limite - time.monotonic()))
            lineas += [f"{ip} {d}" for d in SAFE_SEARCH[destino]]
        except Exception:
            print(f"⚠️ SafeSearch: no pude resolver {destino} a tiempo; sigo sin él")
    ejecutor.shutdown(wait=False, cancel_futures=True)
    return lineas


# ════════════════════════════════════════════════════════════
#  Filtro por DNS para familias (método por defecto)
# ════════════════════════════════════════════════════════════

DNS_FAMILIA = ["1.1.1.3", "1.0.0.3", "2606:4700:4700::1113", "2606:4700:4700::1003"]


def _powershell(script: str, timeout: int = 40) -> str:
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:300])
    return r.stdout.strip()


def adaptadores_dns() -> list[dict]:
    """Adaptadores de red físicos conectados y su DNS IPv4 actual."""
    if sys.platform != "win32":
        return []
    salida = _powershell(
        "$r=@(); foreach($a in Get-NetAdapter -Physical | Where-Object Status -eq 'Up'){"
        " $s=(Get-DnsClientServerAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4).ServerAddresses;"
        " $r += [pscustomobject]@{nombre=$a.Name; idx=$a.ifIndex; dns=($s -join ',')} };"
        " ConvertTo-Json -InputObject @($r) -Compress")
    return json.loads(salida or "[]")


# Consultar el DNS con PowerShell tarda 3-8 s en Windows, así que el resultado se guarda
# unos minutos. La vigilancia de cada 30 min y cualquier cambio de DNS lo refrescan.
_DNS_CACHE_SEG = 15 * 60
_dns_cache: dict = {"valor": None, "hora": 0.0}


def dns_familia_activo(usar_cache: bool = True) -> bool | None:
    if usar_cache and _dns_cache["hora"] and time.time() - _dns_cache["hora"] < _DNS_CACHE_SEG:
        return _dns_cache["valor"]
    try:
        adaptadores = adaptadores_dns()
    except Exception:
        return None
    valor = all(a["dns"].startswith("1.1.1.3") for a in adaptadores) if adaptadores else None
    _dns_cache.update(valor=valor, hora=time.time())
    return valor


def _olvidar_cache_dns():
    _dns_cache.update(valor=None, hora=0.0)


def _poner_dns_familia() -> list[str]:
    cambiados = []
    adaptadores = adaptadores_dns()
    for a in adaptadores:
        if not a["dns"].startswith("1.1.1.3"):
            servidores = ",".join(f"'{d}'" for d in DNS_FAMILIA)
            _powershell(f"Set-DnsClientServerAddress -InterfaceIndex {a['idx']} -ServerAddresses ({servidores})")
            cambiados.append(a["nombre"])
    if cambiados:
        _limpiar_dns()
    _dns_cache.update(valor=True if adaptadores else None, hora=time.time())
    return cambiados


def _quitar_dns_familia() -> list[str]:
    restaurados = []
    for a in adaptadores_dns():
        if a["dns"].startswith("1.1.1.3"):
            _powershell(f"Set-DnsClientServerAddress -InterfaceIndex {a['idx']} -ResetServerAddresses")
            restaurados.append(a["nombre"])
    if restaurados:
        _limpiar_dns()
    _dns_cache.update(valor=False, hora=time.time())
    return restaurados


def _metodo() -> str:
    return config()["filtro_adulto"].get("metodo", "dns")


async def aplicar_filtro_adulto(forzar_descarga=False) -> dict:
    cfg = config()["filtro_adulto"]
    estado = _estado_filtro()
    if not cfg.get("activo", True) or estado.get("desactivado"):
        return {"activo": False}

    if _metodo() == "dns":
        if not es_admin():
            return {"activo": False}
        # Si quedó la lista grande de antes en el hosts, se reemplaza por solo SafeSearch
        lineas = await asyncio.to_thread(_lineas_safe_search) if cfg.get("safe_search", True) else []
        await asyncio.to_thread(_escribir_seccion, SECCION_FILTRO, lineas)
        try:
            cambiados = await asyncio.to_thread(_poner_dns_familia)
        except Exception as e:
            print(f"⚠️ No pude configurar el DNS para familias: {e}")
            return {"activo": False, "metodo": "dns", "error": str(e)}
        if cambiados:
            print(f"🛡️ DNS para familias configurado en: {', '.join(cambiados)}")
        return {"activo": True, "metodo": "dns", "safe_search": bool(lineas)}

    dominios = await _lista_adultos(cfg, forzar_descarga)
    # Formato compacto: 9 dominios por línea. Con 77.000 líneas sueltas el servicio DNS de
    # Windows se vuelve muy lento (y con él todo internet); así son ~8.500 líneas.
    lineas = [f"0.0.0.0 {' '.join(dominios[i:i + 9])}" for i in range(0, len(dominios), 9)]
    if cfg.get("safe_search", True):
        lineas += await asyncio.to_thread(_lineas_safe_search)
    # Escribir 8.500 líneas y limpiar el DNS va en otro hilo: el backend sigue atendiendo
    ok = await asyncio.to_thread(_escribir_seccion, SECCION_FILTRO, lineas)
    return {"activo": ok, "dominios": len(dominios), "safe_search": cfg.get("safe_search", True)}


def estado_filtro() -> dict:
    cfg = config()["filtro_adulto"]
    est = _estado_filtro()
    if _metodo() == "dns":
        activo = bool(dns_familia_activo()) and not est.get("desactivado")
        dominios = 0
    else:
        activo = HOSTS.exists() and f"# >>> {SECCION_FILTRO}" in _leer_hosts() and not est.get("desactivado")
        dominios = len(LISTA_ADULTOS.read_text(encoding="utf-8").split()) if LISTA_ADULTOS.exists() else 0
    respuesta = {"activo": activo, "metodo": _metodo(), "dominios": dominios, "admin": es_admin()}
    if est.get("solicitud_desactivar"):
        espera = cfg.get("espera_para_desactivar_min", 60) * 60
        restante = int(est["solicitud_desactivar"] + espera - time.time())
        respuesta["desactivar_en_min"] = max(0, (restante + 59) // 60)
    return respuesta


def pedir_desactivar_filtro() -> dict:
    """
    Desactivar no es inmediato: la primera vez inicia una espera (60 min por defecto).
    Pasada la espera, volver a pedirlo lo desactiva. Es una pausa para pensarlo.
    """
    cfg = config()["filtro_adulto"]
    espera = cfg.get("espera_para_desactivar_min", 60) * 60
    est = _estado_filtro()
    ahora = time.time()

    if est.get("desactivado"):
        return {"estado": "ya_desactivado"}

    pedido = est.get("solicitud_desactivar")
    if not pedido:
        est["solicitud_desactivar"] = ahora
        _guardar_estado_filtro(est)
        return {"estado": "espera_iniciada", "minutos": espera // 60}

    restante = pedido + espera - ahora
    if restante > 0:
        return {"estado": "en_espera", "minutos": int(restante // 60) + 1}

    # Pasó la espera: se desactiva
    _escribir_seccion(SECCION_FILTRO, [])
    if _metodo() == "dns":
        try:
            _quitar_dns_familia()
        except Exception as e:
            print(f"⚠️ No pude restaurar el DNS automático: {e}")
    _guardar_estado_filtro({"desactivado": True, "desde": ahora})
    return {"estado": "desactivado"}


def cancelar_desactivar_filtro() -> bool:
    est = _estado_filtro()
    if est.get("solicitud_desactivar"):
        est.pop("solicitud_desactivar")
        _guardar_estado_filtro(est)
        return True
    return False


async def reactivar_filtro() -> dict:
    _guardar_estado_filtro({})
    return await aplicar_filtro_adulto()


def restaurar_hosts_original() -> bool:
    """Emergencia: quita TODAS las secciones de Jarvis del hosts."""
    if not es_admin():
        return False
    texto = _leer_hosts()
    for nombre in (SECCION_ENFOQUE, SECCION_FILTRO, "JARVIS NOCHE", "JARVIS SOS"):
        texto = _quitar_seccion(texto, nombre)
    _guardar_hosts(texto)
    _limpiar_dns()
    return True