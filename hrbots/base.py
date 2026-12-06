"""Everything both games share, modelled on The Modfather.

A game cog subclasses BaseGameCog and fills in the game-specific hooks (prompts,
narration, buttons, claims, stats). This module provides:

signups (post with Join / Leave / Sub list, recovery, max players, host add/remove) ·
substitutes, quitting and automatic replacement requests · replacements with the re-entry
rule · co-hosts, host transfer and scoped assistants · game channels (host room, hidden-team
chat, dead chat, player rooms) · DM copies of private information · muting eliminated players
with the original permissions restored afterwards · pins · per-game timing with deadlines,
reminders and default actions · typed votes · vote history · announcements ·
cancel / end / cleanup · slash commands under one group per game.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from . import config, timeparse
from .core import (DEFAULT_SETTINGS, HIDDEN, MAJORITY, MAX_PLAYERS, MIN_PLAYERS, SETTING_HELP,
                   Components, GameError, Table, chunks, load_themes, make_dynamic_items, mention,
                   reply_ephemeral)

log = logging.getLogger("hrbots")
NO_MENTIONS = discord.AllowedMentions.none()


class Guard:
    """`async with Guard(inter):` turns errors into a private reply instead of a failed command."""

    def __init__(self, inter: discord.Interaction):
        self.inter = inter

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if exc is None:
            return False
        if isinstance(exc, GameError):
            msg = f"⚠️ {exc}"
        elif isinstance(exc, timeparse.TimeError):
            msg = f"⚠️ {exc}"
        elif isinstance(exc, discord.Forbidden):
            msg = "⚠️ I don't have permission to do that here. Check my role's permissions."
        elif isinstance(exc, discord.HTTPException):
            log.exception("Discord error", exc_info=exc)
            msg = "⚠️ Discord hiccupped. Try again."
        else:
            log.exception("Command failed", exc_info=exc)
            msg = f"⚠️ Something went wrong ({type(exc).__name__}). It was logged."
        try:
            await reply_ephemeral(self.inter, msg)
        except discord.HTTPException:
            pass
        return True


class BaseGameCog(commands.Cog):
    # ---- set by each game
    GAME_KEY = ""          # storage / theme folder name
    PREFIX = ""            # button custom_id prefix
    COMMAND_GROUP = ""     # slash command group
    DEFAULT_THEME = ""
    ICON = "🎲"
    ENGINE = None          # engine class with to_dict / from_dict / timeout
    HAS_DEATHS = False     # players can be eliminated (dead chat, muting)
    GAME_DESCRIPTION = ""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.themes = load_themes(self.GAME_KEY)
        self.ui = Components(self.PREFIX)
        self.tables: dict[str, Table] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self.pin_warned: set[str] = set()
        self.scheduler: Optional[asyncio.Task] = None
        btn, sel = make_dynamic_items(self.PREFIX, lambda: self.on_component)
        bot.add_dynamic_items(btn, sel)
        self.group = self.build_commands()

    # ================================================================ lifecycle
    @property
    def store(self):
        return self.bot.store

    async def cog_load(self):
        for d in await self.store.active_games(self.GAME_KEY):
            try:
                t = Table.from_dict(d, self.ENGINE)
                self.tables[t.id] = t
            except Exception:  # noqa: BLE001
                log.exception("Could not load saved game %s", d.get("id"))
        self.bot.tree.add_command(self.group)
        if getattr(self.bot, "start_schedulers", True):
            self.scheduler = asyncio.create_task(self.run_scheduler())

    async def cog_unload(self):
        self.bot.tree.remove_command(self.group.name)
        if self.scheduler:
            self.scheduler.cancel()

    def lock(self, table: Table) -> asyncio.Lock:
        return self._locks.setdefault(table.id, asyncio.Lock())

    async def save(self, table: Table):
        await self.store.save_game(table.to_dict(), table.active)

    def table_in_channel(self, channel_id: int) -> Optional[Table]:
        for t in self.tables.values():
            if t.channel_id == channel_id and t.active:
                return t
        return None

    def table_for(self, inter: discord.Interaction) -> Table:
        t = self.table_in_channel(inter.channel_id)
        if t is None:
            raise GameError(f"There's no {self.GAME_DESCRIPTION} game in this channel. "
                            f"Start one with `/{self.COMMAND_GROUP} new`.")
        return t

    def running(self, inter: discord.Interaction, need_player: bool = False) -> Table:
        t = self.table_for(inter)
        if not t.started:
            raise GameError("The game hasn't started yet.")
        if need_player and not t.in_game(inter.user.id):
            raise GameError("You're not playing in this game.")
        return t

    def T(self, table: Table) -> dict:
        return self.themes.get(table.theme) or self.themes[self.DEFAULT_THEME]

    # ================================================================ permissions
    async def cfg(self, guild_id: int) -> dict:
        return await self.store.get_config(guild_id)

    async def tz(self, table: Table) -> str:
        return (await self.cfg(table.guild_id)).get("timezone") or config.DEFAULT_TIMEZONE

    async def is_admin(self, member) -> bool:
        perms = getattr(member, "guild_permissions", None)
        if perms and (perms.manage_guild or perms.administrator):
            return True
        guild = getattr(member, "guild", None)
        if guild is None:
            return False
        rid = (await self.cfg(guild.id)).get("admin_role_id")
        return bool(rid and any(r.id == rid for r in getattr(member, "roles", [])))

    async def can_host(self, member) -> bool:
        """Admins and the host role can open games. With no host role set, anyone can."""
        if await self.is_admin(member):
            return True
        guild = getattr(member, "guild", None)
        rid = (await self.cfg(guild.id)).get("host_role_id") if guild else None
        if not rid:
            return True
        return any(r.id == rid for r in getattr(member, "roles", []))

    async def require_host(self, inter: discord.Interaction, table: Table):
        uid = inter.user.id
        if table.is_host(uid):
            return
        if table.in_game(uid) or uid in table.lobby:
            raise GameError("Only the game's host or co-hosts can do that.")
        if any(a["user_id"] == uid for a in table.assistants):
            raise GameError("Assistants don't have host controls.")
        if await self.is_admin(inter.user):
            return
        raise GameError("Only the host, a co-host, or a server admin can do that.")

    # ================================================================ posting
    def guild(self, table: Table):
        return self.bot.get_guild(table.guild_id)

    def member(self, table: Table, uid: int):
        g = self.guild(table)
        return g.get_member(uid) if g else None

    def channel(self, table: Table, key: str = "game"):
        cid = table.channel_id if key == "game" else table.channels.get(key)
        return self.bot.get_channel(cid) if cid else None

    async def game_channel(self, table: Table):
        ch = self.channel(table)
        if ch is None:
            ch = await self.bot.fetch_channel(table.channel_id)
        return ch

    async def pin(self, table: Table, message):
        try:
            await message.pin(reason="Game announcement")
        except (discord.HTTPException, AttributeError) as error:
            log.warning("Pin failed for %s: %s", table.id, error)
            if table.id not in self.pin_warned:
                self.pin_warned.add(table.id)
                await self.tell_host(table, "⚠️ A game message was posted but couldn't be pinned. "
                                     "Check the bot's Pin Messages permission and the channel's pin "
                                     "limit. Existing pins are never removed automatically.")

    async def post(self, table: Table, text: str = "", key: str = "game", *, pin: bool = False,
                   **kw):
        """Send to a game channel, splitting long text. Returns the last message sent."""
        ch = await self.game_channel(table) if key == "game" else self.channel(table, key)
        if ch is None:
            return None
        parts = chunks(text) if text else [None]
        last = None
        for i, part in enumerate(parts):
            extra = kw if i == len(parts) - 1 else {}
            try:
                last = await ch.send(part, **extra)
            except discord.HTTPException as e:
                log.warning("post failed in %s/%s: %s", table.id, key, e)
                continue
            if pin:
                await self.pin(table, last)
        return last

    async def tell_host(self, table: Table, text: str, secret: bool = False, **kw):
        """Private host information: the host room, or DMs to the hosts if there isn't one.
        Secret game information is only sent when no host is playing."""
        if secret and table.hosts_play():
            return
        if self.channel(table, "host"):
            await self.post(table, text, "host", **kw)
            return
        for uid in table.host_ids():
            if secret and uid in table.ever_played:
                continue
            await self.dm(uid, text)

    async def dm(self, uid: int, content: str = None, embed=None) -> bool:
        try:
            user = self.bot.get_user(uid) or await self.bot.fetch_user(uid)
            for i, part in enumerate(chunks(content) if content else [None]):
                await user.send(content=part, embed=embed if i == 0 else None)
            return True
        except (discord.HTTPException, AttributeError):
            return False

    async def private(self, table: Table, uid: int, text: str) -> bool:
        """Durable copy of private information: DM (if enabled) and the player's room."""
        delivered = False
        if table.setting("dm_private"):
            delivered = await self.dm(uid, f"**{self.T(table)['title']}** (<#{table.channel_id}>)\n{text}")
        room = self.channel(table, f"player:{uid}")
        if room:
            try:
                await room.send(text)
                delivered = True
            except discord.HTTPException:
                pass
        return delivered

    # ================================================================ hooks for each game
    def make_game(self, table: Table):
        raise NotImplementedError

    def step_key(self, game) -> list:
        raise NotImplementedError

    async def post_prompt(self, table: Table):
        raise NotImplementedError

    async def narrate(self, table: Table, events: list):
        raise NotImplementedError

    async def handle_game_component(self, inter, table, act, arg, values):
        """Return (events, step_before) after an engine action, or None if fully handled."""
        raise NotImplementedError

    def role_text(self, table: Table, uid: int) -> str:
        raise NotImplementedError

    def info_text(self, table: Table, uid: int) -> str:
        raise NotImplementedError

    def private_text(self, table: Table, event) -> str:
        raise NotImplementedError

    def board_embed(self, table: Table, title: Optional[str] = None) -> discord.Embed:
        raise NotImplementedError

    def team_of_seat(self, table: Table, uid: int) -> str:
        raise NotImplementedError

    def team_chat_members(self, table: Table) -> list[int]:
        """Hidden-team players who share knowledge of each other (excludes the unaware one)."""
        raise NotImplementedError

    def team_chat_name(self, table: Table) -> str:
        raise NotImplementedError

    def alive_ids(self, table: Table) -> list[int]:
        return list(table.game.seats)

    def dead_in(self, table: Table, events) -> list[int]:
        return []

    def waiting_on(self, table: Table) -> list[int]:
        """Who the current step is waiting for (for reminders)."""
        raise NotImplementedError

    def step_label(self, table: Table) -> str:
        raise NotImplementedError

    def vote_step_id(self, game) -> str:
        raise NotImplementedError

    def vote_words(self, table: Table) -> tuple[set[str], set[str]]:
        raise NotImplementedError

    def vote_text(self, table: Table) -> str:
        raise NotImplementedError

    def is_voting(self, game) -> bool:
        raise NotImplementedError

    def can_vote(self, game, uid: int) -> bool:
        return uid in game.roles

    def start_text(self, table: Table) -> str:
        raise NotImplementedError

    def overview_text(self, table: Table) -> str:
        """Full secret setup for a host who isn't playing."""
        raise NotImplementedError

    def reveal_lines(self, table: Table) -> str:
        raise NotImplementedError

    def lobby_setup_text(self, table: Table) -> str:
        return ""

    def lobby_extra_items(self, table: Table) -> list:
        return []

    async def lobby_action(self, inter, table, act, arg) -> bool:
        """Game-specific lobby buttons. Return True if handled."""
        return False

    def validate_start(self, table: Table):
        pass

    def rules_text(self, table: Table) -> str:
        raise NotImplementedError

    def add_game_commands(self, group: app_commands.Group, host: app_commands.Group):
        pass

    # ================================================================ deadlines
    def reminder_hours(self, table: Table) -> list[float]:
        out = []
        for x in str(table.setting("reminders") or "").split(","):
            try:
                out.append(float(x))
            except ValueError:
                pass
        return sorted(out, reverse=True)

    def set_deadline(self, table: Table, ts: Optional[float], now: Optional[float] = None):
        now = now or time.time()
        table.deadline = ts
        table.deadline_step = self.step_key(table.game) if (ts and table.game) else None
        table.reminders_sent = [h for h in self.reminder_hours(table) if ts and ts - now <= h * 3600]

    async def set_step_deadline(self, table: Table, now: Optional[float] = None):
        now = now or time.time()
        if table.setting("timing") != "deadline":
            self.set_deadline(table, None, now)
            return
        ts = timeparse.default_deadline(now, float(table.setting("step_hours") or 0),
                                        str(table.setting("clock") or ""), await self.tz(table))
        self.set_deadline(table, ts, now)

    def deadline_line(self, table: Table) -> str:
        if not table.deadline:
            return ""
        return (f"⏰ Due {timeparse.stamp(table.deadline, 'F')} "
                f"({timeparse.stamp(table.deadline, 'R')}).")

    async def run_scheduler(self, every: float = 20):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            try:
                await self.tick()
            except Exception:  # noqa: BLE001
                log.exception("scheduler tick failed")
            await asyncio.sleep(every)

    async def tick(self, now: Optional[float] = None):
        """Reminders and deadlines (checked every ~20s, like The Modfather)."""
        now = now or time.time()
        for table in list(self.tables.values()):
            if not (table.active and table.started and table.deadline):
                continue
            async with self.lock(table):
                if not (table.active and table.started and table.deadline):
                    continue
                if table.deadline_step != self.step_key(table.game):
                    # the step moved on without a new deadline being set
                    await self.set_step_deadline(table, now)
                    await self.save(table)
                    continue
                left = table.deadline - now
                if left > 0:
                    for h in self.reminder_hours(table):
                        if h not in table.reminders_sent and left <= h * 3600:
                            table.reminders_sent.append(h)
                            who = " ".join(mention(u) for u in self.waiting_on(table))
                            await self.post(table, f"⏰ {self.step_label(table)} is due "
                                                   f"{timeparse.stamp(table.deadline, 'R')} "
                                                   f"({timeparse.stamp(table.deadline, 'f')}). {who}")
                            await self.save(table)
                            break
                    continue
                if table.setting("on_timeout") == "auto":
                    await self.apply_timeout(table)
                elif "expired" not in table.reminders_sent:
                    table.reminders_sent.append("expired")
                    await self.post(table, f"⏰ The deadline for {self.step_label(table).lower()} has "
                                           "passed. Waiting on the host.")
                    await self.tell_host(table, f"{' '.join(mention(u) for u in table.host_ids())} "
                                         f"The deadline for {self.step_label(table).lower()} passed. Use "
                                         f"`/{self.COMMAND_GROUP} host skip` to apply the default action, "
                                         f"or `/{self.COMMAND_GROUP} host extend` to give more time.")
                    await self.save(table)

    async def apply_timeout(self, table: Table):
        step_before = self.step_key(table.game)
        events = table.game.timeout()
        await self.apply_events(table, events, step_before)

    # ================================================================ the game loop
    async def apply_events(self, table: Table, events: list, step_before, actor: Optional[int] = None):
        """Everything that happens after an engine action."""
        g = table.game
        for ev in events:
            if getattr(ev, "private_to", None) is not None:
                text = self.private_text(table, ev)
                await self.private(table, ev.private_to, text)
                if not table.hosts_play():
                    await self.tell_host(table, f"🔒 {table.name(ev.private_to)}: {text}", secret=True)
        newly_dead = self.dead_in(table, events)
        await self.save(table)
        await self.narrate(table, events)
        for uid in newly_dead:
            await self.mark_dead(table, uid)
        if g.phase == "over":
            if table.msgs.get("vote"):
                await self.close_vote_message(table)
            await self.finish(table, self.result_text(table))
            return
        if self.step_key(g) != step_before:
            if table.msgs.get("vote") and not self.is_voting(g):
                await self.close_vote_message(table)
                table.msgs.pop("vote", None)
            await self.set_step_deadline(table)
            await self.post_prompt(table)
        await self.save(table)

    def result_text(self, table: Table) -> str:
        return f"{table.game.winner} ({table.game.win_reason})"

    async def record_vote(self, table: Table, uid: int, yes: bool):
        g = table.game
        if not self.is_voting(g):
            raise GameError("There's no vote open right now.")
        if not self.can_vote(g, uid):
            raise GameError("You can't vote in this game.")
        step_before = self.step_key(g)
        step_id = self.vote_step_id(g)
        changed = uid in g.votes
        events = g.vote(uid, yes)
        table.vote_log.append({"step": step_id, "voter": uid, "yes": yes, "changed": changed,
                               "t": time.time()})
        return events, step_before

    async def refresh_vote_message(self, table: Table):
        mid = table.msgs.get("vote")
        if not mid:
            return
        try:
            ch = await self.game_channel(table)
            msg = await ch.fetch_message(mid)
            await msg.edit(content=self.vote_text(table))
        except (discord.HTTPException, StopIteration, AttributeError):
            pass

    # ================================================================ component routing
    async def on_component(self, inter: discord.Interaction, ch_id: int, gid: str, act: str,
                           arg: str, values: list[str]):
        table = self.tables.get(gid)
        if table is None or table.channel_id != ch_id or not table.active:
            return await reply_ephemeral(inter, "That button belongs to a game that's over.")
        async with Guard(inter):
            async with self.lock(table):
                if act in ("join", "leave", "sub", "start", "cancel"):
                    await self.signup_button(inter, table, act)
                    return
                if not table.started and await self.lobby_action(inter, table, act, arg):
                    return
                if not table.started:
                    raise GameError("The game hasn't started.")
                if act == "role":
                    if not table.in_game(inter.user.id):
                        raise GameError("You're not playing in this game.")
                    return await reply_ephemeral(inter, self.role_text(table, inter.user.id))
                if not table.in_game(inter.user.id):
                    raise GameError("You're not playing in this game.")
                out = await self.handle_game_component(inter, table, act, arg, values)
                if out is not None:
                    events, step_before = out
                    await self.apply_events(table, events, step_before, inter.user.id)

    # ================================================================ signups
    def signup_embed(self, table: Table) -> discord.Embed:
        t = self.T(table)
        closed = table.started or not table.active
        title = f"{self.ICON} {t['title']} — " + ("signups closed" if closed else "signups")
        e = discord.Embed(title=title, description=t["blurb"], color=0x5865F2)
        players = table.game.seats if table.started else table.lobby
        cap_ = table.max_players or MAX_PLAYERS
        lines = "\n".join(f"{i + 1}. {table.name(p)}" for i, p in enumerate(players)) or "_nobody yet_"
        e.add_field(name=f"Players ({len(players)}/{cap_})", value=lines, inline=False)
        if table.subs:
            e.add_field(name="Substitutes", value=", ".join(table.name(u) for u in table.subs),
                        inline=False)
        timing = ("Live (no deadlines)" if table.setting("timing") == "live" else
                  f"Deadlines: {table.setting('step_hours'):g}h per step"
                  + (f", moved to {table.setting('clock')}" if table.setting("clock") else "")
                  + (", host decides when one passes" if table.setting("on_timeout") == "host"
                     else ", default action when one passes"))
        extras = [timing]
        chans = [n for k, n in (("team_chat", "team chat"), ("dead_chat", "dead chat"),
                                ("player_rooms", "player rooms")) if table.setting(k)
                 and (k != "dead_chat" or self.HAS_DEATHS)]
        if chans:
            extras.append("Channels: " + ", ".join(chans))
        setup = self.lobby_setup_text(table)
        if setup:
            extras.append(setup)
        extras.append(f"Theme: `{table.theme}`")
        e.add_field(name="Setup", value="\n".join(extras)[:1024], inline=False)
        hosts = ", ".join(table.name(u) for u in sorted(table.host_ids()))
        e.set_footer(text=f"Host: {hosts} · {MIN_PLAYERS}-{cap_} players")
        return e

    def signup_view(self, table: Table) -> discord.ui.View:
        ui = self.ui
        done = not table.active
        items = [ui.button(table, "Join", "join", style=discord.ButtonStyle.success, disabled=done),
                 ui.button(table, "Leave", "leave", disabled=done),
                 ui.button(table, "Sub list", "sub", disabled=done)]
        if not table.started and table.active:
            items += [ui.button(table, "Start", "start", style=discord.ButtonStyle.primary),
                      ui.button(table, "Cancel", "cancel", style=discord.ButtonStyle.danger)]
            items += self.lobby_extra_items(table)
        return ui.view(*items)

    async def publish_signups(self, table: Table):
        ch = await self.game_channel(table)
        msg = await ch.send(embed=self.signup_embed(table), view=self.signup_view(table))
        table.msgs["signup"] = msg.id
        await self.pin(table, msg)
        return msg

    async def refresh_signups(self, table: Table, restore_missing: bool = False):
        mid = table.msgs.get("signup")
        try:
            ch = await self.game_channel(table)
            msg = await ch.fetch_message(mid) if mid else None
        except (discord.HTTPException, StopIteration):
            msg = None
        if msg is None:
            if restore_missing and table.active:
                await self.publish_signups(table)
            return
        try:
            await msg.edit(embed=self.signup_embed(table), view=self.signup_view(table))
        except discord.HTTPException:
            pass

    async def signup_button(self, inter: discord.Interaction, table: Table, act: str):
        uid = inter.user.id
        status = ""
        if act == "start":
            await self.require_host(inter, table)
            await inter.response.defer(ephemeral=True)
            await self.start_game(table)
            await inter.followup.send("Game started.", ephemeral=True)
            return
        if act == "cancel":
            await self.require_host(inter, table)
            await inter.response.defer(ephemeral=True)
            await self.cancel_game(table, by=inter.user)
            await inter.followup.send("Game cancelled.", ephemeral=True)
            return
        if act == "join":
            status = self.join(table, uid, inter.user.display_name)
        elif act == "leave":
            status = await self.leave(table, uid)
        elif act == "sub":
            if uid in table.subs:
                table.subs.remove(uid)
                status = "You're off the substitute list."
            else:
                status = self.sub_join(table, uid, inter.user.display_name)
        await self.save(table)
        await inter.response.send_message(status, ephemeral=True)
        await self.refresh_signups(table)

    def join(self, table: Table, uid: int, name: str) -> str:
        table.names[uid] = name
        cap_ = table.max_players or MAX_PLAYERS
        if table.started:
            return self.sub_join(table, uid, name) + " The game has already started."
        if uid in table.lobby:
            raise GameError("You're already signed up.")
        if len(table.lobby) >= cap_:
            return self.sub_join(table, uid, name) + " The game is full."
        table.lobby.append(uid)
        if uid in table.subs:
            table.subs.remove(uid)
        return "You joined the game."

    def sub_join(self, table: Table, uid: int, name: str) -> str:
        table.names[uid] = name
        if table.in_game(uid) or uid in table.lobby:
            raise GameError("You're already playing.")
        if any(a["user_id"] == uid for a in table.assistants):
            raise GameError("Assistants can't be substitutes. Ask the host to remove your assistant role first.")
        if uid not in table.subs:
            table.subs.append(uid)
        return "You're on the substitute list."

    async def leave(self, table: Table, uid: int) -> str:
        if uid in table.subs:
            table.subs.remove(uid)
            return "You're off the substitute list."
        if not table.started:
            if uid not in table.lobby:
                raise GameError("You're not signed up.")
            table.lobby.remove(uid)
            return "You left signups."
        if table.in_game(uid):
            await self.request_replacement(table, uid, "wants to leave the game")
            return ("You've asked to leave. The host has been told; you stay in until someone "
                    "replaces you.")
        raise GameError("You're not in this game.")

    async def request_replacement(self, table: Table, uid: int, why: str):
        if uid not in table.needs_replacement:
            table.needs_replacement.append(uid)
        subs = " ".join(mention(u) for u in table.subs) or "nobody yet"
        await self.post(table, f"🔁 **{table.name(uid)}** {why}. A substitute is needed. "
                               f"Substitutes: {subs}. Volunteer with `/{self.COMMAND_GROUP} sub join`.")
        await self.tell_host(table, f"{' '.join(mention(u) for u in table.host_ids())} "
                             f"{table.name(uid)} {why}. Use `/{self.COMMAND_GROUP} host replace` "
                             "to swap in a substitute.")

    # ================================================================ start / end
    async def start_game(self, table: Table):
        if table.started:
            raise GameError("The game has already started.")
        cap_ = table.max_players or MAX_PLAYERS
        if not MIN_PLAYERS <= len(table.lobby) <= cap_:
            raise GameError(f"This game needs {MIN_PLAYERS}-{cap_} players; "
                            f"{len(table.lobby)} signed up.")
        self.validate_start(table)
        table.game = self.make_game(table)
        table.ever_played = list(table.game.seats)
        for uid in table.game.seats:
            table.team_history[uid] = [self.team_of_seat(table, uid)]
        await self.save(table)
        await self.refresh_signups(table)
        problems = await self.setup_channels(table)
        msg = await self.post(table, self.start_text(table), embed=self.board_embed(table),
                              view=self.ui.view(self.ui.button(table, "See my role", "role",
                                                               style=discord.ButtonStyle.primary,
                                                               emoji="🎭")))
        if msg:
            await self.pin(table, msg)
        undelivered = []
        for uid in table.game.seats:
            if not await self.private(table, uid, self.role_text(table, uid)):
                undelivered.append(table.name(uid))
        if table.hosts_play():
            await self.tell_host(table, "A host is playing in this game, so this room gets no secret "
                                 "information. Host commands still work as normal.")
        else:
            table.host_room_secret = True
            await self.tell_host(table, "**Private overview (secret)**\n" + self.overview_text(table),
                                 secret=True)
        if problems:
            await self.tell_host(table, "⚠️ " + "\n⚠️ ".join(problems))
        if undelivered and table.setting("dm_private"):
            await self.tell_host(table, "Couldn't DM roles to: " + ", ".join(undelivered)
                                 + ". They can still use the **See my role** button or "
                                 f"`/{self.COMMAND_GROUP} role`.")
        await self.set_step_deadline(table)
        await self.post_prompt(table)
        await self.save(table)

    async def finish(self, table: Table, result: str):
        table.active = False
        table.ended = time.time()
        table.result = result
        table.deadline = None
        await self.save(table)
        await self.refresh_signups(table)
        await self.release_channel(table)
        if table.channels:
            await self.tell_host(table, f"Game finished. Run `/{self.COMMAND_GROUP} host cleanup` to "
                                 "delete this game's channels and roles when you're done with them.")
        self.tables.pop(table.id, None)

    async def cancel_game(self, table: Table, by):
        reveal = ""
        if table.started:
            reveal = "\n" + self.reveal_lines(table)
        await self.post(table, f"🛑 The game was cancelled by {by.display_name}." + reveal, pin=True,
                        allowed_mentions=NO_MENTIONS)
        await self.finish(table, "cancelled")

    # ================================================================ channels & access
    def non_playing_hosts(self, table: Table) -> list[int]:
        played = set(table.ever_played) | set(table.lobby)
        return [u for u in table.host_ids() if u not in played]

    def gm_assistants(self, table: Table) -> list[int]:
        return [a["user_id"] for a in table.assistants if a["scope"] == "gm"]

    def access(self, table: Table, uid: int, key: str) -> tuple[bool, bool]:
        """(view, send) for one person in one game channel."""
        g = table.game
        overseer = uid in self.non_playing_hosts(table) or uid in self.gm_assistants(table)
        grants = [a for a in table.assistants if a["user_id"] == uid]
        if key == "host":
            ok = table.is_host(uid) or uid in self.gm_assistants(table)
            return ok, ok
        if overseer:
            return True, True
        alive = g is not None and uid in self.alive_ids(table)
        if key == "team":
            if g is not None and uid in self.team_chat_members(table):
                return True, alive
            if any(a["scope"] == "team" for a in grants):
                return True, True
            return False, False
        if key == "dead":
            ok = g is not None and uid in g.roles and not alive
            return ok, ok
        if key.startswith("player:"):
            owner = int(key.split(":")[1])
            if uid == owner:
                return True, table.in_game(uid)
            if any(a["scope"] == "player" and a["target"] == owner for a in grants):
                return True, True
            return False, False
        return False, False

    def people_to_sync(self, table: Table) -> set[int]:
        people = set(table.host_ids()) | set(table.former_hosts)
        people |= {a["user_id"] for a in table.assistants}
        people |= set(table.ever_played)
        return people

    async def sync_access(self, table: Table, uid: int):
        member = self.member(table, uid)
        if member is None:
            return
        for key in list(table.channels):
            if key == "category":
                continue
            ch = self.channel(table, key)
            if ch is None:
                continue
            view, send = self.access(table, uid, key)
            try:
                if view or send:
                    await ch.set_permissions(member, view_channel=view, send_messages=send)
                else:
                    await ch.set_permissions(member, overwrite=None)
            except discord.HTTPException:
                log.warning("Couldn't set permissions for %s in %s", uid, key)

    async def create_room(self, table: Table, key: str, name: str, intro: str):
        gd = self.guild(table)
        if gd is None or self.channel(table, key):
            return self.channel(table, key)
        overwrites = {gd.default_role: discord.PermissionOverwrite(view_channel=False),
                      gd.me: discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                                         manage_channels=True, manage_messages=True)}
        for uid in self.people_to_sync(table):
            m = gd.get_member(uid)
            view, send = self.access(table, uid, key)
            if m and view:
                overwrites[m] = discord.PermissionOverwrite(view_channel=True, send_messages=send)
        category = gd.get_channel(table.channels.get("category") or 0)
        ch = await gd.create_text_channel(name, category=category, overwrites=overwrites)
        table.channels[key] = ch.id
        if intro:
            await ch.send(intro, allowed_mentions=NO_MENTIONS)
        return ch

    async def setup_channels(self, table: Table) -> list[str]:
        """Roles, a category, the host room, team chat, dead chat and player rooms."""
        gd = self.guild(table)
        if gd is None:
            return ["I couldn't find this server, so no game channels were made."]
        problems = []
        t = self.T(table)
        short = re.sub(r"\s+", " ", t["title"])[:40]
        try:
            players = await gd.create_role(name=f"{short} · Players", mentionable=True,
                                           reason="Game started")
            table.role_ids["players"] = players.id
            if self.HAS_DEATHS:
                dead = await gd.create_role(name=f"{short} · Dead", reason="Game started")
                table.role_ids["dead"] = dead.id
            for uid in table.game.seats:
                m = gd.get_member(uid)
                if m:
                    await m.add_roles(players, reason="Game started")
        except (discord.HTTPException, AttributeError) as e:
            problems.append(f"I couldn't create or hand out game roles ({e.__class__.__name__}); "
                            "I need **Manage Roles**. Pings use mentions instead.")
        try:
            cat = await gd.create_category(f"{short} — game", overwrites={
                gd.default_role: discord.PermissionOverwrite(view_channel=False),
                gd.me: discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                                   manage_channels=True)})
            table.channels["category"] = cat.id
            await self.create_room(table, "host", "host",
                                   "**Host room.** Replacement requests, deadline notices and other "
                                   "host information land here.")
            if table.setting("team_chat") and self.team_chat_members(table):
                members = self.team_chat_members(table)
                await self.create_room(
                    table, "team", self.team_chat_name(table),
                    f"**{self.team_chat_name(table)}.** Only these players can see this: "
                    + ", ".join(table.name(u) for u in members) + ".")
            if self.HAS_DEATHS and table.setting("dead_chat"):
                await self.create_room(table, "dead", "dead-chat",
                                       "**Dead chat.** Eliminated players can talk here.")
            if table.setting("player_rooms"):
                for uid in table.game.seats:
                    await self.create_room(table, f"player:{uid}", f"player-{uid}",
                                           "Private player room. Your role and private results are "
                                           "copied here.")
        except (discord.HTTPException, AttributeError) as e:
            problems.append(f"I couldn't create every game channel ({e.__class__.__name__}); I need "
                            "**Manage Channels**. The game itself works without them.")
        return problems

    async def ensure_channels(self, table: Table):
        """Repair missing rooms after a restart without replacing existing ones."""
        if not table.started or not table.channels.get("category"):
            return
        try:
            if not self.channel(table, "host"):
                await self.create_room(table, "host", "host", "**Host room** (recreated).")
            if table.setting("team_chat") and "team" in table.channels and not self.channel(table, "team"):
                table.channels.pop("team")
                await self.create_room(table, "team", self.team_chat_name(table), "Team chat (recreated).")
            if self.HAS_DEATHS and "dead" in table.channels and not self.channel(table, "dead"):
                table.channels.pop("dead")
                await self.create_room(table, "dead", "dead-chat", "Dead chat (recreated).")
        except (discord.HTTPException, AttributeError):
            log.warning("Couldn't repair channels for %s", table.id)

    async def mark_dead(self, table: Table, uid: int):
        """Mute an eliminated player in the game channel and move them to dead chat."""
        gd = self.guild(table)
        member = gd.get_member(uid) if gd else None
        ch = await self.game_channel(table)
        if member is None or ch is None:
            return
        await self.snapshot_channel(table, ch)
        try:
            await ch.set_permissions(member, send_messages=False, send_messages_in_threads=False,
                                     create_public_threads=False, create_private_threads=False,
                                     add_reactions=False, reason="Eliminated player")
        except discord.HTTPException:
            await self.tell_host(table, f"⚠️ Couldn't mute {table.name(uid)} in the game channel. "
                                 "Check Manage Channels / Manage Permissions.")
        if getattr(member, "guild_permissions", None) and member.guild_permissions.administrator:
            await self.tell_host(table, f"⚠️ {table.name(uid)} has Administrator permission and can "
                                 "bypass the mute. Ask them to stay quiet.")
        try:
            players, dead = gd.get_role(table.role_ids.get("players", 0)), gd.get_role(table.role_ids.get("dead", 0))
            if players:
                await member.remove_roles(players)
            if dead:
                await member.add_roles(dead)
        except (discord.HTTPException, AttributeError):
            pass
        await self.sync_access(table, uid)

    async def set_speaking(self, table: Table, open_: bool) -> str:
        """Manual lock/unlock for living players. Eliminated or replaced players stay muted;
        unlocking restores each living player's original overwrite from the saved snapshot."""
        ch = await self.game_channel(table)
        gd = self.guild(table)
        if ch is None or gd is None:
            return "the channel"
        await self.snapshot_channel(table, ch)
        original = {e["id"]: e for e in table.channel_snapshot if e["kind"] == "member"}
        failed = []
        for uid in self.alive_ids(table):
            m = gd.get_member(uid)
            if m is None:
                continue
            try:
                if not open_:
                    await ch.set_permissions(m, send_messages=False, send_messages_in_threads=False,
                                             create_public_threads=False, reason="Host lock")
                elif uid in original:
                    e = original[uid]
                    await ch.set_permissions(m, overwrite=discord.PermissionOverwrite.from_pair(
                        discord.Permissions(e["allow"]), discord.Permissions(e["deny"])))
                else:
                    await ch.set_permissions(m, overwrite=None)
            except discord.HTTPException:
                failed.append(table.name(uid))
        table.options["locked"] = not open_
        if not open_:
            admins = [table.name(u) for u in self.alive_ids(table)
                      if (m := gd.get_member(u)) and getattr(m, "guild_permissions", None)
                      and m.guild_permissions.administrator]
            if admins:
                await self.tell_host(table, "⚠️ These players have Administrator permission and can bypass "
                                     "the lock: " + ", ".join(admins))
        return ", ".join(failed)

    async def snapshot_channel(self, table: Table, ch):
        if table.channel_snapshot is not None:
            return
        gd = self.guild(table)
        snap = []
        for target, ow in getattr(ch, "overwrites", {}).items():
            allow, deny = ow.pair()
            kind = "role" if (gd and (target == gd.default_role or gd.get_role(target.id))) else "member"
            snap.append({"id": target.id, "kind": kind, "allow": allow.value, "deny": deny.value})
        table.channel_snapshot = snap

    async def release_channel(self, table: Table):
        """Restore the game channel's original permissions (saved before the first change)."""
        if table.channel_snapshot is None:
            return
        gd = self.guild(table)
        ch = self.channel(table)
        if gd is None or ch is None:
            return
        overwrites = {}
        for e in table.channel_snapshot:
            if e["kind"] == "role":
                target = gd.default_role if e["id"] == gd.id else gd.get_role(e["id"])
            else:
                target = gd.me if e["id"] == gd.me.id else gd.get_member(e["id"])
            if target is not None:
                overwrites[target] = discord.PermissionOverwrite.from_pair(
                    discord.Permissions(e["allow"]), discord.Permissions(e["deny"]))
        try:
            await ch.edit(overwrites=overwrites, reason="Game over: restore channel permissions")
            table.channel_snapshot = None
        except discord.HTTPException:
            await self.tell_host(table, "⚠️ Couldn't restore the game channel's original permissions. "
                                 "Unmute eliminated players by hand.")

    # ================================================================ replacements
    async def replace(self, table: Table, old: int, new_member) -> str:
        g = table.game
        new = new_member.id
        if old not in g.roles:
            raise GameError(f"{table.name(old)} isn't in this game.")
        if new in g.roles:
            raise GameError("The replacement is already playing.")
        if any(a["user_id"] == new for a in table.assistants):
            raise GameError("Remove that person's assistant access first.")
        seat_team = self.team_of_seat(table, old)
        if seat_team == MAJORITY and HIDDEN in table.team_history.get(new, []):
            raise GameError("That person has already played on the hidden team in this game, so they "
                            "can't take a majority-team seat.")
        g.replace_player(old, new)
        table.names[new] = new_member.display_name
        table.team_history.setdefault(new, []).append(seat_team)
        if new not in table.ever_played:
            table.ever_played.append(new)
        for lst in (table.needs_replacement, table.subs):
            for u in (old, new):
                if u in lst:
                    lst.remove(u)
        if f"player:{old}" in table.channels:
            table.channels[f"past-player:{old}"] = table.channels.pop(f"player:{old}")
        if table.setting("player_rooms"):
            try:
                await self.create_room(table, f"player:{new}", f"player-{new}", "Private player room.")
            except (discord.HTTPException, AttributeError):
                pass
        gd = self.guild(table)
        if gd:
            try:
                players = gd.get_role(table.role_ids.get("players", 0))
                m_old, m_new = gd.get_member(old), gd.get_member(new)
                if players and m_old:
                    await m_old.remove_roles(players)
                if players and m_new and new in self.alive_ids(table):
                    await m_new.add_roles(players)
            except (discord.HTTPException, AttributeError):
                pass
        await self.sync_access(table, new)
        await self.sync_access(table, old)
        ch = self.channel(table)
        m_old = self.member(table, old)
        if ch and m_old:
            await self.snapshot_channel(table, ch)
            try:
                await ch.set_permissions(m_old, send_messages=False, reason="Replaced player")
            except discord.HTTPException:
                pass
        if new not in self.alive_ids(table):
            await self.mark_dead(table, new)
        await self.private(table, new, "You've replaced " + table.name(old) + ".\n" + self.role_text(table, new)
                           + "\n\n" + self.info_text(table, new))
        return f"🔁 {mention(new)} replaces **{table.name(old)}**."

    # ================================================================ commands
    def build_commands(self) -> app_commands.Group:
        cog = self
        G = self.COMMAND_GROUP
        group = app_commands.Group(name=G, description=f"Play {self.GAME_DESCRIPTION}", guild_only=True)
        host = app_commands.Group(name="host", description="Host controls", parent=group)
        sub = app_commands.Group(name="sub", description="Substitute list", parent=group)

        # ---------------------------------------------------------------- lobby
        async def theme_ac(inter: discord.Interaction, current: str):
            return [app_commands.Choice(name=f"{k} — {v['title']}"[:100], value=k)
                    for k, v in cog.themes.items() if current.lower() in k.lower()][:25]

        @group.command(name="new", description="Open signups in this channel")
        @app_commands.describe(theme="Name set to use", timing="Live play, or a deadline on every step",
                               step_hours="Hours per step when using deadlines (default 24)",
                               players="Maximum players (5-10, default 10)")
        @app_commands.choices(timing=[app_commands.Choice(name="Live (no deadlines)", value="live"),
                                      app_commands.Choice(name="Deadlines on every step", value="deadline")])
        @app_commands.autocomplete(theme=theme_ac)
        async def new(inter: discord.Interaction, theme: Optional[str] = None,
                      timing: Optional[str] = None, step_hours: Optional[float] = None,
                      players: Optional[app_commands.Range[int, 5, 10]] = None):
            async with Guard(inter):
                if not await cog.can_host(inter.user):
                    raise GameError("You need the server's host or admin role to open games.")
                theme = theme or cog.DEFAULT_THEME
                if theme not in cog.themes:
                    raise GameError(f"Unknown theme `{theme}`.")
                if cog.table_in_channel(inter.channel_id):
                    raise GameError("There's already a game of this kind in this channel. "
                                    f"Use `/{G} host signups` to bring back its post.")
                table = Table(kind=cog.GAME_KEY, guild_id=inter.guild_id, channel_id=inter.channel_id,
                              host_id=inter.user.id, theme=theme)
                table.names[inter.user.id] = inter.user.display_name
                table.lobby.append(inter.user.id)
                if timing:
                    table.settings["timing"] = timing
                if step_hours:
                    table.settings["step_hours"] = float(step_hours)
                table.max_players = players
                cog.init_options(table)
                cog.tables[table.id] = table
                await cog.save(table)
                await inter.response.send_message(
                    "Signups are open. You're signed up as a player; press **Leave** if you're only "
                    "hosting.", ephemeral=True)
                await cog.publish_signups(table)
                await cog.save(table)

        @group.command(name="start", description="(Host) Assign roles and start the game")
        async def start(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.table_for(inter)
                await cog.require_host(inter, table)
                await inter.response.defer(ephemeral=True)
                async with cog.lock(table):
                    await cog.start_game(table)
                await inter.followup.send("Game started.", ephemeral=True)

        # ---------------------------------------------------------------- players
        @group.command(name="role", description="See your secret role (only you can see it)")
        async def role(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.running(inter, need_player=True)
                await reply_ephemeral(inter, cog.role_text(table, inter.user.id))

        @group.command(name="info", description="Your private results so far (only you can see them)")
        async def info(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.running(inter, need_player=True)
                await reply_ephemeral(inter, cog.info_text(table, inter.user.id))

        @group.command(name="board", description="The board, seating and current deadline")
        async def board(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.running(inter)
                await inter.response.send_message(embed=cog.board_embed(table))

        @group.command(name="prompt", description="Re-post whose turn it is")
        async def prompt(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.running(inter)
                await inter.response.send_message("Re-posting the current step…", ephemeral=True)
                async with cog.lock(table):
                    await cog.post_prompt(table)
                    await cog.save(table)

        @group.command(name="rules", description="How to play")
        async def rules(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.table_in_channel(inter.channel_id)
                await reply_ephemeral(inter, cog.rules_text(table))

        @group.command(name="quit", description="Leave the game (asks the host for a replacement)")
        async def quit_(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.table_for(inter)
                async with cog.lock(table):
                    status = await cog.leave(table, inter.user.id)
                    await cog.save(table)
                await reply_ephemeral(inter, status)
                await cog.refresh_signups(table)

        # ---------------------------------------------------------------- subs
        @sub.command(name="join", description="Volunteer as a substitute")
        async def sub_join(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.table_for(inter)
                async with cog.lock(table):
                    cog.sub_join(table, inter.user.id, inter.user.display_name)
                    await cog.save(table)
                await inter.response.send_message(f"{inter.user.mention} is on the substitute list.",
                                                  allowed_mentions=NO_MENTIONS)
                await cog.refresh_signups(table)
                if table.needs_replacement:
                    await cog.tell_host(table, f"{inter.user.mention} joined the sub list. Waiting for "
                                        "a replacement: " + ", ".join(table.name(u) for u in table.needs_replacement))

        @sub.command(name="leave", description="Leave the substitute list")
        async def sub_leave(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.table_for(inter)
                async with cog.lock(table):
                    if inter.user.id not in table.subs:
                        raise GameError("You're not on the substitute list.")
                    table.subs.remove(inter.user.id)
                    await cog.save(table)
                await reply_ephemeral(inter, "You're off the substitute list.")
                await cog.refresh_signups(table)

        @sub.command(name="list", description="Show the substitute list")
        async def sub_list(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.table_for(inter)
                await reply_ephemeral(inter, "Substitutes: " + (", ".join(table.name(u) for u in table.subs) or "none"))

        # ---------------------------------------------------------------- host: signups
        @host.command(name="signups", description="Restore the signup post and buttons")
        async def h_signups(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.table_for(inter)
                await cog.require_host(inter, table)
                async with cog.lock(table):
                    await cog.refresh_signups(table, restore_missing=True)
                    await cog.save(table)
                await reply_ephemeral(inter, "Signup post restored.")

        @host.command(name="players", description="Set the maximum number of players (5-10)")
        async def h_players(inter: discord.Interaction, count: app_commands.Range[int, 5, 10]):
            async with Guard(inter):
                table = cog.table_for(inter)
                await cog.require_host(inter, table)
                if table.started:
                    raise GameError("The game has already started.")
                if len(table.lobby) > count:
                    raise GameError(f"{len(table.lobby)} people are already signed up.")
                table.max_players = count
                await cog.save(table)
                await cog.refresh_signups(table)
                await reply_ephemeral(inter, f"Maximum players set to {count}.")

        @host.command(name="add", description="Add someone to signups")
        async def h_add(inter: discord.Interaction, member: discord.Member):
            async with Guard(inter):
                table = cog.table_for(inter)
                await cog.require_host(inter, table)
                async with cog.lock(table):
                    status = cog.join(table, member.id, member.display_name)
                    await cog.save(table)
                await cog.refresh_signups(table)
                await reply_ephemeral(inter, f"{member.display_name}: {status}")

        @host.command(name="remove", description="Remove someone from signups or the sub list")
        async def h_remove(inter: discord.Interaction, member: discord.Member):
            async with Guard(inter):
                table = cog.table_for(inter)
                await cog.require_host(inter, table)
                async with cog.lock(table):
                    if member.id in table.subs:
                        table.subs.remove(member.id)
                    elif not table.started and member.id in table.lobby:
                        table.lobby.remove(member.id)
                    else:
                        raise GameError("They're not in signups or on the sub list. "
                                        f"For a running game use `/{G} host replace`.")
                    await cog.save(table)
                await cog.refresh_signups(table)
                await reply_ephemeral(inter, f"Removed {member.display_name}.")

        @host.command(name="settings", description="Change game settings (channel options lock at start)")
        @app_commands.describe(**{k: v for k, v in SETTING_HELP.items()})
        @app_commands.choices(timing=[app_commands.Choice(name="Live", value="live"),
                                      app_commands.Choice(name="Deadlines", value="deadline")],
                              on_timeout=[app_commands.Choice(name="Apply the default action", value="auto"),
                                          app_commands.Choice(name="Wait for the host", value="host")])
        async def h_settings(inter: discord.Interaction, timing: Optional[str] = None,
                             step_hours: Optional[float] = None, clock: Optional[str] = None,
                             reminders: Optional[str] = None, on_timeout: Optional[str] = None,
                             team_chat: Optional[bool] = None, dead_chat: Optional[bool] = None,
                             player_rooms: Optional[bool] = None, dm_private: Optional[bool] = None,
                             text_votes: Optional[bool] = None):
            async with Guard(inter):
                table = cog.table_for(inter)
                await cog.require_host(inter, table)
                changes = dict(timing=timing, step_hours=step_hours, clock=clock, reminders=reminders,
                               on_timeout=on_timeout, team_chat=team_chat, dead_chat=dead_chat,
                               player_rooms=player_rooms, dm_private=dm_private, text_votes=text_votes)
                changes = {k: v for k, v in changes.items() if v is not None}
                locked = {"team_chat", "dead_chat", "player_rooms"} & set(changes)
                if table.started and locked:
                    raise GameError("Channel settings can't change after the game starts: "
                                    + ", ".join(sorted(locked)))
                if "clock" in changes and changes["clock"].strip():
                    if timeparse._clock(changes["clock"]) is None:
                        raise GameError("Use a clock time like 20:00 or 8pm.")
                if "step_hours" in changes and not 0 < changes["step_hours"] <= 24 * 14:
                    raise GameError("Step hours must be between 0 and 336.")
                async with cog.lock(table):
                    table.settings.update(changes)
                    if table.started and {"timing", "step_hours", "clock"} & set(changes):
                        await cog.set_step_deadline(table)
                    await cog.save(table)
                await cog.refresh_signups(table)
                lines = [f"`{k}` = {table.setting(k)}" for k in DEFAULT_SETTINGS
                         if k != "dead_chat" or cog.HAS_DEATHS]
                if table.setting("text_votes") and not config.TEXT_VOTES:
                    lines.append("_Typed votes are on for this game, but the bot was started with "
                                 "TEXT_VOTES=false, so only buttons work._")
                await reply_ephemeral(inter, "Settings:\n" + "\n".join(lines))

        # ---------------------------------------------------------------- host: deadlines
        @host.command(name="deadline", description="Set when the current step is due: 'fri 9pm', '6h', or 'none'")
        async def h_deadline(inter: discord.Interaction, when: str):
            async with Guard(inter):
                table = cog.running(inter)
                await cog.require_host(inter, table)
                async with cog.lock(table):
                    if when.strip().lower() in ("none", "off", "clear"):
                        cog.set_deadline(table, None)
                        msg = "Deadline cleared for this step."
                    else:
                        ts = timeparse.parse_when(when, time.time(), await cog.tz(table))
                        cog.set_deadline(table, ts)
                        msg = f"⏰ {cog.step_label(table)} is now due {timeparse.stamp(ts, 'F')} ({timeparse.stamp(ts, 'R')})."
                        await cog.post(table, msg, pin=True)
                    await cog.save(table)
                await reply_ephemeral(inter, msg)

        @host.command(name="extend", description="Push the current deadline back: '2h', '1d', '30m'")
        async def h_extend(inter: discord.Interaction, by: str):
            async with Guard(inter):
                table = cog.running(inter)
                await cog.require_host(inter, table)
                secs = timeparse.parse_duration(by)
                if not secs:
                    raise GameError("Use a duration like 2h, 1d or 30m.")
                async with cog.lock(table):
                    base = max(table.deadline or 0, time.time())
                    cog.set_deadline(table, base + secs)
                    msg = (f"⏰ Deadline extended: {cog.step_label(table)} is due "
                           f"{timeparse.stamp(table.deadline, 'F')} ({timeparse.stamp(table.deadline, 'R')}).")
                    await cog.post(table, msg, pin=True)
                    await cog.save(table)
                await reply_ephemeral(inter, "Extended.")

        @host.command(name="skip", description="Apply the current step's default action now (as if its deadline passed)")
        async def h_skip(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.running(inter)
                await cog.require_host(inter, table)
                await inter.response.defer(ephemeral=True)
                async with cog.lock(table):
                    await cog.post(table, f"⏭️ The host applied the default action for "
                                          f"{cog.step_label(table).lower()}.")
                    await cog.apply_timeout(table)
                await inter.followup.send("Done.", ephemeral=True)

        # ---------------------------------------------------------------- host: people
        @host.command(name="replace", description="Put a substitute into a player's seat")
        @app_commands.describe(player="The player leaving", new="Who replaces them (default: first on the sub list)")
        async def h_replace(inter: discord.Interaction, player: discord.Member,
                            new: Optional[discord.Member] = None):
            async with Guard(inter):
                table = cog.running(inter)
                await cog.require_host(inter, table)
                if new is None:
                    if not table.subs:
                        raise GameError("Nobody is on the sub list. Name a replacement.")
                    gd = inter.guild
                    new = gd.get_member(table.subs[0]) if gd else None
                    if new is None:
                        raise GameError("The first substitute isn't in the server anymore.")
                await inter.response.defer(ephemeral=True)
                async with cog.lock(table):
                    msg = await cog.replace(table, player.id, new)
                    await cog.save(table)
                await cog.post(table, msg + f" {mention(new.id)}, use `/{G} role` and `/{G} info` to "
                               "catch up.", pin=True)
                await cog.refresh_signups(table)
                await inter.followup.send("Replaced.", ephemeral=True)

        @host.command(name="cohost", description="Add or remove a co-host with full host controls")
        async def h_cohost(inter: discord.Interaction, member: discord.Member, remove: bool = False):
            async with Guard(inter):
                table = cog.table_for(inter)
                if inter.user.id != table.host_id and not await cog.is_admin(inter.user):
                    raise GameError("Only the main host can change co-hosts.")
                async with cog.lock(table):
                    if remove:
                        if member.id in table.cohosts:
                            table.cohosts.remove(member.id)
                            table.former_hosts.append(member.id)
                    else:
                        if table.host_room_secret and (table.in_game(member.id) or member.id in table.lobby):
                            raise GameError("The host room already holds secret information, so a "
                                            "player can't become a co-host now.")
                        if member.id not in table.cohosts and member.id != table.host_id:
                            table.cohosts.append(member.id)
                            table.names.setdefault(member.id, member.display_name)
                    await cog.save(table)
                    await cog.sync_access(table, member.id)
                await cog.tell_host(table, f"Co-host {'removed' if remove else 'added'}: {member.mention}.")
                await reply_ephemeral(inter, "Co-host removed." if remove else "Co-host added.")
                await cog.refresh_signups(table)

        @host.command(name="transfer", description="Hand the game to a new main host")
        async def h_transfer(inter: discord.Interaction, new_host: discord.Member):
            async with Guard(inter):
                table = cog.table_for(inter)
                if inter.user.id != table.host_id and not await cog.is_admin(inter.user):
                    raise GameError("Only the main host can transfer the game.")
                async with cog.lock(table):
                    if table.host_room_secret and table.in_game(new_host.id):
                        raise GameError("The host room holds secret information, so a player can't take it over.")
                    old = table.host_id
                    table.former_hosts.append(old)
                    if new_host.id in table.cohosts:
                        table.cohosts.remove(new_host.id)
                    table.host_id = new_host.id
                    table.names.setdefault(new_host.id, new_host.display_name)
                    await cog.save(table)
                    await cog.sync_access(table, new_host.id)
                    await cog.sync_access(table, old)
                await cog.post(table, f"👑 {new_host.mention} is now the host.", pin=True)
                await reply_ephemeral(inter, "Transferred.")
                await cog.refresh_signups(table)

        @host.command(name="assistant", description="Give someone limited access, or remove it")
        @app_commands.describe(scope="gm: see every game room (non-players only) · player: one player's room · "
                                     "team: the hidden-team chat (e.g. an eliminated teammate)",
                               player="For player scope: whose room")
        @app_commands.choices(scope=[app_commands.Choice(name="Player support", value="player"),
                                     app_commands.Choice(name="Team chat support", value="team"),
                                     app_commands.Choice(name="GM overview (non-players only)", value="gm")])
        async def h_assistant(inter: discord.Interaction, member: discord.Member, scope: str = "player",
                              player: Optional[discord.Member] = None, remove: bool = False):
            async with Guard(inter):
                table = cog.running(inter)
                if not table.is_host(inter.user.id):
                    raise GameError("Only the game's hosts can assign assistants.")
                async with cog.lock(table):
                    if remove:
                        table.assistants = [a for a in table.assistants if a["user_id"] != member.id]
                    else:
                        if member.id in cog.alive_ids(table):
                            raise GameError("Living players can't be assistants.")
                        if scope == "gm" and member.id in table.ever_played:
                            raise GameError("GM overview is only for people who aren't playing.")
                        target = None
                        if scope == "player":
                            if player is None or not table.in_game(player.id):
                                raise GameError("Choose the player this assistant helps.")
                            target = player.id
                        table.assistants.append({"user_id": member.id, "scope": scope, "target": target})
                        table.names.setdefault(member.id, member.display_name)
                    await cog.save(table)
                    await cog.sync_access(table, member.id)
                await reply_ephemeral(inter, "Assistant access removed." if remove else
                                      f"Assistant added ({scope}). They can read and talk only in their "
                                      "rooms and can't act in the game or use host controls.")

        # ---------------------------------------------------------------- host: other
        @host.command(name="lock", description="Stop players posting in the game channel (e.g. to pause discussion)")
        async def h_lock(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.running(inter)
                await cog.require_host(inter, table)
                await inter.response.defer(ephemeral=True)
                async with cog.lock(table):
                    failed = await cog.set_speaking(table, False)
                    await cog.save(table)
                await cog.post(table, "🔒 The host locked the channel.", pin=True)
                await inter.followup.send("Locked." + (f" Couldn't change: {failed}." if failed else ""), ephemeral=True)

        @host.command(name="unlock", description="Let living players post in the game channel again")
        async def h_unlock(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.running(inter)
                await cog.require_host(inter, table)
                await inter.response.defer(ephemeral=True)
                async with cog.lock(table):
                    failed = await cog.set_speaking(table, True)
                    await cog.save(table)
                await cog.post(table, "🔓 The host unlocked the channel.", pin=True)
                await inter.followup.send("Unlocked." + (f" Couldn't change: {failed}." if failed else ""), ephemeral=True)

        @host.command(name="announce", description="Post and pin an announcement in the game channel")
        async def h_announce(inter: discord.Interaction, text: app_commands.Range[str, 1, 1800]):
            async with Guard(inter):
                table = cog.table_for(inter)
                await cog.require_host(inter, table)
                await cog.post(table, f"📣 **Host announcement**\n{text}", pin=True,
                               allowed_mentions=NO_MENTIONS)
                await reply_ephemeral(inter, "Posted and pinned.")

        @host.command(name="cancel", description="Cancel the game in this channel")
        async def h_cancel(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.table_for(inter)
                await cog.require_host(inter, table)
                await inter.response.defer(ephemeral=True)
                async with cog.lock(table):
                    await cog.cancel_game(table, inter.user)
                await inter.followup.send("Cancelled.", ephemeral=True)

        @host.command(name="end", description="End the game now and reveal roles, optionally naming a winner")
        @app_commands.choices(winner=[app_commands.Choice(name="Majority team", value=MAJORITY),
                                      app_commands.Choice(name="Hidden team", value=HIDDEN),
                                      app_commands.Choice(name="No winner", value="none")])
        async def h_end(inter: discord.Interaction, winner: str = "none"):
            async with Guard(inter):
                table = cog.running(inter)
                await cog.require_host(inter, table)
                await inter.response.defer(ephemeral=True)
                async with cog.lock(table):
                    label = cog.team_label(table, winner) if winner != "none" else None
                    head = (f"# 🏁 The host ended the game. Winners: the {label}." if label
                            else "# 🏁 The host ended the game with no winner.")
                    await cog.post(table, head + "\n" + cog.reveal_lines(table), pin=True,
                                   allowed_mentions=NO_MENTIONS)
                    await cog.finish(table, f"host:{winner}")
                await inter.followup.send("Ended.", ephemeral=True)

        @host.command(name="cleanup", description="Delete the channels and roles made for the last finished game here")
        async def h_cleanup(inter: discord.Interaction):
            async with Guard(inter):
                if cog.table_in_channel(inter.channel_id):
                    raise GameError("A game is still running here. End or cancel it first.")
                data = await cog.store.last_game_in_channel(cog.GAME_KEY, inter.channel_id)
                if not data:
                    raise GameError("No finished game to clean up in this channel.")
                table = Table.from_dict(data, cog.ENGINE)
                await cog.require_host(inter, table)
                await inter.response.defer(ephemeral=True)
                deleted = await cog.cleanup(table)
                await cog.save(table)
                await inter.followup.send(f"Deleted {deleted} channel(s)/role(s).", ephemeral=True)

        cog.add_game_commands(group, host)
        return group

    def init_options(self, table: Table):
        pass

    def team_label(self, table: Table, team: str) -> str:
        raise NotImplementedError

    async def cleanup(self, table: Table) -> int:
        gd = self.guild(table)
        if gd is None:
            return 0
        n = 0
        for key, cid in sorted(table.channels.items(), key=lambda kv: kv[0] == "category"):
            ch = gd.get_channel(cid)
            if ch is not None:
                try:
                    await ch.delete(reason="Game cleanup")
                    n += 1
                except discord.HTTPException:
                    pass
        for rid in table.role_ids.values():
            role = gd.get_role(rid)
            if role is not None:
                try:
                    await role.delete(reason="Game cleanup")
                    n += 1
                except discord.HTTPException:
                    pass
        table.channels, table.role_ids = {}, {}
        return n

    # ================================================================ events
    @commands.Cog.listener()
    async def on_ready(self):
        for table in list(self.tables.values()):
            async with self.lock(table):
                try:
                    await self.refresh_signups(table, restore_missing=True)
                    await self.ensure_channels(table)
                    await self.save(table)
                except (discord.HTTPException, GameError) as error:
                    log.warning("Couldn't restore everything for game %s: %s", table.id, error)

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        for table in list(self.tables.values()):
            if table.guild_id != member.guild.id:
                continue
            async with self.lock(table):
                changed = False
                if not table.started and member.id in table.lobby:
                    table.lobby.remove(member.id)
                    changed = True
                if member.id in table.subs:
                    table.subs.remove(member.id)
                    changed = True
                if table.in_game(member.id) and member.id in self.alive_ids(table):
                    await self.request_replacement(table, member.id, "left the server")
                    changed = True
                if table.is_host(member.id):
                    await self.post(table, "⚠️ A game host left the server. Remaining hosts can "
                                           f"continue; use `/{self.COMMAND_GROUP} host transfer` if needed.")
                if changed:
                    await self.save(table)
                    await self.refresh_signups(table)

    @commands.Cog.listener()
    async def on_message(self, msg: discord.Message):
        """Typed votes: the theme's yes/no words (optionally after 'vote:') during a vote."""
        if not config.TEXT_VOTES or msg.author.bot or msg.guild is None:
            return
        table = self.table_in_channel(msg.channel.id)
        if table is None or not table.started or not table.setting("text_votes"):
            return
        g = table.game
        if not self.is_voting(g):
            return
        word = re.sub(r"^\s*vote\s*:\s*", "", msg.content.strip(), flags=re.I)
        word = re.sub(r"[^\w\s]", "", word).strip().lower()
        yes_words, no_words = self.vote_words(table)
        if word not in yes_words | no_words:
            return
        # Two games can share a channel: if the other game also has a vote open that uses the
        # same word, don't guess.
        for other in self.bot.cogs.values():
            if other is self or not isinstance(other, BaseGameCog):
                continue
            ot = other.table_in_channel(msg.channel.id)
            if ot and ot.started and other.is_voting(ot.game) and word in set().union(*other.vote_words(ot)):
                await msg.reply("Two votes are open in this channel and that word fits both. "
                                "Use the vote buttons instead.", mention_author=False)
                return
        async with self.lock(table):
            try:
                events, step_before = await self.record_vote(table, msg.author.id, word in yes_words)
            except GameError as e:
                await msg.reply(str(e), mention_author=False)
                return
            try:
                await msg.add_reaction("✅")
            except discord.HTTPException:
                pass
            if self.is_voting(g):
                await self.refresh_vote_message(table)
                await self.save(table)
            else:
                await self.close_vote_message(table)
                await self.apply_events(table, events, step_before, msg.author.id)

    async def close_vote_message(self, table: Table):
        mid = table.msgs.get("vote")
        if not mid:
            return
        try:
            ch = await self.game_channel(table)
            msg = await ch.fetch_message(mid)
            await msg.edit(content="🗳️ Voting closed.", view=None)
        except (discord.HTTPException, StopIteration, AttributeError):
            pass
