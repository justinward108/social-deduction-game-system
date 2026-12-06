"""Discord front end for the Secret Hitler-style game.

Slash commands live under COMMAND_GROUP (default /gov). Everything private
(role cards, policy hands, investigation results, peeks) is shown with
ephemeral messages, so the bot never needs to DM anyone.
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
from .engine import GameError, SecretGovGame

log = logging.getLogger("hrbots.secret_gov")

GAME_KEY = "secret_gov"
PREFIX = "sg"
COMMAND_GROUP = "gov"
DEFAULT_THEME = "council"

POWER_ICON = {E.INVESTIGATE: "🔍", E.PEEK: "👁️", E.SPECIAL: "🗳️", E.KILL: "💀", None: "⬛"}


class SecretGovCog(commands.Cog):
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

    def policy(self, table: Table, p: str) -> str:
        t = self.T(table)
        return f"{t[p + '_emoji']} {t[p + '_policy']}"

    def role_name(self, table: Table, role: str) -> str:
        return self.T(table)[f"{role}_role"]

    async def channel(self, table: Table) -> discord.abc.Messageable:
        ch = self.bot.get_channel(table.channel_id)
        if ch is None:
            ch = await self.bot.fetch_channel(table.channel_id)
        return ch

    def board_embed(self, table: Table, title: Optional[str] = None) -> discord.Embed:
        g: SecretGovGame = table.game
        t = self.T(table)
        blue = t["blue_emoji"] * g.blue_enacted + "⬜" * (E.BLUE_TO_WIN - g.blue_enacted)
        powers = E.power_table(g.n_players)
        red = "".join(t["red_emoji"] if i < g.red_enacted else POWER_ICON[powers[i]]
                      for i in range(E.RED_TO_WIN - 1))
        red += t["red_emoji"] if g.red_enacted >= E.RED_TO_WIN else "🏁"
        tracker = "●" * g.election_tracker + "○" * (E.CHAOS_AT - g.election_tracker)
        e = discord.Embed(title=title or t["title"], color=0x2B2D31)
        e.add_field(name=f"{t['blue_policy']} track ({g.blue_enacted}/{E.BLUE_TO_WIN})",
                    value=blue, inline=False)
        e.add_field(name=f"{t['red_policy']} track ({g.red_enacted}/{E.RED_TO_WIN})",
                    value=red + "\n🔍 inspect · 👁️ peek · 🗳️ special · 💀 " + t["power_kill"].lower(),
                    inline=False)
        e.add_field(name="Failed governments", value=f"{tracker}  (3 = chaos)", inline=True)
        e.add_field(name="Deck / discard", value=f"{len(g.deck)} / {len(g.discard)}", inline=True)
        seats = []
        for p in g.seats:
            tags = []
            if p not in g.alive:
                tags.append(f"☠️ {t['killed_verb']}")
            if p == g.president and g.phase != E.OVER:
                tags.append(t["president"])
            if p in (g.last_president, g.last_chancellor):
                tags.append("term-limited" if p == g.last_chancellor or len(g.alive) > 5
                            else "last government")
            seats.append(f"{table.name(p)}" + (f" — {', '.join(tags)}" if tags else ""))
        e.add_field(name="Seating (turn order)", value="\n".join(seats), inline=False)
        if g.red_enacted >= E.BOSS_DANGER and g.phase != E.OVER:
            e.add_field(name="⚠️ Danger", value=f"Electing {t['boss_role']} as {t['chancellor']} "
                        f"now wins the game for the {t['red_party']}s.", inline=False)
        if g.red_enacted >= E.VETO_UNLOCK and g.phase != E.OVER:
            e.add_field(name="Veto", value="Veto power is unlocked.", inline=False)
        if t.get("attribution"):
            e.set_footer(text=t["attribution"])
        return e

    def role_text(self, table: Table, pid: int) -> str:
        g: SecretGovGame = table.game
        t = self.T(table)
        role = g.roles[pid]
        lines = [f"## You are **{self.role_name(table, role)}**",
                 f"Team: **{t[g.party_of(pid) + '_party']}s**"]
        known = g.knowledge(pid)
        if role == "blue":
            lines.append(f"Pass {E.BLUE_TO_WIN} {t['blue_policy']} policies, or "
                         f"{t['kill_verb']} {t['boss_role']}.")
        else:
            lines.append(f"Pass {E.RED_TO_WIN} {t['red_policy']} policies, or get {t['boss_role']} "
                         f"elected {t['chancellor']} after {E.BOSS_DANGER} {t['red_policy']} policies.")
        if known:
            lines.append("**Your teammates:**")
            for p, r in known:
                lines.append(f"• {table.name(p)} — {self.role_name(table, r)}")
        elif role == "boss":
            lines.append("You don't know who your teammates are. They know you.")
        lines.append("\n_Keep this secret. Use `/%s role` any time to see it again._" % COMMAND_GROUP)
        return "\n".join(lines)

    def notes_text(self, table: Table, pid: int) -> str:
        g: SecretGovGame = table.game
        out = []
        for entry in g.private_log.get(pid, []):
            if entry[0] == "peek":
                out.append("Peek (top of deck first): " + ", ".join(self.policy(table, c) for c in entry[1]))
            elif entry[0] == "investigate":
                out.append(f"Inspected {table.name(entry[1])}: "
                           f"**{self.T(table)[entry[2] + '_party']}**")
        return "\n".join(out) or "You have no private information yet."

    # ------------------------------------------------------------ prompts
    async def post_prompt(self, table: Table):
        """Post the message asking the right person to act for the current phase."""
        g: SecretGovGame = table.game
        t = self.T(table)
        ch = await self.channel(table)
        ui = self.ui
        if g.phase == E.NOMINATE:
            opts = [(table.name(p), str(p)) for p in g.eligible_chancellors()]
            sel = ui.select(table, "nominate", opts, f"Choose a {t['chancellor']}",
                            arg=f"r{g.round}")
            await ch.send(f"**Round {g.round}.** {mention(g.president)}, you are {t['president']}. "
                          f"Nominate a {t['chancellor']}.", view=ui.view(sel))
        elif g.phase == E.VOTE:
            msg = await ch.send(self.vote_text(table), view=ui.view(
                ui.button(table, t["yes"], "vote", f"y_r{g.round}", discord.ButtonStyle.success),
                ui.button(table, t["no"], "vote", f"n_r{g.round}", discord.ButtonStyle.danger)))
            table.msgs["vote"] = msg.id
        elif g.phase == E.LEG_PRES:
            await ch.send(f"{mention(g.president)}, draw your three policies and discard one.",
                          view=ui.view(ui.button(table, "Open my hand", "hand", f"r{g.round}",
                                                 discord.ButtonStyle.primary, "🃏")))
        elif g.phase == E.LEG_CHAN:
            extra = " Veto is available." if g.veto_available() else ""
            await ch.send(f"{mention(g.chancellor)}, you received two policies. Enact one.{extra}",
                          view=ui.view(ui.button(table, "Open my hand", "hand", f"r{g.round}",
                                                 discord.ButtonStyle.primary, "🃏")))
        elif g.phase == E.VETO:
            await ch.send(f"{mention(g.president)}, the {t['chancellor']} wants to veto this agenda. "
                          "Do you agree?",
                          view=ui.view(
                              ui.button(table, "Agree to veto", "veto_answer", f"y_r{g.round}",
                                        discord.ButtonStyle.danger),
                              ui.button(table, "Refuse", "veto_answer", f"n_r{g.round}",
                                        discord.ButtonStyle.secondary)))
        elif g.phase == E.POWER:
            pname = t["power_" + g.pending_power]
            if g.pending_power == E.PEEK:
                await ch.send(f"**{pname}.** {mention(g.president)}, look at the top three policies.",
                              view=ui.view(ui.button(table, "Look at the top 3", "peek",
                                                     f"r{g.round}", discord.ButtonStyle.primary, "👁️")))
            else:
                opts = [(table.name(p), str(p)) for p in g.power_targets()]
                sel = ui.select(table, "power", opts, f"{pname}: choose a player", arg=f"r{g.round}")
                await ch.send(f"**{pname}.** {mention(g.president)}, choose a player.",
                              view=ui.view(sel))

    def vote_text(self, table: Table) -> str:
        g: SecretGovGame = table.game
        t = self.T(table)
        waiting = [table.name(p) for p in g.alive if p not in g.votes]
        return (f"🗳️ **Vote:** {t['president']} {mention(g.president)} with "
                f"{t['chancellor']} {mention(g.chancellor)}\n"
                f"Voted {len(g.votes)}/{len(g.alive)}. You can change your vote until everyone has voted."
                + (f"\nWaiting on: {', '.join(waiting)}" if waiting else ""))

    async def narrate(self, table: Table, events: list[E.Event]):
        g: SecretGovGame = table.game
        t = self.T(table)
        ch = await self.channel(table)
        lines: list[str] = []
        board_after = False
        for ev in events:
            d = ev.data
            if ev.private_to is not None:
                continue
            k = ev.kind
            if k == "vote_result":
                ys = [table.name(p) for p, v in d["votes"].items() if v]
                ns = [table.name(p) for p, v in d["votes"].items() if not v]
                verdict = "**passes**" if d["passed"] else "**fails**"
                lines.append(f"The vote {verdict}.\n{t['yes']}: {', '.join(ys) or '—'}\n"
                             f"{t['no']}: {', '.join(ns) or '—'}")
            elif k == "tracker":
                lines.append(f"Failed governments: {d['value']}/{E.CHAOS_AT}.")
            elif k == "chaos":
                lines.append(f"🌪️ {t['chaos']}")
            elif k == "enacted":
                how = "forced through by chaos" if d["chaos"] else "enacted"
                lines.append(f"📜 A **{self.policy(table, d['policy'])}** policy is {how}.")
                board_after = True
            elif k == "reshuffle":
                lines.append("🔀 The discard pile is shuffled back into the deck.")
            elif k == "not_boss":
                lines.append(f"✅ {table.name(d['chancellor'])} is confirmed **not** {t['boss_role']}.")
            elif k == "veto_unlocked":
                lines.append("🛑 Veto power is now unlocked.")
            elif k == "investigated":
                lines.append(f"🔍 {table.name(d['president'])} inspected {table.name(d['target'])}'s loyalty.")
            elif k == "peek_done":
                lines.append(f"👁️ {table.name(d['president'])} looked at the top three policies.")
            elif k == "special_election":
                lines.append(f"🗳️ {table.name(d['president'])} named {table.name(d['target'])} the next "
                             f"{t['president']}. After that government, the turn passes to the player after "
                             f"{table.name(d['president'])} as normal.")
            elif k == "killed":
                lines.append(f"💀 {table.name(d['president'])} {t['killed_verb']} {table.name(d['target'])}. "
                             f"They are out of the game and may not speak about it.")
            elif k == "veto_proposed":
                lines.append(f"🛑 {table.name(d['chancellor'])} proposes a veto.")
            elif k == "veto_accepted":
                lines.append("🛑 Veto accepted. Both policies are discarded.")
            elif k == "veto_refused":
                lines.append(f"The {t['president']} refuses the veto. "
                             f"{table.name(d['chancellor'])} must enact a policy.")
            elif k == "game_over":
                await self.post_game_over(table, ch, lines)
                return
        if lines:
            await ch.send("\n".join(lines))
        if board_after:
            await ch.send(embed=self.board_embed(table))

    async def post_game_over(self, table: Table, ch, lines: list[str]):
        g: SecretGovGame = table.game
        t = self.T(table)
        reason = {
            "policies": "by passing enough policies",
            "boss_elected": f"by electing {t['boss_role']} as {t['chancellor']}",
            "boss_killed": f"because {t['boss_role']} was {t['killed_verb']}",
        }[g.win_reason]
        winner = t[g.winner + "_party"] + "s"
        lines.append(f"# 🏆 The {winner} win {reason}!")
        reveal = "\n".join(f"• {table.name(p)} — {self.role_name(table, g.roles[p])}" for p in g.seats)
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
        # ---------------- lobby
        if act in ("join", "leave", "start", "cancel"):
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
            elif act == "cancel":
                if not core.is_moderator(interaction, table):
                    raise GameError("Only the host can cancel.")
                self.store.delete(table.channel_id)
                return await interaction.response.edit_message(content="Game cancelled.",
                                                               embed=None, view=None)
            elif act == "start":
                if not core.is_moderator(interaction, table):
                    raise GameError("Only the host can start the game.")
                if len(table.lobby) < core.MIN_PLAYERS:
                    raise GameError(f"Need at least {core.MIN_PLAYERS} players.")
                table.game = SecretGovGame(table.lobby)
                self.store.save(table)
                await interaction.response.edit_message(view=None)
                return await self.announce_start(table)
            self.store.save(table)
            return await interaction.response.edit_message(embed=self.lobby_embed(table))

        g: SecretGovGame = table.game
        if g is None:
            raise GameError("The game hasn't started.")
        if act == "role":
            if uid not in g.roles:
                raise GameError("You're not in this game.")
            return await reply_ephemeral(interaction, self.role_text(table, uid))

        if uid not in g.roles:
            raise GameError("You're not in this game.")
        rtag = f"r{g.round}"
        events: list[E.Event] = []
        step_before = self.step_key(g)

        if act == "nominate":
            if arg != rtag:
                raise GameError("That nomination menu is out of date.")
            events = g.nominate(uid, int(values[0]))
            await interaction.response.edit_message(
                content=f"{table.name(uid)} nominated {table.name(int(values[0]))}.", view=None)
        elif act == "vote":
            choice, tag = arg.split("_")
            if tag != rtag:
                raise GameError("That vote is closed.")
            events = g.vote(uid, choice == "y")
            t = self.T(table)
            if g.phase == E.VOTE:
                await interaction.response.send_message(
                    f"You voted **{t['yes'] if choice == 'y' else t['no']}**.", ephemeral=True)
                try:
                    await interaction.message.edit(content=self.vote_text(table))
                except discord.HTTPException:
                    pass
            else:
                await interaction.response.edit_message(content="🗳️ Voting closed.", view=None)
        elif act == "hand":
            if arg != rtag:
                raise GameError("That hand is out of date.")
            return await self.show_hand(interaction, table)
        elif act == "discard":
            i, tag = arg.split("_")
            if tag != rtag:
                raise GameError("That hand is out of date.")
            discarded = g.pres_hand[int(i)] if g.phase == E.LEG_PRES and int(i) < len(g.pres_hand) else None
            events = g.president_discard(uid, int(i))
            await interaction.response.edit_message(
                content=f"You discarded {self.policy(table, discarded)} and passed "
                        f"{', '.join(self.policy(table, c) for c in g.chan_hand)} on.", view=None)
        elif act == "enact":
            i, tag = arg.split("_")
            if tag != rtag:
                raise GameError("That hand is out of date.")
            events = g.chancellor_enact(uid, int(i))
            await interaction.response.edit_message(content="Policy enacted.", view=None)
        elif act == "veto":
            if arg != rtag:
                raise GameError("That hand is out of date.")
            events = g.propose_veto(uid)
            await interaction.response.edit_message(content="You proposed a veto.", view=None)
        elif act == "veto_answer":
            choice, tag = arg.split("_")
            if tag != rtag:
                raise GameError("That veto is closed.")
            events = g.answer_veto(uid, choice == "y")
            await interaction.response.edit_message(view=None)
        elif act == "peek":
            if arg != rtag:
                raise GameError("That's out of date.")
            events = g.peek(uid)
            cards = next(e for e in events if e.kind == "peek_result").data["cards"]
            await interaction.response.send_message(
                "Top three policies (top first): " + ", ".join(self.policy(table, c) for c in cards)
                + f"\n_Saved to `/{COMMAND_GROUP} notes`._", ephemeral=True)
            await interaction.message.edit(view=None)
        elif act == "power":
            if arg != rtag:
                raise GameError("That menu is out of date.")
            target = int(values[0])
            events = g.use_power(uid, target)
            res = [e for e in events if e.kind == "investigate_result"]
            if res:
                party = self.T(table)[res[0].data["party"] + "_party"]
                await interaction.response.send_message(
                    f"🔍 {table.name(target)} belongs to the **{party}s**.\n"
                    f"_Saved to `/{COMMAND_GROUP} notes`. You may share this or lie about it._",
                    ephemeral=True)
                await interaction.message.edit(view=None)
            else:
                await interaction.response.edit_message(view=None)
        else:
            raise GameError("Unknown action.")

        self.store.save(table)
        await self.narrate(table, events)
        if g.phase != E.OVER and self.step_key(g) != step_before:
            await self.post_prompt(table)
            self.store.save(table)

    @staticmethod
    def step_key(g: SecretGovGame):
        """Changes whenever someone new needs to be prompted."""
        return (g.phase, g.round, g.president, g.pending_power)

    async def show_hand(self, interaction: discord.Interaction, table: Table):
        g: SecretGovGame = table.game
        uid = interaction.user.id
        t = self.T(table)
        rtag = f"r{g.round}"
        if g.phase == E.LEG_PRES and uid == g.president:
            items = [self.ui.button(table, f"Discard {t[c + '_policy']}", "discard", f"{i}_{rtag}",
                                    emoji=t[c + "_emoji"]) for i, c in enumerate(g.pres_hand)]
            await interaction.response.send_message(
                "Your hand: " + ", ".join(self.policy(table, c) for c in g.pres_hand)
                + "\nChoose one to **discard**. The other two go to the "
                + t["chancellor"] + ".", view=self.ui.view(*items), ephemeral=True)
        elif g.phase == E.LEG_CHAN and uid == g.chancellor:
            items = [self.ui.button(table, f"Enact {t[c + '_policy']}", "enact", f"{i}_{rtag}",
                                    emoji=t[c + "_emoji"], style=discord.ButtonStyle.primary)
                     for i, c in enumerate(g.chan_hand)]
            if g.veto_available():
                items.append(self.ui.button(table, "Propose veto", "veto", rtag,
                                            discord.ButtonStyle.danger, "🛑"))
            await interaction.response.send_message(
                "Your hand: " + ", ".join(self.policy(table, c) for c in g.chan_hand)
                + "\nChoose one to **enact**.", view=self.ui.view(*items), ephemeral=True)
        else:
            raise GameError("You don't have a hand right now.")

    # ------------------------------------------------------------ start
    def lobby_embed(self, table: Table) -> discord.Embed:
        t = self.T(table)
        return core.lobby_embed(table, f"🏛️ {t['title']} — lobby", t["blurb"],
                                extra=f"Theme: `{table.theme}`")

    def lobby_view(self, table: Table) -> discord.ui.View:
        ui = self.ui
        return ui.view(ui.button(table, "Join", "join", style=discord.ButtonStyle.success),
                       ui.button(table, "Leave", "leave"),
                       ui.button(table, "Start", "start", style=discord.ButtonStyle.primary),
                       ui.button(table, "Cancel", "cancel", style=discord.ButtonStyle.danger))

    async def announce_start(self, table: Table):
        g: SecretGovGame = table.game
        t = self.T(table)
        ch = await self.channel(table)
        n_blue, n_red = E.ROLE_COUNTS[g.n_players]
        boss_note = (f"{t['boss_role']} knows the {t['red_party']}"
                     if g.n_players <= 6 else f"{t['boss_role']} does not know the {t['red_party']}s")
        await ch.send(
            f"# 🏛️ {t['title']} begins!\n"
            f"{' '.join(mention(p) for p in g.seats)}\n"
            f"{g.n_players} players: {n_blue} {t['blue_role']}s, {n_red} {t['red_role']}"
            f"{'s' if n_red > 1 else ''} and {t['boss_role']}. The {t['red_party']}s know each "
            f"other; {boss_note}.\n**Everyone: press the button to see your secret role.**",
            view=self.ui.view(self.ui.button(table, "See my role", "role",
                                             style=discord.ButtonStyle.primary, emoji="🎭")),
            embed=self.board_embed(table))
        await self.post_prompt(table)
        self.store.save(table)

    # ------------------------------------------------------------ commands
    group = app_commands.Group(name=COMMAND_GROUP, description="Hidden-government social deduction game")

    async def theme_autocomplete(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=f"{k} — {v['title']}"[:100], value=k)
                for k, v in self.themes.items() if current.lower() in k.lower()][:25]

    @group.command(name="new", description="Open a lobby in this channel")
    @app_commands.describe(theme="Name set to use (default: council)")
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
            self.store.save(table)
            await interaction.response.send_message(embed=self.lobby_embed(table),
                                                    view=self.lobby_view(table))

    @group.command(name="role", description="See your secret role (only you can see it)")
    async def role(self, interaction: discord.Interaction):
        table = self.store.get(interaction.channel_id)
        if not table or not table.started or interaction.user.id not in table.game.roles:
            return await reply_ephemeral(interaction, "You're not in a running game in this channel.")
        await reply_ephemeral(interaction, self.role_text(table, interaction.user.id))

    @group.command(name="notes", description="Your private info: inspections and peeks")
    async def notes(self, interaction: discord.Interaction):
        table = self.store.get(interaction.channel_id)
        if not table or not table.started or interaction.user.id not in table.game.roles:
            return await reply_ephemeral(interaction, "You're not in a running game in this channel.")
        await reply_ephemeral(interaction, self.notes_text(table, interaction.user.id))

    @group.command(name="board", description="Show the board and seating")
    async def board(self, interaction: discord.Interaction):
        table = self.store.get(interaction.channel_id)
        if not table or not table.started:
            return await reply_ephemeral(interaction, "No running game in this channel.")
        await interaction.response.send_message(embed=self.board_embed(table))

    @group.command(name="history", description="Every government so far")
    async def history(self, interaction: discord.Interaction):
        table = self.store.get(interaction.channel_id)
        if not table or not table.started:
            return await reply_ephemeral(interaction, "No running game in this channel.")
        t = self.T(table)
        rows = []
        for h in table.game.history:
            if h.get("chaos"):
                rows.append(f"R{h['round']}: chaos → {self.policy(table, h['policy'])}")
                continue
            gov = f"{table.name(h['president'])} + {table.name(h['chancellor'])}"
            if h.get("rejected"):
                rows.append(f"R{h['round']}: {gov} — rejected")
            elif h.get("vetoed"):
                rows.append(f"R{h['round']}: {gov} — vetoed")
            else:
                rows.append(f"R{h['round']}: {gov} → {self.policy(table, h['policy'])}")
        await reply_ephemeral(interaction, "\n".join(rows[-40:]) or "Nothing yet.")

    @group.command(name="prompt", description="Re-post the current 'whose turn' message")
    async def prompt(self, interaction: discord.Interaction):
        table = self.store.get(interaction.channel_id)
        if not table or not table.started:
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
            table = self.store.get(interaction.channel_id)
            if not table or not table.started:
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
                f"🔁 {mention(new.id)} replaces {table.name(old.id)}. {mention(new.id)}, use "
                f"`/{COMMAND_GROUP} role` and `/{COMMAND_GROUP} notes` to catch up.")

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
                reveal = "\n" + "\n".join(f"• {table.name(p)} — {self.role_name(table, r)}"
                                          for p, r in table.game.roles.items())
            self.store.delete(interaction.channel_id)
            await interaction.response.send_message("Game ended by the host." + reveal)


def rules_text(t: dict) -> str:
    B, R, H = t["blue_party"], t["red_party"], t["boss_role"]
    P, C = t["president"], t["chancellor"]
    bp, rp = t["blue_policy"], t["red_policy"]
    text = f"""## {t['title']} — how to play
