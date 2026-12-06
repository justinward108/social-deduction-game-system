"""Settings from environment variables (loaded from .env if present). Same layout as The Modfather."""
from __future__ import annotations

import os
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(Path(os.environ.get("HRBOTS_ENV", ".env")))

DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN", "")
DB_PATH = os.environ.get("DB_PATH", "hrbots.db")
# Optional: a server id to sync slash commands to instantly while testing.
DEV_GUILD_ID = int(os.environ["DEV_GUILD_ID"]) if os.environ.get("DEV_GUILD_ID") else None
# Typed votes ("Aye", "Nay", "Approve"…) need the privileged Message Content intent.
TEXT_VOTES = os.environ.get("TEXT_VOTES", "false").lower() in ("1", "true", "yes")
# Timezone used to read hosts' deadline times until a server sets its own with /config.
DEFAULT_TIMEZONE = os.environ.get("DEFAULT_TIMEZONE", "UTC")
# Members intent: needed to notice when a player leaves the server. Privileged; on by default
# because replacement requests depend on it. Set MEMBERS_INTENT=false if you can't enable it.
MEMBERS_INTENT = os.environ.get("MEMBERS_INTENT", "true").lower() in ("1", "true", "yes")
# Where the player/host guides live (linked from /help and /learn). The repo is private by
# default, so point this somewhere players can read once you publish the guides.
DOCS_URL = os.environ.get("DOCS_URL",
                          "https://github.com/justinward108/remade-social-deduction/blob/main/docs").rstrip("/")
PLAYER_GUIDE = f"{DOCS_URL}/PLAYER_GUIDE.md"
HOST_GUIDE = f"{DOCS_URL}/HOST_GUIDE.md"
