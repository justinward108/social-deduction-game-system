#!/usr/bin/env bash
# One-time setup on an Ubuntu 22.04/24.04 Linode. Run as root from your clone of the repo:
#   sudo bash deploy/install.sh
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"

apt-get update
apt-get install -y python3 python3-venv

id hrbots >/dev/null 2>&1 || useradd --system --home /opt/hrbots --shell /usr/sbin/nologin hrbots
mkdir -p /opt/hrbots/app /opt/hrbots/data
cp -r "$SRC"/hrbots "$SRC"/themes "$SRC"/requirements.txt /opt/hrbots/app/
[ -f /opt/hrbots/app/.env ] || cp "$SRC"/.env.example /opt/hrbots/app/.env
python3 -m venv /opt/hrbots/venv
/opt/hrbots/venv/bin/pip install -q -r /opt/hrbots/app/requirements.txt
chown -R hrbots:hrbots /opt/hrbots
chmod 600 /opt/hrbots/app/.env

cp "$SRC"/deploy/hrbots.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable hrbots

echo
echo "Installed. Next:"
echo "  1. sudo nano /opt/hrbots/app/.env   (paste DISCORD_TOKEN; set DEFAULT_TIMEZONE)"
echo "  2. sudo systemctl start hrbots && sudo journalctl -u hrbots -f"
