"""Commands that aren't tied to one game: /help, /learn, /notes and /config.

/notes follows The Modfather's notebook rules: one private notebook per player per game,
at most 4,000 characters, survives restarts and the end of the game, stale edits are
returned instead of overwriting a newer save.
"""
from __future__ import annotations

import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from . import config, guides, learning, timeparse
from .base import BaseGameCog, Guard
from .core import BOT_NAME, GameError, chunks, reply_ephemeral
from .store import NOTE_LIMIT

log = logging.getLogger("sdgsystem")

GAME_TITLES = {"secret_hitler": "Secret Hitler", "avalon": "Avalon"}
TOPICS = {"overview": "Getting started", "sh": "/sh — Secret Hitler", "avalon": "/avalon — Avalon",
          "hosting": "Hosting and host controls", "other": "Guides, notes, lessons and settings"}


def all_commands(bot) -> list[app_commands.Command]:
    out = []
    for root in bot.tree.get_commands():
        if isinstance(root, app_commands.Group):
            out.extend(c for c in root.walk_commands() if isinstance(c, app_commands.Command))
        elif isinstance(root, app_commands.Command):
            out.append(root)
    return sorted(out, key=lambda c: c.qualified_name)


def category(name: str) -> str:
    if " host " in f" {name} ":
        return "hosting"
    if name.split()[0] in ("sh", "avalon"):
        return name.split()[0] if name.split()[1:2] not in (["new"], ["start"]) else "hosting"
    return "other"


def help_page(bot, owner: int, topic: str = "overview", command: Optional[str] = None):
    cmds = all_commands(bot)
    embed = discord.Embed(title=f"{BOT_NAME} · Help", color=0x5865F2)
    if command:
        sel = next((c for c in cmds if c.qualified_name == command.strip().lstrip("/")), None)
        if sel is None:
            embed.description = "I couldn't find that command. Pick it from the suggestions, or choose a topic."
        else:
            embed.title = f"{BOT_NAME} · Help · /{sel.qualified_name}"
            embed.description = sel.description
            usage = " ".join(p.display_name if p.required else f"[{p.display_name}]" for p in sel.parameters)
            embed.add_field(name="Usage", value=f"`/{sel.qualified_name}{' ' if usage else ''}{usage}`", inline=False)
            for p in sel.parameters:
                desc = p.description if p.description and p.description != "…" else "Enter or pick a value."
                if p.choices:
                    desc += "\nChoices: " + "; ".join(c.name for c in p.choices)
                embed.add_field(name=p.display_name + (" (required)" if p.required else " (optional)"),
                                value=desc[:1024], inline=False)
            embed.set_footer(text="[Brackets] mean optional")
    elif topic == "overview":
        embed.description = (
            f"**{BOT_NAME}** runs two games: `/sh` is Secret Hitler; `/avalon` is The Resistance: Avalon. "
            "Both can run at once, even in the same channel.\n\n"
            "**New?** `/learn` has short private lessons with practice questions, and `/guide` has the full "
            "player and host guides.\n"
            "**Playing?** Press **See my role** when the game starts (or use `/sh role` / `/avalon role`), "
            "then follow the bot's pings. `info` shows your private results; `board` shows the state of play.\n"
            "**Hosting?** `/sh new` or `/avalon new` opens signups; press **Start** when everyone's in.\n\n"
            "Pick a topic below for command lists, or use `/help command:` for one command's options.")
    else:
        embed.title += " · " + TOPICS.get(topic, "")
        lines = [f"`/{c.qualified_name}` — {c.description}" for c in cmds if category(c.qualified_name) == topic]
        text = ""
        for line in lines:
            if len(text) + len(line) + 1 > 1000:
                embed.add_field(name="Commands", value=text, inline=False)
                text = ""
            text += ("\n" if text else "") + line
        if text:
            embed.add_field(name="Commands", value=text, inline=False)
        if topic == "hosting":
            embed.description = ("Host controls work for the host, co-hosts and server admins. If the host is "
                                 "also playing, the host room gets no secret information.")
    view = discord.ui.View(timeout=1)
    view.add_item(discord.ui.Select(placeholder="Choose a help topic", custom_id=f"help:{owner}",
                                    options=[discord.SelectOption(label=label, value=key, default=not command and key == topic)
                                             for key, label in TOPICS.items()]))
    view.add_item(guides.open_button(owner, "player"))
    view.add_item(guides.open_button(owner, "host"))
    return embed, view


