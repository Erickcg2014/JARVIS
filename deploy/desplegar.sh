#!/usr/bin/env bash
# deploy/desplegar.sh — Aplica en el servidor lo último de la rama main.
#   Lo corre el temporizador jarvis-actualizar cada 2 min (solo actúa si hay commits nuevos).
#   Manual: bash deploy/desplegar.sh --forzar
# Si el backend no arranca con la versión nueva, vuelve solo a la anterior y avisa por Telegram.
set -uo pipefail

APP=/opt/jarvis/app
VENV=/opt/jarvis/venv
WWW=/var/www/jarvis
RAMA=main
LOG=/opt/jarvis/despliegues.log
FORZAR=${1:-}

cd "$APP" || exit 1
exec 9>/tmp/jarvis-desplegar.lock
flock -n 9 || exit 0                                   # ya hay un despliegue en curso

log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }

telegram() {
  local token chat
  token=$(grep -E '^TELEGRAM_TOKEN=' .env | cut -d= -f2- | tr -d "\"' ")
  chat=$(grep -E '^TELEGRAM_CHAT_ID=' .env | cut -d= -f2- | tr -d "\"' ")
  [ -n "$token" ] && [ -n "$chat" ] && curl -fsS -m 15 "https://api.telegram.org/bot${token}/sendMessage" \
    --data-urlencode "chat_id=${chat}" --data-urlencode "text=$1" -o /dev/null || true
}

git fetch -q origin "$RAMA" || { log "❌ git fetch falló"; exit 1; }
ANTES=$(git rev-parse HEAD)
DESPUES=$(git rev-parse "origin/$RAMA")
if [ "$FORZAR" != "--forzar" ] && [ "$ANTES" = "$DESPUES" ]; then
  exit 0
fi

CAMBIOS=$(git diff --name-only "$ANTES" "$DESPUES")
git merge -q --ff-only "origin/$RAMA" || { log "❌ No pude avanzar a origin/$RAMA (¿cambios locales en el servidor?)"; exit 1; }
MENSAJE=$(git log -1 --pretty=%s)
log "▶ Desplegando ${DESPUES:0:7}: $MENSAJE"

# Carpeta del frontend: la que tenga angular.json
ANGULAR=$(find "$APP" -maxdepth 3 -name angular.json -not -path '*/node_modules/*' | head -1)
FRONT=${ANGULAR:+$(dirname "$ANGULAR")}
FRONT_REL=${FRONT:+${FRONT#$APP/}}
FRONT_REL=${FRONT_REL:-__sin_frontend__}

# 1) Dependencias de Python
if [ "$FORZAR" = "--forzar" ] || echo "$CAMBIOS" | grep -qE 'requirements'; then
  log "  · pip install"
  "$VENV/bin/pip" install -q -r deploy/requirements-servidor.txt || log "  ⚠️ pip install tuvo errores"
fi

# 2) Frontend
if [ -n "$FRONT" ] && { [ "$FORZAR" = "--forzar" ] || echo "$CAMBIOS" | grep -q "^${FRONT_REL}/"; }; then
  log "  · build del frontend ($FRONT)"
  (
    cd "$FRONT" && npm ci --no-audit --no-fund --loglevel=error && npx ng build --configuration production
  ) >> "$LOG" 2>&1
  if [ $? -eq 0 ]; then
    INDEX=$(find "$FRONT/dist" -maxdepth 3 -name index.html | head -1)
    sudo mkdir -p "$WWW"
    sudo rsync -a --delete "$(dirname "$INDEX")/" "$WWW/"
    log "  · frontend publicado"
  else
    log "  ❌ el build del frontend falló; la app sigue con la versión anterior"
    telegram "⚠️ Jarvis: el build de la app falló en ${DESPUES:0:7} ($MENSAJE). Sigue la versión anterior de la app."
  fi
fi

# 3) Backend
if [ "$FORZAR" = "--forzar" ] || echo "$CAMBIOS" | grep -qvE "^${FRONT_REL}/"; then
  log "  · reiniciando backend"
  sudo systemctl restart jarvis
  OK=0
  for _ in $(seq 1 30); do
    sleep 2
    if curl -fsS -m 3 http://127.0.0.1:8000/salud > /dev/null; then OK=1; break; fi
  done
  if [ $OK -ne 1 ]; then
    log "  ❌ el backend no respondió: vuelvo a ${ANTES:0:7}"
    git reset -q --hard "$ANTES"
    sudo systemctl restart jarvis
    telegram "❌ Jarvis: la versión ${DESPUES:0:7} ($MENSAJE) no arrancó. Volví a la anterior. Revise: journalctl -u jarvis -n 80"
    exit 1
  fi
fi

log "✅ Desplegado ${DESPUES:0:7}"
[ "$FORZAR" = "--forzar" ] || telegram "✅ Jarvis actualizado: $MENSAJE (${DESPUES:0:7})"
