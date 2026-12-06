"""Shared plumbing for both games: themes, the saved game record, routed buttons, helpers.

* Every button/select has a custom_id  prefix:channel:gameid:action:arg  and is handled
  through discord.py DynamicItems, so buttons keep working after a restart.
* A game ("table") is saved to SQLite as JSON after every change (see store.py).
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

import discord

from .errors import GameError  # noqa: F401  (re-exported)

log = logging.getLogger("hrbots")

ROOT = Path(__file__).resolve().parent.parent
THEME_DIR = ROOT / "themes"

MIN_PLAYERS = 5
MAX_PLAYERS = 10
MAJORITY, HIDDEN = "majority", "hidden"   # the two teams, in neutral words


# ---------------------------------------------------------------- themes
def load_themes(game: str) -> dict[str, dict]:
    out = {}
    for path in sorted((THEME_DIR / game).glob("*.json")):
        try:
            out[path.stem] = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            log.exception("Bad theme file %s", path)
    if not out:
        raise RuntimeError(f"No themes found in {THEME_DIR / game}")
    return out


# ---------------------------------------------------------------- settings
DEFAULT_SETTINGS: dict[str, Any] = {
    "timing": "live",        # "live" (no deadlines) or "deadline" (every step has one)
    "step_hours": 24.0,      # default deadline length for each step
    "clock": "",             # move default deadlines to a clock time, e.g. "20:00"
    "reminders": "6,1",      # reminder hours before a deadline
    "on_timeout": "auto",    # "auto" = apply the default action; "host" = tell the host and wait
    "team_chat": True,       # private chat for the hidden team (minus whoever lacks the knowledge)
    "dead_chat": True,       # chat for eliminated players (only games where players die)
    "player_rooms": False,   # a private player–host room per player
    "dm_private": True,      # DM copies of roles and private results
    "text_votes": True,      # typed votes in the game channel (needs TEXT_VOTES=true on the bot)
}

SETTING_HELP = {
    "timing": "live or deadline",
    "step_hours": "default hours per step",
    "clock": "move deadlines to this clock time (e.g. 20:00), blank for none",
    "reminders": "hours before a deadline, comma separated",
    "on_timeout": "auto (default action) or host (wait for the host)",
    "team_chat": "private hidden-team chat",
    "dead_chat": "chat for eliminated players",
    "player_rooms": "a private room per player",
    "dm_private": "DM copies of roles and results",
    "text_votes": "typed votes in the channel",
}


# ---------------------------------------------------------------- the saved game record
@dataclass
class Table:
    kind: str
    guild_id: int
    channel_id: int
    host_id: int
    theme: str
    id: str = field(default_factory=lambda: secrets.token_hex(4))
    cohosts: list[int] = field(default_factory=list)
    former_hosts: list[int] = field(default_factory=list)
    assistants: list[dict] = field(default_factory=list)   # {user_id, scope, target}
    lobby: list[int] = field(default_factory=list)
    names: dict[int, str] = field(default_factory=dict)
    subs: list[int] = field(default_factory=list)
    max_players: Optional[int] = None
    needs_replacement: list[int] = field(default_factory=list)
    team_history: dict[int, list[str]] = field(default_factory=dict)  # user -> teams held
    ever_played: list[int] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_SETTINGS))
    options: dict[str, Any] = field(default_factory=dict)  # game-specific setup
    game: Any = None
    msgs: dict[str, int] = field(default_factory=dict)
    channels: dict[str, int] = field(default_factory=dict)
    role_ids: dict[str, int] = field(default_factory=dict)
    channel_snapshot: Optional[list] = None
    host_room_secret: bool = False
    deadline: Optional[float] = None
    deadline_step: Optional[list] = None
    reminders_sent: list = field(default_factory=list)
    vote_log: list[dict] = field(default_factory=list)
    claims: dict[str, Any] = field(default_factory=dict)   # game-specific claim records
    claim_log: list[dict] = field(default_factory=list)
    created: float = field(default_factory=time.time)
    ended: Optional[float] = None
    result: Optional[str] = None
    active: bool = True

    # ------------------------------------------------------------ helpers
    @property
    def started(self) -> bool:
        return self.game is not None

    def name(self, pid: Optional[int]) -> str:
        if pid is None:
            return "—"
        return self.names.get(pid, f"Player {pid}")

    def host_ids(self) -> set[int]:
        return {self.host_id, *self.cohosts}

    def is_host(self, uid: int) -> bool:
        return uid in self.host_ids()

    def setting(self, key: str):
        return self.settings.get(key, DEFAULT_SETTINGS[key])

    def in_game(self, uid: int) -> bool:
        return bool(self.game is not None and uid in self.game.roles)

    def hosts_play(self) -> bool:
        """True if any host or GM-scope assistant is (or was) a player in this game."""
        people = self.host_ids() | {a["user_id"] for a in self.assistants if a["scope"] == "gm"}
        played = set(self.ever_played) | set(self.lobby)
        return bool(people & played)

    # ------------------------------------------------------------ JSON
    def to_dict(self) -> dict:
        d = {k: getattr(self, k) for k in self.__dataclass_fields__ if k != "game"}
        d["game"] = self.game.to_dict() if self.game is not None else None
        return json.loads(json.dumps(d))  # normalise int keys to strings

    @classmethod
    def from_dict(cls, d: dict, engine_cls) -> "Table":
        d = dict(d)
        game = d.pop("game")
        t = cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})
        t.names = {int(k): v for k, v in t.names.items()}
        t.team_history = {int(k): v for k, v in t.team_history.items()}
        t.settings = {**DEFAULT_SETTINGS, **t.settings}
        t.game = engine_cls.from_dict(game) if game else None
        return t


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
        return f"{self.prefix}:{table.channel_id}:{table.id}:{action}:{arg}"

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
        # expire almost immediately. That keeps discord.py from holding every prompt's View
        # in memory forever. Expiring doesn't remove or disable the buttons in Discord.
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


def chunks(text: str, limit: int = 1900) -> list[str]:
    """Split long text on line breaks into Discord-sized parts (from The Modfather)."""
    out, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            out.append(cur + line[:limit])
            cur, line = "", line[limit:]
        if len(cur) + len(line) + 1 > limit:
            out.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        out.append(cur)
    return out or [""]


def cap(s: str) -> str:
    """Capitalise the first letter only ("the Hunter" -> "The Hunter")."""
    return s[:1].upper() + s[1:]
