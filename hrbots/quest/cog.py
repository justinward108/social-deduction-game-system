"""Discord front end for the Avalon-style quest game.

Slash commands live under COMMAND_GROUP (default /quest). Private things (role
cards, quest cards, the seer token's result, the assassin's pick) are handled
with ephemeral messages.
"""
from __future__ import annotations

import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import core
from ..core import Table, Components, mention, reply_ephemeral
from . import engine as E
from .engine import GameError, QuestGame

log = logging.getLogger("hrbots.quest")

GAME_KEY = "quest"
PREFIX = "qs"
COMMAND_GROUP = "quest"
DEFAULT_THEME = "expedition"
TOGGLES = ["oracle", "warden", "mimic", "phantom", "rogue", "seer"]


def cap(s: str) -> str:
    """Capitalise the first letter only ("the Hunter" -> "The Hunter")."""
    return s[:1].upper() + s[1:]


class QuestCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.store = core.TableStore(GAME_KEY)
        self.themes = core.load_themes(GAME_KEY)
        self.ui = Components(PREFIX)
        btn, sel = core.make_dynamic_items(PREFIX, lambda: self.on_component)
        bot.add_dynamic_items(btn, sel)

    # ------------------------------------------------------------ helpers
    def T(self, table: Table) -> dict:
        return self.themes.get(table.theme) or self.themes[DEFAULT_THEME]

    def rname(self, table: Table, role: str) -> str:
        return self.T(table)[role]

    async def channel(self, table: Table):
        ch = self.bot.get_channel(table.channel_id)
        return ch or await self.bot.fetch_channel(table.channel_id)

    def quest_row(self, table: Table) -> str:
        g: QuestGame = table.game
        cells = []
        for i, size in enumerate(E.QUEST_SIZES[g.n_players]):
            star = "★" if E.fails_needed(g.n_players, i) == 2 else ""
            if g.results[i] is True:
                cells.append(f"✅({g.fail_counts[i]}✗)")
            elif g.results[i] is False:
                cells.append(f"❌({g.fail_counts[i]}✗)")
            else:
                marker = "▶" if i == g.quest_index and g.phase != E.OVER else ""
                cells.append(f"{marker}[{size}{star}]")
        return "  ".join(cells)

    def board_embed(self, table: Table, title: Optional[str] = None) -> discord.Embed:
        g: QuestGame = table.game
        t = self.T(table)
        e = discord.Embed(title=title or t["title"], color=0x2B2D31)
        e.add_field(name=f"{t['Quest']}s (team size, ★ = needs 2 fails)", value=self.quest_row(table),
                    inline=False)
        e.add_field(name="Rejected teams this " + t["quest"],
                    value="●" * g.rejects + "○" * (E.MAX_REJECTS - g.rejects)
                          + f"  ({E.MAX_REJECTS} = {t['evil_team']} win)", inline=False)
        seats = []
        for p in g.seats:
            tags = []
            if p == g.leader and g.phase != E.OVER:
                tags.append("👑 " + t["leader"])
            if g.seer_enabled and p == g.seer_holder:
                tags.append("🏮 " + t["seer_short"])
            seats.append(table.name(p) + (f" — {', '.join(tags)}" if tags else ""))
        e.add_field(name="Seating (leader passes down the list)", value="\n".join(seats), inline=False)
        in_play = [self.rname(table, r) for r in g.specials]
        e.add_field(name="Special roles in play", value=", ".join(in_play) or "none", inline=False)
        return e

    def role_text(self, table: Table, pid: int) -> str:
        g: QuestGame = table.game
        t = self.T(table)
        role = g.roles[pid]
        team = t["good_team"] if g.is_good(pid) else t["evil_team"]
        lines = [f"## You are **{self.rname(table, role)}**", f"Team: **{team}**",
                 t["role_help"].get(role, "")]
        known = g.knowledge(pid)
        if role == "oracle":
            lines.append(f"**{t['evil_team']} you can see:** "
                         + (", ".join(table.name(p) for p, _ in known) or "none"))
            if "phantom" in g.specials:
                lines.append(f"({self.rname(table, 'phantom')} is hidden from you.)")
        elif role == "warden":
            names = " and ".join(table.name(p) for p, _ in known)
            if len(known) == 2:
                lines.append(f"**One of these is {self.rname(table, 'oracle')}:** {names}")
            else:
                lines.append(f"**{cap(self.rname(table, 'oracle'))} is:** {names}")
        elif not g.is_good(pid) and role != "rogue":
            lines.append(f"**Your fellow {t['evil_team']}:** "
                         + (", ".join(table.name(p) for p, _ in known) or "none"))
            if "rogue" in g.specials:
                lines.append(f"({self.rname(table, 'rogue')} is also on your team, but you don't know who.)")
        lines.append(f"\n_Keep this secret. `/{COMMAND_GROUP} role` shows it again._")
        return "\n".join(x for x in lines if x)

    def notes_text(self, table: Table, pid: int) -> str:
        g: QuestGame = table.game
        t = self.T(table)
        out = []
        for kind, target, result in g.private_log.get(pid, []):
            team = t["good_team"] if result == "good" else t["evil_team"]
            out.append(f"{t['seer_short']}: {table.name(target)} is on the **{team}** side.")
        return "\n".join(out) or "You have no private information yet."

    def tag(self, g: QuestGame) -> str:
        """Changes every proposal, so stale buttons can't act on a later step."""
        return f"p{len(g.history)}q{g.quest_index}"

    # ------------------------------------------------------------ prompts
    async def post_prompt(self, table: Table):
        g: QuestGame = table.game
        t = self.T(table)
        ch = await self.channel(table)
        ui = self.ui
        tag = self.tag(g)
        if g.phase == E.PROPOSE:
            k = g.team_size()
            need = E.fails_needed(g.n_players, g.quest_index)
            opts = [(table.name(p), str(p)) for p in g.seats]
            sel = ui.select(table, "propose", opts, f"Pick exactly {k} players", k, k, arg=tag)
            warn = ""
            if g.rejects == E.MAX_REJECTS - 1:
                warn = f"\n⚠️ This is the last chance: if this team is rejected, the {t['evil_team']} win."
            await ch.send(f"**{t['Quest']} {g.quest_index + 1}.** {mention(g.leader)}, you are "
                          f"{t['leader']}. Pick a {t['team']} of **{k}** (you may include yourself). "
                          f"It fails on {need} {t['fail']} card{'s' if need > 1 else ''}. "
                          f"Rejected so far: {g.rejects}/{E.MAX_REJECTS}.{warn}", view=ui.view(sel))
        elif g.phase == E.VOTE:
            msg = await ch.send(self.vote_text(table), view=ui.view(
                ui.button(table, t["approve"], "vote", f"y_{tag}", discord.ButtonStyle.success),
                ui.button(table, t["reject"], "vote", f"n_{tag}", discord.ButtonStyle.danger)))
            table.msgs["vote"] = msg.id
        elif g.phase == E.QUEST:
            await ch.send(self.quest_text(table), view=ui.view(
                ui.button(table, "Play my card", "card_open", tag, discord.ButtonStyle.primary, "🂠")))
        elif g.phase == E.SEER:
            opts = [(table.name(p), str(p)) for p in g.seer_targets()]
            sel = ui.select(table, "seer", opts, "Choose a player to examine", arg=tag)
            await ch.send(f"🏮 {mention(g.seer_holder)}, you hold {t['seer']}. Examine one player's "
                          f"loyalty; {t['seer']} then passes to them.", view=ui.view(sel))
        elif g.phase == E.ASSASSINATE:
            opts = [(table.name(p), str(p)) for p in g.assassin_choices()]
            sel = ui.select(table, "assassinate", opts, f"Who is {self.rname(table, 'oracle')}?", arg=tag)
            await ch.send(
                f"# 🎯 The {t['good_team']} completed three {t['quest']}s… but it isn't over.\n"
                f"{mention(g.assassin())} is **{self.rname(table, 'assassin')}**. The {t['evil_team']} "
                f"may reveal themselves and talk it over. {cap(self.rname(table, 'assassin'))} "
                f"then names who they think is {self.rname(table, 'oracle')}. A hit wins it for the "
                f"{t['evil_team']}.", view=ui.view(sel))

    def vote_text(self, table: Table) -> str:
        g: QuestGame = table.game
        t = self.T(table)
        waiting = [table.name(p) for p in g.seats if p not in g.votes]
        return (f"🗳️ **Vote on the {t['team']}** for {t['quest']} {g.quest_index + 1}: "
                f"{', '.join(mention(p) for p in g.team)} (proposed by {table.name(g.leader)})\n"
                f"Voted {len(g.votes)}/{g.n_players}. You can change your vote until everyone has voted."
                + (f"\nWaiting on: {', '.join(waiting)}" if waiting else ""))

    def quest_text(self, table: Table) -> str:
        g: QuestGame = table.game
        t = self.T(table)
        waiting = [mention(p) for p in g.team if p not in g.cards]
        return (f"🧭 **{t['Quest']} {g.quest_index + 1} is underway.** "
                f"{', '.join(mention(p) for p in g.team)}: play your card in secret.\n"
                f"Played {len(g.cards)}/{len(g.team)}."
                + (f" Waiting on: {', '.join(waiting)}" if waiting else ""))

    async def narrate(self, table: Table, events: list[E.Event]):
        g: QuestGame = table.game
        t = self.T(table)
        ch = await self.channel(table)
        lines: list[str] = []
        board_after = False
        for ev in events:
            if ev.private_to is not None:
                continue
            d, k = ev.data, ev.kind
            if k == "vote_result":
                ys = [table.name(p) for p, v in d["votes"].items() if v]
                ns = [table.name(p) for p, v in d["votes"].items() if not v]
                verdict = "**approved**" if d["passed"] else "**rejected**"
                lines.append(f"The {t['team']} is {verdict}.\n{t['approve']}: {', '.join(ys) or '—'}\n"
                             f"{t['reject']}: {', '.join(ns) or '—'}")
            elif k == "quest_result":
                outcome = "✅ **succeeds**" if d["success"] else "❌ **fails**"
                lines.append(f"{t['Quest']} {d['quest']} {outcome} with "
                             f"{d['fails']} {t['fail']} card{'s' if d['fails'] != 1 else ''}.")
                board_after = True
            elif k == "seer_used":
                lines.append(f"🏮 {table.name(d['holder'])} examined {table.name(d['target'])}. "
                             f"{cap(t['seer'])} passes to {table.name(d['target'])}.")
            elif k == "assassinated":
                lines.append(f"🎯 {table.name(d['assassin'])} names {table.name(d['target'])}… "
                             + ("**a hit!**" if d["hit"] else "**a miss!**"))
            elif k == "game_over":
                await self.post_game_over(table, ch, lines)
                return
        if lines:
            await ch.send("\n".join(lines))
        if board_after:
            await ch.send(embed=self.board_embed(table))

    async def post_game_over(self, table: Table, ch, lines: list[str]):
        g: QuestGame = table.game
        t = self.T(table)
        reason = {
            ("evil", "quests"): f"three {t['quest']}s failed",
            ("evil", "rejects"): f"{E.MAX_REJECTS} {t['team']}s were rejected in a row",
            ("evil", "assassin"): f"{self.rname(table, 'assassin')} found {self.rname(table, 'oracle')}",
            ("good", "quests"): f"three {t['quest']}s succeeded",
        }[(g.winner, g.win_reason)]
        team = t["good_team"] if g.winner == "good" else t["evil_team"]
        lines.append(f"# 🏆 The {team} win: {reason}!")
        reveal = "\n".join(
            f"• {table.name(p)} — {self.rname(table, g.roles[p])} "
            f"({t['good_team'] if g.is_good(p) else t['evil_team']})" for p in g.seats)
        e = self.board_embed(table, title="Final board")
        e.add_field(name="Roles", value=reveal, inline=False)
        await ch.send("\n".join(lines), embed=e)
        self.store.delete(table.channel_id)

    # ------------------------------------------------------------ routing
    async def on_component(self, interaction: discord.Interaction, ch_id: int, gid: str,
                           act: str, arg: str, values: list[str]):
        async with self.store.lock(ch_id):
            table = self.store.get(ch_id)
            if table is None or table.game_id != gid:
                return await reply_ephemeral(interaction, "That button belongs to a game that's over.")
            try:
                await self.dispatch(interaction, table, act, arg, values)
            except GameError as exc:
                await reply_ephemeral(interaction, f"⚠️ {exc}")
            except discord.HTTPException:
                log.exception("Discord error")
                await reply_ephemeral(interaction, "Discord hiccupped. Try again.")
            except Exception:  # noqa: BLE001 - never leave a click hanging
                log.exception("Unexpected error handling %s", act)
                try:
                    await reply_ephemeral(interaction, "Something went wrong. The host can use "
                                          f"`/{COMMAND_GROUP} prompt` to re-post the current step.")
                except discord.HTTPException:
                    pass

    async def dispatch(self, interaction: discord.Interaction, table: Table, act: str,
                       arg: str, values: list[str]):
        uid = interaction.user.id
        if act in ("join", "leave", "start", "cancel", "toggle"):
            return await self.lobby_action(interaction, table, act, arg)

        g: QuestGame = table.game
        if g is None:
            raise GameError("The game hasn't started.")
        if uid not in g.roles:
            raise GameError("You're not in this game.")
        if act == "role":
            return await reply_ephemeral(interaction, self.role_text(table, uid))

        t = self.T(table)
        tag = self.tag(g)
        events: list[E.Event] = []
        step_before = (g.phase, tag)
        if act == "propose":
            if arg != tag:
                raise GameError("That menu is out of date.")
            events = g.propose(uid, [int(v) for v in values])
            await interaction.response.edit_message(
                content=f"{table.name(uid)} proposed: {', '.join(table.name(int(v)) for v in values)}",
                view=None)
        elif act == "vote":
            choice, vtag = arg.split("_", 1)
            if vtag != tag:
                raise GameError("That vote is closed.")
            events = g.vote(uid, choice == "y")
            if g.phase == E.VOTE:
                await interaction.response.send_message(
                    f"You voted **{t['approve'] if choice == 'y' else t['reject']}**.", ephemeral=True)
                try:
                    await interaction.message.edit(content=self.vote_text(table))
                except discord.HTTPException:
                    pass
            else:
                await interaction.response.edit_message(
                    content=f"🗳️ Voting closed on {', '.join(table.name(p) for p in g.history[-1]['team'])}.",
                    view=None)
        elif act == "card_open":
            if arg != tag:
                raise GameError("That's out of date.")
            if g.phase != E.QUEST or uid not in g.team:
                raise GameError(f"You're not on this {t['quest']}.")
            if uid in g.cards:
                raise GameError("You've already played your card.")
            items = [self.ui.button(table, t["success"], "card", f"s_{tag}",
                                    discord.ButtonStyle.success, "✅")]
            note = ""
            if g.is_good(uid):
                note = f"\n_As one of the {t['good_team']} you can only play {t['success']}._"
            else:
                items.append(self.ui.button(table, t["fail"], "card", f"f_{tag}",
                                            discord.ButtonStyle.danger, "❌"))
            return await interaction.response.send_message("Choose your card." + note,
                                                           view=self.ui.view(*items), ephemeral=True)
        elif act == "card":
            choice, ctag = arg.split("_", 1)
            if ctag != tag:
                raise GameError("That quest is over.")
            events = g.play_card(uid, choice == "s")
            await interaction.response.edit_message(
                content=f"You played **{t['success'] if choice == 's' else t['fail']}**.", view=None)
            if g.phase == E.QUEST:
                await self.refresh_quest_message(table)
        elif act == "seer":
            if arg != tag:
                raise GameError("That menu is out of date.")
            target = int(values[0])
            events = g.use_seer(uid, target)
            good = next(e for e in events if e.kind == "seer_result").data["good"]
            team = t["good_team"] if good else t["evil_team"]
            await interaction.response.send_message(
                f"🏮 {table.name(target)} is on the **{team}** side.\n"
                f"_Saved to `/{COMMAND_GROUP} notes`. You may tell the truth or lie._", ephemeral=True)
            await interaction.message.edit(view=None)
        elif act == "assassinate":
            if arg != tag:
                raise GameError("That menu is out of date.")
            events = g.assassinate(uid, int(values[0]))
            await interaction.response.edit_message(view=None)
        else:
            raise GameError("Unknown action.")

        self.store.save(table)
        await self.narrate(table, events)
        if g.phase != E.OVER and (g.phase, self.tag(g)) != step_before:
            await self.post_prompt(table)
            self.store.save(table)

    async def refresh_quest_message(self, table: Table):
        """Update the public 'played x/y' counter on the latest quest message."""
        ch = await self.channel(table)
        try:
            async for msg in ch.history(limit=15):
                if msg.author.id == self.bot.user.id and msg.content.startswith("🧭"):
                    await msg.edit(content=self.quest_text(table))
                    break
        except discord.HTTPException:
            pass

    # ------------------------------------------------------------ lobby
    def setup_text(self, table: Table) -> str:
        t = self.T(table)
        on = table.options.setdefault("roles", ["oracle"])
        seer = table.options.setdefault("seer", False)
        parts = [f"{'✅' if r in on else '⬜'} {self.rname(table, r)}"
                 for r in ["oracle", "warden", "mimic", "phantom", "rogue"]]
        parts.append(f"{'✅' if seer else '⬜'} {t['seer']} (inspection token)")
        if "oracle" in on:
            parts.append(f"↳ {self.rname(table, 'assassin')} is added automatically with "
                         f"{self.rname(table, 'oracle')}.")
        return "\n".join(parts) + f"\nTheme: `{table.theme}` · the host toggles roles below."

    def lobby_embed(self, table: Table) -> discord.Embed:
        t = self.T(table)
        return core.lobby_embed(table, f"🧭 {t['title']} — lobby", t["blurb"], self.setup_text(table))

    def lobby_view(self, table: Table) -> discord.ui.View:
        ui = self.ui
        items = [ui.button(table, "Join", "join", style=discord.ButtonStyle.success),
                 ui.button(table, "Leave", "leave"),
                 ui.button(table, "Start", "start", style=discord.ButtonStyle.primary),
                 ui.button(table, "Cancel", "cancel", style=discord.ButtonStyle.danger)]
        t = self.T(table)
        for key in TOGGLES:
            label = t["seer_short"] if key == "seer" else self.rname(table, key)
            items.append(ui.button(table, f"Toggle {label}", "toggle", key))
        return ui.view(*items)

    async def lobby_action(self, interaction: discord.Interaction, table: Table, act: str, arg: str):
        uid = interaction.user.id
        if table.started:
            raise GameError("The game has already started.")
        if act == "join":
            if uid in table.lobby:
                raise GameError("You're already in.")
            if len(table.lobby) >= core.MAX_PLAYERS:
                raise GameError("The table is full.")
            table.lobby.append(uid)
            table.names[uid] = interaction.user.display_name
        elif act == "leave":
            if uid not in table.lobby:
                raise GameError("You're not in this game.")
            table.lobby.remove(uid)
        elif act == "toggle":
            if not core.is_moderator(interaction, table):
                raise GameError("Only the host can change the setup.")
            if arg == "seer":
                table.options["seer"] = not table.options.get("seer", False)
            else:
                roles = table.options.setdefault("roles", ["oracle"])
                if arg in roles:
                    roles.remove(arg)
                    # removing a role others depend on removes those too
                    if arg == "oracle":
                        roles[:] = [r for r in roles if r not in ("warden", "mimic")]
                    if arg == "warden" and "mimic" in roles:
                        roles.remove("mimic")
                else:
                    roles.append(arg)
                    if arg in ("warden", "mimic") and "oracle" not in roles:
                        roles.append("oracle")
                    if arg == "mimic" and "warden" not in roles:
                        roles.append("warden")
        elif act == "cancel":
            if not core.is_moderator(interaction, table):
                raise GameError("Only the host can cancel.")
            self.store.delete(table.channel_id)
            return await interaction.response.edit_message(content="Game cancelled.", embed=None, view=None)
        elif act == "start":
            if not core.is_moderator(interaction, table):
                raise GameError("Only the host can start the game.")
            if len(table.lobby) < core.MIN_PLAYERS:
                raise GameError(f"Need at least {core.MIN_PLAYERS} players.")
            roles = list(table.options.get("roles", ["oracle"]))
            if "oracle" in roles:
                roles.append("assassin")
            table.game = QuestGame(table.lobby, specials=roles,
                                   seer_token=table.options.get("seer", False))
            self.store.save(table)
            await interaction.response.edit_message(view=None)
            return await self.announce_start(table)
        self.store.save(table)
        await interaction.response.edit_message(embed=self.lobby_embed(table))

    async def announce_start(self, table: Table):
        g: QuestGame = table.game
        t = self.T(table)
        ch = await self.channel(table)
        good, evil = E.TEAM_COUNTS[g.n_players]
        await ch.send(
            f"# 🧭 {t['title']} begins!\n{' '.join(mention(p) for p in g.seats)}\n"
            f"{good} {t['good_team']} and {evil} {t['evil_team']}. "
            f"**Everyone: press the button to see your secret role.**",
            view=self.ui.view(self.ui.button(table, "See my role", "role",
                                             style=discord.ButtonStyle.primary, emoji="🎭")),
            embed=self.board_embed(table))
        await self.post_prompt(table)
        self.store.save(table)

    # ------------------------------------------------------------ commands
    group = app_commands.Group(name=COMMAND_GROUP, description="Quest-team social deduction game")

    async def theme_autocomplete(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=f"{k} — {v['title']}"[:100], value=k)
                for k, v in self.themes.items() if current.lower() in k.lower()][:25]

    @group.command(name="new", description="Open a lobby in this channel")
    @app_commands.describe(theme="Name set to use (default: expedition)")
    @app_commands.autocomplete(theme=theme_autocomplete)
    async def new(self, interaction: discord.Interaction, theme: Optional[str] = None):
        if interaction.guild is None:
            return await reply_ephemeral(interaction, "Start games in a server channel.")
        theme = theme or DEFAULT_THEME
        if theme not in self.themes:
            return await reply_ephemeral(interaction, f"Unknown theme `{theme}`.")
        async with self.store.lock(interaction.channel_id):
            if self.store.get(interaction.channel_id):
                return await reply_ephemeral(interaction, "There's already a game in this channel. "
                                             f"A moderator can use `/{COMMAND_GROUP} end`.")
            table = Table(channel_id=interaction.channel_id, guild_id=interaction.guild_id,
                          host_id=interaction.user.id, theme=theme)
            table.lobby.append(interaction.user.id)
            table.names[interaction.user.id] = interaction.user.display_name
            table.options = {"roles": ["oracle"], "seer": False}
            self.store.save(table)
            await interaction.response.send_message(embed=self.lobby_embed(table),
                                                    view=self.lobby_view(table))

    def _running(self, interaction: discord.Interaction, need_player: bool = True) -> Optional[Table]:
        table = self.store.get(interaction.channel_id)
        if not table or not table.started:
            return None
        if need_player and interaction.user.id not in table.game.roles:
            return None
        return table

    @group.command(name="role", description="See your secret role (only you can see it)")
    async def role(self, interaction: discord.Interaction):
        table = self._running(interaction)
        if not table:
            return await reply_ephemeral(interaction, "You're not in a running game in this channel.")
        await reply_ephemeral(interaction, self.role_text(table, interaction.user.id))

    @group.command(name="notes", description="Your private info from the inspection token")
    async def notes(self, interaction: discord.Interaction):
        table = self._running(interaction)
        if not table:
            return await reply_ephemeral(interaction, "You're not in a running game in this channel.")
        await reply_ephemeral(interaction, self.notes_text(table, interaction.user.id))

    @group.command(name="board", description="Show the board and seating")
    async def board(self, interaction: discord.Interaction):
        table = self._running(interaction, need_player=False)
        if not table:
            return await reply_ephemeral(interaction, "No running game in this channel.")
        await interaction.response.send_message(embed=self.board_embed(table))

    @group.command(name="history", description="Every proposed team and vote so far")
    async def history(self, interaction: discord.Interaction):
        table = self._running(interaction, need_player=False)
        if not table:
            return await reply_ephemeral(interaction, "No running game in this channel.")
        t = self.T(table)
        rows = []
        for h in table.game.history:
            team = ", ".join(table.name(p) for p in h["team"])
            yes = sum(1 for v in h["votes"].values() if v)
            line = f"{t['Quest']} {h['quest']}: {table.name(h['leader'])} → [{team}] {yes}/{len(h['votes'])} approve"
            if h["approved"] and "success" in h:
                line += f" → {'✅' if h['success'] else '❌'} ({h['fails']} {t['fail']})"
            elif not h["approved"]:
                line += " → rejected"
            rows.append(line)
        await reply_ephemeral(interaction, "\n".join(rows[-30:]) or "Nothing yet.")

    @group.command(name="prompt", description="Re-post the current 'whose turn' message")
    async def prompt(self, interaction: discord.Interaction):
        table = self._running(interaction, need_player=False)
        if not table:
            return await reply_ephemeral(interaction, "No running game in this channel.")
        await interaction.response.send_message("Re-posting the current step…", ephemeral=True)
        await self.post_prompt(table)
        self.store.save(table)

    @group.command(name="rules", description="How to play")
    async def rules(self, interaction: discord.Interaction):
        table = self.store.get(interaction.channel_id)
        t = self.T(table) if table else self.themes[DEFAULT_THEME]
        await reply_ephemeral(interaction, rules_text(t))

    @group.command(name="replace", description="(Host) Put a new person into someone's seat")
    async def replace(self, interaction: discord.Interaction, old: discord.Member, new: discord.Member):
        async with self.store.lock(interaction.channel_id):
            table = self._running(interaction, need_player=False)
            if not table:
                return await reply_ephemeral(interaction, "No running game in this channel.")
            if not core.is_moderator(interaction, table):
                return await reply_ephemeral(interaction, "Only the host or a moderator can do that.")
            try:
                table.game.replace_player(old.id, new.id)
            except GameError as exc:
                return await reply_ephemeral(interaction, f"⚠️ {exc}")
            table.names[new.id] = new.display_name
            self.store.save(table)
            await interaction.response.send_message(
                f"🔁 {mention(new.id)} replaces {table.name(old.id)}. Use `/{COMMAND_GROUP} role` "
                f"and `/{COMMAND_GROUP} notes` to catch up.")

    @group.command(name="end", description="(Host) End the game in this channel")
    async def end(self, interaction: discord.Interaction):
        async with self.store.lock(interaction.channel_id):
            table = self.store.get(interaction.channel_id)
            if not table:
                return await reply_ephemeral(interaction, "No game in this channel.")
            if not core.is_moderator(interaction, table):
                return await reply_ephemeral(interaction, "Only the host or a moderator can do that.")
            reveal = ""
            if table.started:
                reveal = "\n" + "\n".join(f"• {table.name(p)} — {self.rname(table, r)}"
                                          for p, r in table.game.roles.items())
            self.store.delete(interaction.channel_id)
            await interaction.response.send_message("Game ended by the host." + reveal)