**Teams.** Most players are {B}s. A hidden minority are {R}s, and one of them is {H}. The {R}s know each other. With 5–6 players {H} also knows the {R}; with 7+ {H} plays blind.

**Winning.** {B}s win with 5 {bp} policies or by {t['killing_verb']} {H}. {R}s win with 6 {rp} policies, or by electing {H} as {C} once 3 {rp} policies are down.

**Each round**
1. The {P} (rotating around the table) nominates a {C}. The last elected {P} and {C} can't be nominated (with 5 players left, only the last {C} is blocked).
2. Everyone votes {t['yes']} or {t['no']}. A strict majority elects the pair. Three failed governments in a row force the top policy into effect.
3. The {P} draws 3 policies, discards 1 secretly, and passes 2. The {C} enacts 1. Table talk is allowed, lying is allowed, showing your hand is not.

**Powers.** Some {rp} policies give the {P} a power: inspect a player's team, look at the top 3 policies, choose the next {P}, or {t['kill_verb']} a player. The board shows which slots carry powers for your player count. After 5 {rp} policies the {C} may propose a veto; if the {P} agrees, both cards are discarded and it counts as a failed government.

The deck has 6 {bp} and 11 {rp} policies.
Commands: `/{COMMAND_GROUP} role`, `notes`, `board`, `history`, `prompt`, `replace`, `end`."""
    if t.get("attribution"):
        text += f"\n\n_{t['attribution']}_"
    text += ("\n\n_Rules adapted from Secret Hitler (Goat, Wolf, & Cabbage), CC BY-NC-SA 4.0: "
             "https://creativecommons.org/licenses/by-nc-sa/4.0/ — rewritten and changed for Discord. "
             "Not affiliated with or endorsed by the publisher._")
    return text


async def setup(bot: commands.Bot):
    await bot.add_cog(SecretGovCog(bot))