class NotesModal(discord.ui.Modal, title="Private game notes"):
    note_text = discord.ui.TextInput(label="Your notes (only you can see them)", style=discord.TextStyle.paragraph,
                                     required=False, max_length=NOTE_LIMIT)

    def __init__(self, store, guild_id: int, user_id: int, notebook: dict):
        super().__init__()
        self.store, self.guild_id, self.user_id, self.notebook = store, guild_id, user_id, notebook
        self.note_text.default = notebook["text"]

    async def on_submit(self, inter: discord.Interaction):
        if inter.user.id != self.user_id or inter.guild_id != self.guild_id:
            await reply_ephemeral(inter, "This notebook belongs to someone else.")
            return
        text = self.note_text.value or ""
        saved = await self.store.save_note(self.guild_id, self.notebook["game_id"], self.user_id,
                                           self.notebook["game_name"], text, self.notebook["revision"])
        if saved:
            await reply_ephemeral(inter, f"Notes saved for {self.notebook['game_name']} (game "
                                         f"`{self.notebook['game_id']}`). `/notes view` shows them.")
        else:
            for part in chunks("A newer edit exists, so this draft wasn't saved. Copy it before reopening "
                               "`/notes edit`:\n\n" + text):
                await reply_ephemeral(inter, part)

    async def on_error(self, inter: discord.Interaction, error: Exception):
        log.exception("Notebook save failed", exc_info=error)
        for part in chunks("Your notes couldn't be saved. Your draft:\n\n" + (self.note_text.value or "")):
            await reply_ephemeral(inter, part)


class GeneralCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        for which in guides.FILES:      # fail loudly at startup if the docs weren't installed
            try:
                guides.pages(which)
            except OSError:
                log.error("Guide file missing: %s (copy the docs folder next to sdgsystem/)", guides.FILES[which])

    def game_cogs(self) -> list[BaseGameCog]:
        return [c for c in self.bot.cogs.values() if isinstance(c, BaseGameCog)]

    # ---------------------------------------------------------------- help / learn
    async def help_ac(self, inter: discord.Interaction, current: str):
        return [app_commands.Choice(name=f"/{c.qualified_name}"[:100], value=c.qualified_name)
                for c in all_commands(self.bot) if current.lower().lstrip("/") in c.qualified_name][:25]

    @app_commands.command(name="help", description="Find commands for both games and hosting")
    @app_commands.choices(topic=[app_commands.Choice(name=v, value=k) for k, v in TOPICS.items()])
    @app_commands.autocomplete(command=help_ac)
    async def help_cmd(self, inter: discord.Interaction, topic: str = "overview", command: Optional[str] = None):
        embed, view = help_page(self.bot, inter.user.id, topic, command)
        await inter.response.send_message(embed=embed, view=view, ephemeral=True)

    @app_commands.command(name="learn", description="Short private lessons with practice questions")
    @app_commands.choices(topic=[app_commands.Choice(name=l.title[:100], value=str(i))
                                 for i, l in enumerate(learning.LESSONS)])
    async def learn_cmd(self, inter: discord.Interaction, topic: str = "0"):
        embed, view = learning.page(inter.user.id, int(topic))
        await inter.response.send_message(embed=embed, view=view, ephemeral=True)

    @commands.Cog.listener()
    async def on_interaction(self, inter: discord.Interaction):
        if inter.type != discord.InteractionType.component:
            return
        cid = (inter.data or {}).get("custom_id", "")
        if cid.startswith("learn:"):
            await learning.handle(inter, cid)
        elif cid.startswith("guide:"):
            await guides.handle(inter, cid)
        elif cid.startswith("help:"):
            try:
                owner = int(cid.split(":")[1])
                if owner != inter.user.id:
                    await inter.response.send_message("Run `/help` to open your own guide.", ephemeral=True)
                    return
                topic = inter.data["values"][0]
                embed, view = help_page(self.bot, owner, topic if topic in TOPICS else "overview")
                await inter.response.edit_message(embed=embed, view=view)
            except (ValueError, IndexError, KeyError, TypeError):
                await inter.response.send_message("Run `/help` again.", ephemeral=True)

    async def section_ac(self, inter: discord.Interaction, current: str):
        which = getattr(inter.namespace, "which", None) or "player"
        if which not in guides.FILES:
            return []
        seen, out = set(), []
        for p in guides.pages(which):
            name = p.heading.removesuffix(" (cont.)")
            if name not in seen and current.lower() in name.lower():
                seen.add(name)
                out.append(app_commands.Choice(name=name[:100], value=name[:100]))
        return out[:25]

    @app_commands.command(name="guide", description="Read the player or host guide (only you can see it)")
    @app_commands.choices(which=[app_commands.Choice(name="Player guide", value="player"),
                                 app_commands.Choice(name="Host guide", value="host")])
    @app_commands.autocomplete(section=section_ac)
    async def guide_cmd(self, inter: discord.Interaction, which: str = "player", section: Optional[str] = None):
        embed, view = guides.page(inter.user.id, which, guides.find_section(which, section))
        await inter.response.send_message(embed=embed, view=view, ephemeral=True)

    # ---------------------------------------------------------------- notes
    notes = app_commands.Group(name="notes", description="Your private, persistent game notebook", guild_only=True)

    async def notebook(self, inter: discord.Interaction, game: Optional[str]) -> dict:
        store = self.bot.store
        uid, gid = inter.user.id, inter.guild_id
        data = None
        if game:
            data = await store.get_game(gid, game)
        else:
            here = [t for c in self.game_cogs() for t in c.tables.values()
                    if t.channel_id == inter.channel_id and t.active and
                    (uid in t.lobby or uid in t.ever_played or t.is_host(uid))]
            if len(here) > 1:
                raise GameError("Both games are running here. Pick one with the `game` option.")
            if here:
                data = here[0].to_dict()
        if data and (uid in data.get("ever_played", []) or uid in data.get("lobby", [])
                     or uid == data.get("host_id") or uid in data.get("cohosts", [])):
            note = await store.get_note(gid, data["id"], uid)
            title = GAME_TITLES.get(data["kind"], data["kind"])
            return note or {"game_id": data["id"], "game_name": title, "text": "", "revision": 0}
        note = await store.get_note(gid, game, uid) if game else await store.latest_note(gid, uid)
        if note:
            return note
        raise GameError("Run this in a game you're part of, or pick an earlier game with the `game` option.")

    async def game_ac(self, inter: discord.Interaction, current: str):
        games = await self.bot.store.games_for_user(inter.guild_id, inter.user.id)
        out = []
        for d in games:
            when = "running" if d.get("active") else "finished"
            label = f"{GAME_TITLES.get(d['kind'], d['kind'])} · {when} · {d['id']}"
            if current.lower() in label.lower():
                out.append(app_commands.Choice(name=label[:100], value=d["id"]))
        return out[:25]

    @notes.command(name="edit", description="Open your private notes editor (4,000 characters)")
    @app_commands.autocomplete(game=game_ac)
    async def notes_edit(self, inter: discord.Interaction, game: Optional[str] = None):
        async with Guard(inter):
            nb = await self.notebook(inter, game)
            await inter.response.send_modal(NotesModal(self.bot.store, inter.guild_id, inter.user.id, nb))

    @notes.command(name="view", description="Read or copy your private notes")
    @app_commands.autocomplete(game=game_ac)
    async def notes_view(self, inter: discord.Interaction, game: Optional[str] = None):
        async with Guard(inter):
            nb = await self.notebook(inter, game)
            text = (f"**Your private notes — {nb['game_name']}** (game `{nb['game_id']}`)\n"
                    + (nb["text"] or "*Empty. Use `/notes edit` to write.*"))
            for part in chunks(text):
                await reply_ephemeral(inter, part)

    @notes.command(name="clear", description="Clear your own notes for this game")
    @app_commands.autocomplete(game=game_ac)
    async def notes_clear(self, inter: discord.Interaction, game: Optional[str] = None):
        async with Guard(inter):
            nb = await self.notebook(inter, game)
            ok = await self.bot.store.save_note(inter.guild_id, nb["game_id"], inter.user.id, nb["game_name"], "",
                                                nb["revision"])
            await reply_ephemeral(inter, "Notebook cleared." if ok else "A newer edit exists. View it before clearing.")

    # ---------------------------------------------------------------- config
    @app_commands.command(name="config", description="(Admins) Who can host games, and the server timezone")
    @app_commands.guild_only()
    @app_commands.describe(admin_role="Can control any game", host_role="Can open games (unset: anyone can)",
                           timezone="For reading deadlines like 'fri 9pm', e.g. America/Chicago",
                           clear_host_role="Remove the host role so anyone can open games")
    async def config_cmd(self, inter: discord.Interaction, admin_role: Optional[discord.Role] = None,
                         host_role: Optional[discord.Role] = None, timezone: Optional[str] = None,
                         clear_host_role: bool = False):
        async with Guard(inter):
            cogs = self.game_cogs()
            if not cogs or not await cogs[0].is_admin(inter.user):
                raise GameError("Only server admins (Manage Server, or the configured admin role) can change this.")
            cfg = await self.bot.store.get_config(inter.guild_id)
            if admin_role:
                cfg["admin_role_id"] = admin_role.id
            if host_role:
                cfg["host_role_id"] = host_role.id
            if clear_host_role:
                cfg["host_role_id"] = None
            if timezone:
                timeparse.zone(timezone)
                cfg["timezone"] = timezone
            await self.bot.store.set_config(inter.guild_id, cfg)
            g = inter.guild
            role = lambda rid: (g.get_role(rid).mention if g and rid and g.get_role(rid) else "not set")  # noqa: E731
            await reply_ephemeral(inter, f"Admin role: {role(cfg['admin_role_id'])}\n"
                                         f"Host role: {role(cfg['host_role_id'])}"
                                         f"{'' if cfg['host_role_id'] else ' (anyone can open games)'}\n"
                                         f"Timezone: {cfg['timezone'] or config.DEFAULT_TIMEZONE}")


async def setup(bot):
    await bot.add_cog(GeneralCog(bot))
