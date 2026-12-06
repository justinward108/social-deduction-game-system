"""Shared Discord plumbing for both games.

* One game ("table") per channel.
* Every button/select has a custom_id of the form  prefix:channel:gameid:action:arg
  and is handled through discord.py DynamicItems, so buttons keep working after
  the bot restarts.
* Table state is pickled to disk after every change and reloaded at startup.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import pickle
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

import discord

log = logging.getLogger("hrbots")

ROOT = Path(__file__).resolve().parent.parent
THEME_DIR = ROOT / "themes"
DATA_DIR = Path(os.environ.get("HRBOTS_DATA", ROOT / "data"))

MIN_PLAYERS = 5
MAX_PLAYERS = 10


# ---------------------------------------------------------------- themes
def load_themes(game: str) -> dict[str, dict]:
    out = {}
    for path in sorted((THEME_DIR / game).glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            out[path.stem] = data
        except Exception:  # noqa: BLE001
            log.exception("Bad theme file %s", path)
    if not out:
        raise RuntimeError(f"No themes found in {THEME_DIR / game}")
    return out


# ---------------------------------------------------------------- tables
@dataclass
class Table:
    channel_id: int
    guild_id: int
    host_id: int
    theme: str
    game_id: str = field(default_factory=lambda: secrets.token_hex(3))
    lobby: list[int] = field(default_factory=list)     # player ids in join order
    names: dict[int, str] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    game: Any = None                                   # engine object once started
    msgs: dict[str, int] = field(default_factory=dict)  # named message ids we edit later
    created: float = field(default_factory=time.time)

    @property
    def started(self) -> bool:
        return self.game is not None

    def name(self, pid: Optional[int]) -> str:
        if pid is None:
            return "—"
        return self.names.get(pid, f"Player {pid}")


class TableStore:
    def __init__(self, game_key: str):
        self.dir = DATA_DIR / game_key
        self.dir.mkdir(parents=True, exist_ok=True)
        self.tables: dict[int, Table] = {}
        self.locks: dict[int, asyncio.Lock] = {}
        for path in self.dir.glob("*.pkl"):
            try:
                with path.open("rb") as fh:
                    t: Table = pickle.load(fh)
                self.tables[t.channel_id] = t
            except Exception:  # noqa: BLE001
                log.exception("Could not load %s", path)

    def lock(self, channel_id: int) -> asyncio.Lock:
        return self.locks.setdefault(channel_id, asyncio.Lock())

    def get(self, channel_id: int) -> Optional[Table]:
        return self.tables.get(channel_id)

    def save(self, table: Table):
        self.tables[table.channel_id] = table
        tmp = self.dir / f"{table.channel_id}.tmp"
        with tmp.open("wb") as fh:
            pickle.dump(table, fh)
        tmp.replace(self.dir / f"{table.channel_id}.pkl")

    def delete(self, channel_id: int):
        self.tables.pop(channel_id, None)
        (self.dir / f"{channel_id}.pkl").unlink(missing_ok=True)


# ---------------------------------------------------------- components
Handler = Callable[[discord.Interaction, int, str, str, str, list[str]], Awaitable[None]]


def make_dynamic_items(prefix: str, get_handler: Callable[[], Handler]):
    """Create persistent Button and Select classes routed to one handler."""
    pattern = rf"{prefix}:(?P<ch>\d+):(?P<gid>[0-9a-f]+):(?P<act>[a-z_]+):(?P<arg>[\w-]*)"

    class DynButton(discord.ui.DynamicItem[discord.ui.Button], template=pattern + "$"):
        def __init__(self, item: discord.ui.Button, ch: int, gid: str, act: str, arg: str):
            super().__init__(item)
            self.ch, self.gid, self.act, self.arg = ch, gid, act, arg

        @classmethod
        async def from_custom_id(cls, interaction, item, match: re.Match):
            return cls(item, int(match["ch"]), match["gid"], match["act"], match["arg"])

        async def callback(self, interaction: discord.Interaction):
            await get_handler()(interaction, self.ch, self.gid, self.act, self.arg, [])

    class DynSelect(discord.ui.DynamicItem[discord.ui.Select], template=pattern + ":sel$"):
        def __init__(self, item: discord.ui.Select, ch: int, gid: str, act: str, arg: str):
            super().__init__(item)
            self.ch, self.gid, self.act, self.arg = ch, gid, act, arg

        @classmethod
        async def from_custom_id(cls, interaction, item, match: re.Match):
            return cls(item, int(match["ch"]), match["gid"], match["act"], match["arg"])

        async def callback(self, interaction: discord.Interaction):
            values = list((interaction.data or {}).get("values", []))
            await get_handler()(interaction, self.ch, self.gid, self.act, self.arg, values)

    return DynButton, DynSelect


class Components:
    """Builds views whose items carry routed custom_ids."""

    def __init__(self, prefix: str):
        self.prefix = prefix

    def cid(self, table: Table, action: str, arg: str = "") -> str:
        return f"{self.prefix}:{table.channel_id}:{table.game_id}:{action}:{arg}"

    def button(self, table: Table, label: str, action: str, arg: str = "",
               style=discord.ButtonStyle.secondary, emoji: Optional[str] = None,
               disabled: bool = False) -> discord.ui.Button:
        return discord.ui.Button(label=label[:80], style=style, emoji=emoji, disabled=disabled,
                                 custom_id=self.cid(table, action, arg))

    def select(self, table: Table, action: str, options: list[tuple[str, str]],
               placeholder: str, min_values: int = 1, max_values: int = 1,
               arg: str = "") -> discord.ui.Select:
        opts = [discord.SelectOption(label=label[:100], value=value) for label, value in options]
        return discord.ui.Select(custom_id=self.cid(table, action, arg) + ":sel",
                                 placeholder=placeholder[:150], options=opts[:25],
                                 min_values=min_values, max_values=min(max_values, len(opts)))

    @staticmethod
    def view(*items: discord.ui.Item) -> discord.ui.View:
        # Clicks are routed by the DynamicItems above, not by this View object, so it can
        # expire almost immediately. That keeps discord.py from holding every prompt's View in
        # memory forever. Expiring doesn't remove or disable the buttons in Discord.
        v = discord.ui.View(timeout=1)
        for it in items:
            v.add_item(it)
        return v


# --------------------------------------------------------------- helpers
async def reply_ephemeral(interaction: discord.Interaction, content: str = None, **kw):
    if interaction.response.is_done():
        await interaction.followup.send(content, ephemeral=True, **kw)
    else:
        await interaction.response.send_message(content, ephemeral=True, **kw)


def mention(pid: int) -> str:
    return f"<@{pid}>"


def is_moderator(interaction: discord.Interaction, table: Table) -> bool:
    if interaction.user.id == table.host_id:
        return True
    perms = getattr(interaction.user, "guild_permissions", None)
    return bool(perms and (perms.manage_guild or perms.manage_channels))


def lobby_embed(table: Table, title: str, description: str, extra: str = "") -> discord.Embed:
    e = discord.Embed(title=title, description=description, color=0x5865F2)
    players = "\n".join(f"{i + 1}. {table.name(p)}" for i, p in enumerate(table.lobby)) or "_nobody yet_"
    e.add_field(name=f"Players ({len(table.lobby)}/{MAX_PLAYERS})", value=players, inline=False)
    if extra:
        e.add_field(name="Setup", value=extra, inline=False)
    e.set_footer(text=f"Host: {table.name(table.host_id)} · needs {MIN_PLAYERS}-{MAX_PLAYERS} players")
    return e
