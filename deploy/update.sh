#!/usr/bin/env bash
# Deploy a new version: in your clone run  git pull  then  sudo bash deploy/update.sh
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
systemctl stop sdgsystem          # stop first so the database backup is consistent
cp /opt/sdgsystem/data/sdgsystem.db "/opt/sdgsystem/data/sdgsystem.db.bak-$(date +%Y%m%d-%H%M%S)" 2>/dev/null || true
rm -rf /opt/sdgsystem/app/sdgsystem /opt/sdgsystem/app/docs
cp -r "$SRC"/sdgsystem "$SRC"/docs "$SRC"/requirements.txt /opt/sdgsystem/app/
/opt/sdgsystem/venv/bin/pip install -q -r /opt/sdgsystem/app/requirements.txt
chown -R sdgsystem:sdgsystem /opt/sdgsystem
systemctl start sdgsystem
echo "Updated. Running games resume where they left off (the database was backed up first)."
