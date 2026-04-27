"""
config.py — Carga y expone la configuración global de Jarvis.

Uso en cualquier módulo:
    from modules.config import cfg, nombre_completo, tratamiento, nombre

    cfg               → dict completo de settings.json
    tratamiento       → "señor" / "señora"
    nombre            → "Erick"
    nombre_completo   → "señor Erick"
"""

import json
import os

BASE_DIR     = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS_FILE = os.path.join(BASE_DIR, "config", "settings.json")

_DEFAULTS = {
    "usuario": {
        "nombre":      "Usuario",
        "tratamiento": "señor",
    },
    "youtube_url":    "https://www.youtube.com",
    "nuevo_proyecto": os.path.join(os.path.expanduser("~"), "Desktop", "proyecto"),
    "threshold":      0.15,
    "cooldown":       0.10,
    "double_window":  2.0,
}


def _cargar() -> dict:
    if os.path.exists(SETTINGS_FILE):
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return _DEFAULTS


cfg         = _cargar()

_usuario    = cfg.get("usuario", _DEFAULTS["usuario"])
tratamiento = _usuario.get("tratamiento", "señor").strip()
nombre      = _usuario.get("nombre", "Usuario").strip()

nombre_completo = f"{tratamiento} {nombre}"