#!/usr/bin/env bash
# Deploy a new version: in your clone run  git pull  then  sudo bash deploy/update.sh
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
cp /opt/hrbots/data/hrbots.db "/opt/hrbots/data/hrbots.db.bak-$(date +%Y%m%d-%H%M%S)" 2>/dev/null || true
rm -rf /opt/hrbots/app/hrbots /opt/hrbots/app/themes
cp -r "$SRC"/hrbots "$SRC"/themes "$SRC"/requirements.txt /opt/hrbots/app/
/opt/hrbots/venv/bin/pip install -q -r /opt/hrbots/app/requirements.txt
chown -R hrbots:hrbots /opt/hrbots
systemctl restart hrbots
echo "Updated. Running games resume where they left off (the database was backed up first)."
