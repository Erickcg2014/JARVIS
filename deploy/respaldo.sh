#!/usr/bin/env bash
# deploy/respaldo.sh — Copia diaria de las bases de datos de Jarvis (se guardan 7 días).
# Los domingos además le envía la copia comprimida por Telegram.
set -uo pipefail
APP=/opt/jarvis/app
DESTINO=/opt/jarvis/respaldos
HOY=$(date +%F)
mkdir -p "$DESTINO/$HOY"

# Copia consistente de cada SQLite (aunque Jarvis esté escribiendo)
find "$APP/backend" -name "*.db" -not -path "*/node_modules/*" | while read -r db; do
  nombre=$(echo "${db#$APP/}" | tr '/' '_')
  sqlite3 "$db" ".backup '$DESTINO/$HOY/$nombre'"
done
cp "$APP"/backend/data/*.json "$DESTINO/$HOY/" 2>/dev/null || true
tar -czf "$DESTINO/jarvis-$HOY.tar.gz" -C "$DESTINO" "$HOY" && rm -rf "${DESTINO:?}/$HOY"
find "$DESTINO" -name "jarvis-*.tar.gz" -mtime +7 -delete

if [ "$(date +%u)" = "7" ]; then
  token=$(grep -E '^TELEGRAM_TOKEN=' "$APP/.env" | cut -d= -f2- | tr -d "\"' ")
  chat=$(grep -E '^TELEGRAM_CHAT_ID=' "$APP/.env" | cut -d= -f2- | tr -d "\"' ")
  [ -n "$token" ] && curl -fsS -m 60 "https://api.telegram.org/bot${token}/sendDocument" \
    -F "chat_id=${chat}" -F "document=@$DESTINO/jarvis-$HOY.tar.gz" \
    -F "caption=🗄️ Copia semanal de Jarvis ($HOY). Guárdela; no la reenvíe." -o /dev/null || true
fi
