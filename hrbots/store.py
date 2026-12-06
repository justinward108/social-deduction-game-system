"""SQLite persistence for games, per-server settings and private notebooks.

Adapted from The Modfather's store: games are JSON documents, finished games are kept
(inactive) so notebooks and post-game stats still work.
"""
from __future__ import annotations

import json
import time

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    active INTEGER NOT NULL,
    data TEXT NOT NULL,
    updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS games_active ON games (active);
CREATE TABLE IF NOT EXISTS guild_config (
    guild_id INTEGER PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS player_notes (
    guild_id INTEGER NOT NULL,
    game_id TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    game_name TEXT NOT NULL,
    text TEXT NOT NULL,
    revision INTEGER NOT NULL,
    updated REAL NOT NULL,
    PRIMARY KEY (guild_id, game_id, user_id)
);
"""

DEFAULT_CONFIG = {"admin_role_id": None, "host_role_id": None, "timezone": None}
NOTE_LIMIT = 4000


class Store:
    def __init__(self, path: str):
        self.path = path
        self.db: aiosqlite.Connection | None = None

    async def open(self) -> None:
        self.db = await aiosqlite.connect(self.path)
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript(SCHEMA)
        await self.db.commit()

    async def close(self) -> None:
        if self.db:
            await self.db.close()

    # games
    async def save_game(self, data: dict, active: bool) -> None:
        await self.db.execute(
            "INSERT INTO games (id, kind, guild_id, channel_id, active, data, updated) "
            "VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET active=excluded.active, "
            "data=excluded.data, updated=excluded.updated",
            (data["id"], data["kind"], data["guild_id"], data["channel_id"], int(active),
             json.dumps(data), time.time()))
        await self.db.commit()

    async def active_games(self, kind: str) -> list[dict]:
        cur = await self.db.execute("SELECT data FROM games WHERE active=1 AND kind=?", (kind,))
        return [json.loads(r["data"]) for r in await cur.fetchall()]

    async def get_game(self, guild_id: int, game_id: str) -> dict | None:
        cur = await self.db.execute("SELECT data FROM games WHERE guild_id=? AND id=?",
                                    (guild_id, game_id))
        row = await cur.fetchone()
        return json.loads(row["data"]) if row else None

    async def last_game_in_channel(self, kind: str, channel_id: int) -> dict | None:
        cur = await self.db.execute(
            "SELECT data FROM games WHERE kind=? AND channel_id=? ORDER BY updated DESC LIMIT 1",
            (kind, channel_id))
        row = await cur.fetchone()
        return json.loads(row["data"]) if row else None

    async def games_for_user(self, guild_id: int, user_id: int, limit: int = 25) -> list[dict]:
        cur = await self.db.execute(
            "SELECT data FROM games WHERE guild_id=? ORDER BY updated DESC LIMIT 200", (guild_id,))
        out = []
        for r in await cur.fetchall():
            d = json.loads(r["data"])
            if user_id in d.get("ever_played", []):
                out.append(d)
            if len(out) >= limit:
                break
        return out

    # private notebooks (same rules as The Modfather: one per user per game, 4,000 chars,
    # stale edits rejected instead of overwriting)
    async def get_note(self, guild_id: int, game_id: str, user_id: int) -> dict | None:
        cur = await self.db.execute(
            "SELECT * FROM player_notes WHERE guild_id=? AND game_id=? AND user_id=?",
            (guild_id, game_id, user_id))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def latest_note(self, guild_id: int, user_id: int) -> dict | None:
        cur = await self.db.execute(
            "SELECT * FROM player_notes WHERE guild_id=? AND user_id=? ORDER BY updated DESC LIMIT 1",
            (guild_id, user_id))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def save_note(self, guild_id: int, game_id: str, user_id: int, game_name: str,
                        text: str, expected_revision: int) -> bool:
        if not isinstance(text, str) or len(text) > NOTE_LIMIT:
            raise ValueError(f"Notes must be text of at most {NOTE_LIMIT} characters")
        if expected_revision == 0:
            cur = await self.db.execute(
                "INSERT OR IGNORE INTO player_notes VALUES (?,?,?,?,?,1,?)",
                (guild_id, game_id, user_id, game_name, text, time.time()))
        else:
            cur = await self.db.execute(
                "UPDATE player_notes SET text=?, game_name=?, revision=revision+1, updated=? "
                "WHERE guild_id=? AND game_id=? AND user_id=? AND revision=?",
                (text, game_name, time.time(), guild_id, game_id, user_id, expected_revision))
        await self.db.commit()
        return cur.rowcount == 1

    # server settings
    async def get_config(self, guild_id: int) -> dict:
        cur = await self.db.execute("SELECT data FROM guild_config WHERE guild_id=?", (guild_id,))
        row = await cur.fetchone()
        return {**DEFAULT_CONFIG, **(json.loads(row["data"]) if row else {})}

    async def set_config(self, guild_id: int, cfg: dict) -> None:
        await self.db.execute(
            "INSERT INTO guild_config (guild_id, data) VALUES (?,?) "
            "ON CONFLICT(guild_id) DO UPDATE SET data=excluded.data", (guild_id, json.dumps(cfg)))
        await self.db.commit()
