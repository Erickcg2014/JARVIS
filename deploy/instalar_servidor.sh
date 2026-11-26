#!/usr/bin/env bash
# deploy/instalar_servidor.sh — Instala Jarvis en el servidor de Oracle (Ubuntu 24.04, una sola vez).
#
# Uso (en el servidor, como ubuntu):
#   curl -fsSLO <este archivo>  ó  cópielo con scp
#   bash instalar_servidor.sh git@github.com:USUARIO/JARVIS.git jarvis-erick.duckdns.org
#
# Qué hace:
#   1. Actualiza Ubuntu, zona horaria Bogotá, firewall (80/443), fail2ban y actualizaciones automáticas.
#   2. Instala Python, Node.js 20 y Caddy (HTTPS automático).
#   3. Crea una llave de SOLO LECTURA para su repo privado (usted la agrega en GitHub → Deploy keys).
#   4. Clona el repo en /opt/jarvis/app, crea el entorno de Python y el .env (con secretos nuevos).
#   5. Servicios: jarvis (backend), actualización automática desde main, respaldo diario y DuckDNS.
set -euo pipefail

REPO=${1:?"Falta la URL SSH del repo (git@github.com:USUARIO/JARVIS.git)"}
DOMINIO=${2:?"Falta el dominio (jarvis-erick.duckdns.org)"}
APP=/opt/jarvis/app
VENV=/opt/jarvis/venv

paso() { echo; echo "════ $* ════"; }

paso "1/8 Sistema"
sudo timedatectl set-timezone America/Bogota
sudo apt-get update -y
sudo DEBIAN_FRONTEND=noninteractive apt-get upgrade -y
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y git python3-venv python3-pip sqlite3 rsync curl \
  fail2ban unattended-upgrades netfilter-persistent iptables-persistent debian-keyring debian-archive-keyring \
  apt-transport-https gnupg ffmpeg
sudo systemctl enable --now fail2ban
sudo dpkg-reconfigure -f noninteractive unattended-upgrades

paso "2/8 Firewall del servidor (Oracle trae los puertos web cerrados en iptables)"
for p in 80 443; do
  sudo iptables -C INPUT -p tcp --dport $p -m state --state NEW -j ACCEPT 2>/dev/null || \
    sudo iptables -I INPUT 5 -p tcp --dport $p -m state --state NEW -j ACCEPT
done
sudo netfilter-persistent save

paso "3/8 Node.js 20 y Caddy"
if ! command -v node >/dev/null || [ "$(node -v | cut -d. -f1)" != "v20" ]; then
  curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
  sudo apt-get install -y nodejs
fi
if ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
  sudo apt-get update -y && sudo apt-get install -y caddy
fi

paso "4/8 Llave de despliegue (solo lectura) para GitHub"
mkdir -p ~/.ssh && chmod 700 ~/.ssh
if [ ! -f ~/.ssh/jarvis_deploy ]; then
  ssh-keygen -t ed25519 -N "" -C "jarvis-servidor-deploy" -f ~/.ssh/jarvis_deploy
fi
grep -q "jarvis_deploy" ~/.ssh/config 2>/dev/null || cat >> ~/.ssh/config <<EOF
Host github.com
  IdentityFile ~/.ssh/jarvis_deploy
  IdentitiesOnly yes
EOF
chmod 600 ~/.ssh/config
ssh-keyscan -t ed25519 github.com >> ~/.ssh/known_hosts 2>/dev/null
echo
echo "👉 Copie esta llave PÚBLICA y agréguela en GitHub: su repo → Settings → Deploy keys → Add deploy key"
echo "   Título: jarvis-servidor   ·   NO marque «Allow write access»"
echo
cat ~/.ssh/jarvis_deploy.pub
echo
read -rp "Presione Enter cuando la haya agregado… "
until { ssh -T git@github.com 2>&1 || true; } | grep -q "successfully authenticated"; do
  read -rp "GitHub aún no acepta la llave. Revise y presione Enter para reintentar… "
done

paso "5/8 Código y entorno de Python"
sudo mkdir -p /opt/jarvis /var/www/jarvis /etc/jarvis
sudo chown -R ubuntu:ubuntu /opt/jarvis /var/www/jarvis
[ -d "$APP/.git" ] || git clone "$REPO" "$APP"
cd "$APP"
python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -r deploy/requirements-servidor.txt

paso "6/8 Configuración (.env)"
touch .env && chmod 600 .env
agregar() { grep -q "^$1=" .env || echo "$1=$2" >> .env; }
agregar JARVIS_ROL servidor
agregar JARVIS_SECRETO "$(python3 -c 'import secrets;print(secrets.token_hex(32))')"
agregar AGENTE_TOKEN "$(python3 -c 'import secrets;print(secrets.token_urlsafe(40))')"
agregar JARVIS_API_URL http://127.0.0.1:8000
if ! grep -q "^JARVIS_CLAVE_HASH=" .env; then
  echo "Ahora la clave con la que entrará a Jarvis desde el celular y el PC:"
  "$VENV/bin/python" -m backend.services.seguridad clave | grep "^JARVIS_CLAVE_HASH=" >> .env
fi
mkdir -p credentials backend/data

paso "7/8 Servicios"
sed "s/{DOMINIO}/$DOMINIO/" deploy/Caddyfile | sudo tee /etc/caddy/Caddyfile >/dev/null
sudo mkdir -p /var/log/caddy && sudo chown caddy:caddy /var/log/caddy
for u in jarvis.service jarvis-actualizar.service jarvis-actualizar.timer jarvis-respaldo.service \
         jarvis-respaldo.timer duckdns.service duckdns.timer; do
  sudo cp "deploy/$u" /etc/systemd/system/
done
if [ ! -f /etc/jarvis/duckdns.env ]; then
  read -rsp "Token de DuckDNS (no se mostrará): " TK; echo
  printf 'DUCKDNS_DOMINIO=%s\nDUCKDNS_TOKEN=%s\n' "${DOMINIO%%.duckdns.org}" "$TK" | sudo tee /etc/jarvis/duckdns.env >/dev/null
  sudo chmod 600 /etc/jarvis/duckdns.env
fi
sudo systemctl daemon-reload
sudo systemctl enable --now duckdns.timer jarvis-respaldo.timer
sudo systemctl enable jarvis
sudo systemctl reload caddy || sudo systemctl restart caddy

paso "8/8 Primer despliegue (build de la app; tarda unos minutos)"
bash deploy/desplegar.sh --forzar || true
sudo systemctl enable --now jarvis-actualizar.timer

echo
echo "✅ Listo. Falta (le guío en el chat):"
echo "   • Copiar su .env del PC (claves de Anthropic, Telegram, Fish, finanzas…) a $APP/.env"
echo "   • Copiar credentials/google_token.json y la base de datos (migración)"
echo "   • Este es el AGENTE_TOKEN para el .env del PC:"
grep "^AGENTE_TOKEN=" .env
echo "   App: https://$DOMINIO   ·   Salud: https://$DOMINIO/api/salud"
