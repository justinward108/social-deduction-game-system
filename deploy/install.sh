#!/usr/bin/env bash
# One-time setup of the Social Deduction Game System (sdgsystem) on an Ubuntu/Debian Linode.
# Run from your clone of the repo:
#   sudo bash deploy/install.sh
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"

apt-get update
apt-get install -y python3 python3-venv

# The bot runs as its own system user with no password and no login shell:
# nobody can log in as it, and it can only write to /opt/sdgsystem/data.
id sdgsystem >/dev/null 2>&1 || useradd --system --user-group --home-dir /opt/sdgsystem --no-create-home \
    --shell /usr/sbin/nologin --comment "Social Deduction Game System" sdgsystem
mkdir -p /opt/sdgsystem/app /opt/sdgsystem/data
cp -r "$SRC"/sdgsystem "$SRC"/docs "$SRC"/requirements.txt /opt/sdgsystem/app/
[ -f /opt/sdgsystem/app/.env ] || cp "$SRC"/.env.example /opt/sdgsystem/app/.env
python3 -m venv /opt/sdgsystem/venv
/opt/sdgsystem/venv/bin/pip install -q -r /opt/sdgsystem/app/requirements.txt
chown -R sdgsystem:sdgsystem /opt/sdgsystem
chmod 600 /opt/sdgsystem/app/.env

cp "$SRC"/deploy/sdgsystem.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable sdgsystem

echo
echo "Installed. Next:"
echo "  1. sudo nano /opt/sdgsystem/app/.env   (paste DISCORD_TOKEN; set DEFAULT_TIMEZONE)"
echo "  2. sudo systemctl start sdgsystem && sudo journalctl -u sdgsystem -f"