def rules_text(t: dict) -> str:
    G, V = t["good_team"], t["evil_team"]
    q, Q = t["quest"], t["Quest"]
    return f"""## {t['title']} — how to play
**Teams.** Most players are {G}; a hidden few are {V}, and the {V} know each other (with exceptions below).

**Each {q}**
1. The {t['leader']} (passes one seat each vote) picks a {t['team']} of the listed size.
2. Everyone votes {t['approve']} or {t['reject']}. A strict majority sends the {t['team']}. Five rejected {t['team']}s in a row on one {q} hands the {V} the win.
3. Each {t['team']} member secretly plays {t['success']} or {t['fail']}. {G} must play {t['success']}. One {t['fail']} card ruins the {q}, except the starred 4th {q} in games of 7+, which needs two.

**Winning.** Three failed {q}s and the {V} win. Three successful {q}s and the {G} win, unless {t['assassin']} then correctly names {t['oracle']}.

**Special roles (host toggles them in the lobby)**
• {cap(t['oracle'])}: sees the {V} (not {t['phantom']}). Comes with {t['assassin']} on the other side.
• {cap(t['warden'])}: sees {t['oracle']} and {t['mimic']} without knowing which is which.
• {cap(t['mimic'])}: looks like {t['oracle']} to {t['warden']}.
• {cap(t['phantom'])}: hidden from {t['oracle']}.
• {cap(t['rogue'])}: a {t['minion']} who doesn't know the others and isn't known by them, but {t['oracle']} sees them.
• {cap(t['seer'])} (optional token): after {q}s 2, 3 and 4 its holder privately learns one player's side, then hands it to them. Nobody holds it twice.

Commands: `/{COMMAND_GROUP} role`, `notes`, `board`, `history`, `prompt`, `replace`, `end`."""


async def setup(bot: commands.Bot):
    await bot.add_cog(QuestCog(bot))
