"""Discord front end for Secret Hitler, on top of the shared BaseGameCog.

Everything private (role cards, policy hands, investigation results, peeks) is shown
with ephemeral messages, with durable copies by DM / player room.
"""
from __future__ import annotations

import re
import time
from collections import Counter
from typing import Optional

import discord
from discord import app_commands

from .. import timeparse
from ..base import NO_MENTIONS, BaseGameCog, Guard
from ..core import HIDDEN, MAJORITY, GameError, Table, mention, reply_ephemeral
from . import engine as E
from .names import NAMES
from .engine import SecretHitlerGame

POWER_ICON = {E.INVESTIGATE: "🔍", E.PEEK: "👁️", E.SPECIAL: "🗳️", E.KILL: "💀", None: "⬛"}


class SecretHitlerCog(BaseGameCog):
    GAME_KEY = "secret_hitler"
    PREFIX = "sh"
    COMMAND_GROUP = "sh"
    N = NAMES
    TEAM_NAMES = ("Liberals", "Fascists")
    ICON = "🏛️"
    ENGINE = SecretHitlerGame
    HAS_DEATHS = True
    GAME_DESCRIPTION = "Secret Hitler"

    # ================================================================ small helpers
    def policy(self, table: Table, p: str) -> str:
        t = self.N
        return f"{t[p + '_emoji']} {t[p + '_policy']}"

    def role_name(self, table: Table, role: str) -> str:
        return self.N[f"{role}_role"]

    def initials(self, table: Table) -> dict[str, str]:
        t = self.N
        b, r = t["liberal_policy"][:1].upper(), t["fascist_policy"][:1].upper()
        if b == r:
            b, r = "B", "R"
        return {"liberal": b, "fascist": r}

    # ================================================================ base hooks
    def make_game(self, table: Table):
        return SecretHitlerGame(table.lobby)

    def step_key(self, g) -> list:
        return [g.phase, g.round, g.president, g.pending_power]

    def alive_ids(self, table: Table) -> list[int]:
        return list(table.game.alive)

    def dead_in(self, table: Table, events) -> list[int]:
        return [e.data["target"] for e in events if e.kind in ("killed", "modkilled")]

    def team_of_seat(self, table: Table, uid: int) -> str:
        return MAJORITY if table.game.roles[uid] == "liberal" else HIDDEN

    def team_chat_members(self, table: Table) -> list[int]:
        # The hitler never joins: in larger games they don't know their team, and per the
        # host's ruling they're left out at every player count.
        return [p for p in table.game.seats if table.game.roles[p] == "fascist"]

    def team_chat_name(self, table: Table) -> str:
        return re.sub(r"[^a-z0-9-]+", "-", self.N["fascist_party"].lower()) + "-chat"

    def team_label(self, table: Table, team: str) -> str:
        t = self.N
        return t["liberal_party"] + "s" if team == MAJORITY else t["fascist_party"] + "s"

    def waiting_on(self, table: Table) -> list[int]:
        g = table.game
        if g.phase == E.VOTE:
            return [p for p in g.alive if p not in g.votes]
        if g.phase == E.LEG_CHAN:
            return [g.chancellor]
        return [g.president]

    def step_label(self, table: Table) -> str:
        g, t = table.game, self.N
        return {
            E.NOMINATE: f"The {t['president']}'s nomination",
            E.VOTE: "The vote",
            E.LEG_PRES: f"The {t['president']}'s discard",
            E.LEG_CHAN: f"The {t['chancellor']}'s policy",
            E.VETO: f"The {t['president']}'s veto answer",
            E.POWER: f"The {t['president']}'s power",
        }.get(g.phase, "This step")

    def vote_step_id(self, g) -> str:
        return f"r{g.round}"

    def is_voting(self, g) -> bool:
        return g.phase == E.VOTE

    def can_vote(self, g, uid: int) -> bool:
        return uid in g.alive

    def vote_words(self, table: Table):
        t = self.N
        norm = lambda w: re.sub(r"[^\w\s]", "", w).strip().lower()  # noqa: E731
        return {norm(t["yes"]), "yes"}, {norm(t["no"]), "no"}

    def result_text(self, table: Table) -> str:
        g = table.game
        return f"{g.winner}:{g.win_reason}"

    def private_text(self, table: Table, ev) -> str:
        if ev.kind == "investigate_result":
            party = self.N[ev.data["party"] + "_party"]
            return f"🔍 {table.name(ev.data['target'])} belongs to the **{party}s**."
        if ev.kind == "peek_result":
            return "👁️ Top three policies (top first): " + ", ".join(self.policy(table, c) for c in ev.data["cards"])
        return ""

    # ================================================================ text
    def board_embed(self, table: Table, title: Optional[str] = None) -> discord.Embed:
        g: SecretHitlerGame = table.game
        t = self.N
        liberal = t["liberal_emoji"] * g.liberal_enacted + "⬜" * (E.LIBERAL_TO_WIN - g.liberal_enacted)
        powers = E.power_table(g.n_players)
        fascist = "".join(t["fascist_emoji"] if i < g.fascist_enacted else POWER_ICON[powers[i]]
                      for i in range(E.FASCIST_TO_WIN - 1))
        fascist += t["fascist_emoji"] if g.fascist_enacted >= E.FASCIST_TO_WIN else "🏁"
        tracker = "●" * g.election_tracker + "○" * (E.CHAOS_AT - g.election_tracker)
        e = discord.Embed(title=title or t["title"], color=0x2B2D31)
        e.add_field(name=f"{t['liberal_policy']} track ({g.liberal_enacted}/{E.LIBERAL_TO_WIN})", value=liberal, inline=False)
        e.add_field(name=f"{t['fascist_policy']} track ({g.fascist_enacted}/{E.FASCIST_TO_WIN})",
                    value=fascist + f"\n🔍 inspect · 👁️ peek · 🗳️ special · 💀 {t['power_kill'].lower()}",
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
            if p == g.last_chancellor or (p == g.last_president and len(g.alive) > 5):
                tags.append("term-limited")
            if p in table.needs_replacement:
                tags.append("needs a sub")
            seats.append(table.name(p) + (f" — {', '.join(tags)}" if tags else ""))
        e.add_field(name="Seating (turn order)", value="\n".join(seats), inline=False)
        if g.fascist_enacted >= E.HITLER_DANGER and g.phase != E.OVER:
            e.add_field(name="⚠️ Danger", value=f"Electing {t['hitler_role']} as {t['chancellor']} now wins "
                        f"the game for the {t['fascist_party']}s.", inline=False)
        if g.fascist_enacted >= E.VETO_UNLOCK and g.phase != E.OVER:
            e.add_field(name="Veto", value="Veto power is unlocked.", inline=False)
        if table.deadline and g.phase != E.OVER:
            e.add_field(name="Deadline", value=f"{self.step_label(table)}: {self.deadline_line(table)}", inline=False)
        if t.get("attribution"):
            e.set_footer(text=t["attribution"])
        return e

    def role_text(self, table: Table, uid: int) -> str:
        g: SecretHitlerGame = table.game
        t = self.N
        role = g.roles[uid]
        lines = [f"## You are **{self.role_name(table, role)}**",
                 f"Team: **{t[g.party_of(uid) + '_party']}s**"]
        if role == "liberal":
            lines.append(f"Pass {E.LIBERAL_TO_WIN} {t['liberal_policy']} policies, or {t['kill_verb']} {t['hitler_role']}.")
        else:
            lines.append(f"Pass {E.FASCIST_TO_WIN} {t['fascist_policy']} policies, or get {t['hitler_role']} elected "
                         f"{t['chancellor']} after {E.HITLER_DANGER} {t['fascist_policy']} policies.")
        known = g.knowledge(uid)
        if known:
            lines.append("**Your teammates:**")
            lines += [f"• {table.name(p)} — {self.role_name(table, r)}" for p, r in known]
        elif role == "hitler":
            lines.append("You don't know who your teammates are. They know you.")
        if role == "fascist" and "team" in table.channels:
            lines.append(f"Your team chat: <#{table.channels['team']}> ({t['hitler_role']} isn't in it).")
        lines.append(f"\n_Keep this secret. `/{self.COMMAND_GROUP} role` shows it again._")
        return "\n".join(lines)

    def info_text(self, table: Table, uid: int) -> str:
        g: SecretHitlerGame = table.game
        out = []
        for entry in g.private_log.get(uid, []):
            if entry[0] == "peek":
                out.append("👁️ Peek (top first): " + ", ".join(self.policy(table, c) for c in entry[1]))
            elif entry[0] == "investigate":
                out.append(f"🔍 {table.name(entry[1])}: **{self.N[entry[2] + '_party']}**")
        return "\n".join(out) or "You have no private results yet."

    def start_text(self, table: Table) -> str:
        g, t = table.game, self.N
        n_liberal, n_fascist = E.ROLE_COUNTS[g.n_players]
        hitler_note = (f"{t['hitler_role']} knows the {t['fascist_party']}" if g.n_players <= 6
                     else f"{t['hitler_role']} does not know the {t['fascist_party']}s")
        return (f"# {self.ICON} {t['title']} begins!\n{' '.join(mention(p) for p in g.seats)}\n"
                f"{g.n_players} players: {n_liberal} {t['liberal_role']}s, {n_fascist} {t['fascist_role']}"
                f"{'s' if n_fascist > 1 else ''} and {t['hitler_role']}. The {t['fascist_party']}s know each other; "
                f"{hitler_note}.\n**Everyone: press the button to see your secret role.**")

    def overview_text(self, table: Table) -> str:
        g = table.game
        return "\n".join(f"• {table.name(p)} — {self.role_name(table, g.roles[p])}" for p in g.seats)

    def reveal_lines(self, table: Table) -> str:
        g = table.game
        return "\n".join(f"• {table.name(p)} — {self.role_name(table, g.roles[p])}"
                         + ("" if p in g.alive else " ☠️") for p in g.seats)

    def rules_text(self, table: Optional[Table]) -> str:
        return rules_text(self.N)

    def vote_text(self, table: Table) -> str:
        g, t = table.game, self.N
        waiting = [table.name(p) for p in g.alive if p not in g.votes]
        return (f"🗳️ **Vote:** {t['president']} {mention(g.president)} with {t['chancellor']} "
                f"{mention(g.chancellor)}\nVoted {len(g.votes)}/{len(g.alive)}. You can change your vote "
                "until everyone has voted." + (f"\nWaiting on: {', '.join(waiting)}" if waiting else "")
                + (f"\n{self.deadline_line(table)}" if table.deadline else ""))

    # ================================================================ prompts
    async def post_prompt(self, table: Table):
        g: SecretHitlerGame = table.game
        t, ui = self.N, self.ui
        dl = f"\n{self.deadline_line(table)}" if table.deadline else ""
        if g.phase == E.NOMINATE:
            opts = [(table.name(p), str(p)) for p in g.eligible_chancellors()]
            sel = ui.select(table, "nominate", opts, f"Choose a {t['chancellor']}", arg=f"r{g.round}")
            await self.post(table, f"**Round {g.round}.** {mention(g.president)}, you are {t['president']}. "
                                   f"Nominate a {t['chancellor']}.{dl}", view=ui.view(sel))
        elif g.phase == E.VOTE:
            msg = await self.post(table, self.vote_text(table), view=ui.view(
                ui.button(table, t["yes"], "vote", f"y_r{g.round}", discord.ButtonStyle.success),
                ui.button(table, t["no"], "vote", f"n_r{g.round}", discord.ButtonStyle.danger)))
            if msg:
                table.msgs["vote"] = msg.id
        elif g.phase == E.LEG_PRES:
            await self.post(table, f"{mention(g.president)}, draw your three policies and discard one.{dl}",
                            view=ui.view(ui.button(table, "Open my hand", "hand", f"r{g.round}",
                                                   discord.ButtonStyle.primary, "🃏")))
        elif g.phase == E.LEG_CHAN:
            extra = " Veto is available." if g.veto_available() else ""
            await self.post(table, f"{mention(g.chancellor)}, you received two policies. Enact one.{extra}{dl}",
                            view=ui.view(ui.button(table, "Open my hand", "hand", f"r{g.round}",
                                                   discord.ButtonStyle.primary, "🃏")))
        elif g.phase == E.VETO:
            await self.post(table, f"{mention(g.president)}, the {t['chancellor']} wants to veto this agenda. "
                                   f"Do you agree?{dl}",
                            view=ui.view(ui.button(table, "Agree to veto", "veto_answer", f"y_r{g.round}",
                                                   discord.ButtonStyle.danger),
                                         ui.button(table, "Refuse", "veto_answer", f"n_r{g.round}")))
        elif g.phase == E.POWER:
            pname = t["power_" + g.pending_power]
            if g.pending_power == E.PEEK:
                await self.post(table, f"**{pname}.** {mention(g.president)}, look at the top three policies.{dl}",
                                view=ui.view(ui.button(table, "Look at the top 3", "peek", f"r{g.round}",
                                                       discord.ButtonStyle.primary, "👁️")))
            else:
                opts = [(table.name(p), str(p)) for p in g.power_targets()]
                sel = ui.select(table, "power", opts, f"{pname}: choose a player", arg=f"r{g.round}")
                await self.post(table, f"**{pname}.** {mention(g.president)}, choose a player.{dl}",
                                view=ui.view(sel))

    # ================================================================ narration
    async def narrate(self, table: Table, events: list):
        g: SecretHitlerGame = table.game
        t = self.N
        lines: list[str] = []
        pin = False
        board_after = False
        step_names = {E.NOMINATE: "nominate", E.LEG_PRES: "discard", E.LEG_CHAN: "enact a policy",
                      E.VETO: "answer the veto", E.POWER: "use their power"}
        for ev in events:
            if ev.private_to is not None:
                continue
            d, k = ev.data, ev.kind
            if k == "timeout":
                if d["step"] == E.VOTE:
                    if d["missing"]:
                        lines.append("⏰ Voting time is up. Counted as " + t["no"] + ": "
                                     + ", ".join(table.name(p) for p in d["missing"]) + ".")
                    else:
                        lines.append("⏰ Voting time is up.")
                elif d["step"] == E.NOMINATE:
                    lines.append(f"⏰ {table.name(d['player'])} didn't nominate in time. The presidency "
                                 "passes and it counts as a failed government.")
                else:
                    lines.append(f"⏰ {table.name(d['player'])} didn't {step_names[d['step']]} in time, so the "
                                 "bot did it for them" + (" at random." if d["step"] in (E.LEG_PRES, E.LEG_CHAN, E.POWER) else "."))
            elif k == "vote_result":
                ys = [table.name(p) for p, v in d["votes"].items() if v]
                ns = [table.name(p) for p, v in d["votes"].items() if not v]
                verdict = "**passes**" if d["passed"] else "**fails**"
                lines.append(f"The vote on {table.name(d['president'])} + {table.name(d['chancellor'])} {verdict}.\n"
                             f"{t['yes']}: {', '.join(ys) or '—'}\n{t['no']}: {', '.join(ns) or '—'}")
            elif k == "tracker":
                lines.append(f"Failed governments: {d['value']}/{E.CHAOS_AT}.")
            elif k == "chaos":
                lines.append(f"🌪️ {t['chaos']}")
            elif k == "enacted":
                how = "forced through by chaos" if d["chaos"] else "enacted"
                lines.append(f"📜 A **{self.policy(table, d['policy'])}** policy is {how}.")
                board_after = pin = True
            elif k == "reshuffle":
                lines.append("🔀 The discard pile is shuffled back into the deck.")
            elif k == "not_hitler":
                lines.append(f"✅ {table.name(d['chancellor'])} is confirmed **not** {t['hitler_role']}.")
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
                pin = True
            elif k == "killed":
                lines.append(f"💀 {table.name(d['president'])} {t['killed_verb']} {table.name(d['target'])}. "
                             "They are out of the game and may not speak about it.")
                pin = True
            elif k == "modkilled":
                lines.append(f"🚫 The host removed {table.name(d['target'])} from the game.")
                pin = True
                if d["hitler"]:
                    await self.tell_host(table, f"{' '.join(mention(u) for u in table.host_ids())} The player you "
                                         f"removed was {t['hitler_role']}. The game doesn't decide this for you: "
                                         f"use `/{self.COMMAND_GROUP} host end` with the winner your rules call for.")
            elif k == "veto_proposed":
                lines.append(f"🛑 {table.name(d['chancellor'])} proposes a veto.")
            elif k == "veto_accepted":
                lines.append("🛑 Veto accepted. Both policies are discarded.")
            elif k == "veto_refused":
                lines.append(f"The {t['president']} refuses the veto. {table.name(d['chancellor'])} must enact a policy.")
            elif k == "game_over":
                await self.post_game_over(table, lines)
                return
        if lines:
            await self.post(table, "\n".join(lines), pin=pin, allowed_mentions=NO_MENTIONS)
        if board_after:
            await self.post(table, embed=self.board_embed(table))

    async def post_game_over(self, table: Table, lines: list[str]):
        g, t = table.game, self.N
        reason = {"policies": "by passing enough policies",
                  "hitler_elected": f"by electing {t['hitler_role']} as {t['chancellor']}",
                  "hitler_killed": f"because {t['hitler_role']} was {t['killed_verb']}"}[g.win_reason]
        lines.append(f"# 🏆 The {t[g.winner + '_party']}s win {reason}!")
        e = self.board_embed(table, title="Final board")
        e.add_field(name="Roles", value=self.reveal_lines(table), inline=False)
        await self.post(table, "\n".join(lines), pin=True, embed=e, allowed_mentions=NO_MENTIONS)

    # ================================================================ buttons
    async def handle_game_component(self, inter, table, act, arg, values):
        g: SecretHitlerGame = table.game
        uid = inter.user.id
        t = self.N
        rtag = f"r{g.round}"
        step_before = self.step_key(g)

        def check(tag):
            if tag != rtag:
                raise GameError("That button is out of date.")

        if act == "nominate":
            check(arg)
            events = g.nominate(uid, int(values[0]))
            await inter.response.edit_message(content=f"{table.name(uid)} nominated {table.name(int(values[0]))}.",
                                              view=None)
            return events, step_before
        if act == "vote":
            choice, tag = arg.split("_")
            check(tag)
            events, step_before = await self.record_vote(table, uid, choice == "y")
            if g.phase == E.VOTE:
                await inter.response.send_message(f"You voted **{t['yes'] if choice == 'y' else t['no']}**.",
                                                  ephemeral=True)
                try:
                    await inter.message.edit(content=self.vote_text(table))
                except discord.HTTPException:
                    pass
            else:
                await inter.response.edit_message(content="🗳️ Voting closed.", view=None)
            return events, step_before
        if act == "hand":
            check(arg)
            await self.show_hand(inter, table)
            return None
        if act == "discard":
            i, tag = arg.split("_")
            check(tag)
            discarded = g.pres_hand[int(i)] if g.phase == E.LEG_PRES and int(i) < len(g.pres_hand) else None
            events = g.president_discard(uid, int(i))
            await inter.response.edit_message(
                content=f"You discarded {self.policy(table, discarded)} and passed "
                        f"{', '.join(self.policy(table, c) for c in g.chan_hand)} on.", view=None)
            return events, step_before
        if act == "enact":
            i, tag = arg.split("_")
            check(tag)
            events = g.chancellor_enact(uid, int(i))
            await inter.response.edit_message(content="Policy enacted.", view=None)
            return events, step_before
        if act == "veto":
            check(arg)
            events = g.propose_veto(uid)
            await inter.response.edit_message(content="You proposed a veto.", view=None)
            return events, step_before
        if act == "veto_answer":
            choice, tag = arg.split("_")
            check(tag)
            events = g.answer_veto(uid, choice == "y")
            await inter.response.edit_message(view=None)
            return events, step_before
        if act == "peek":
            check(arg)
            events = g.peek(uid)
            cards = next(e for e in events if e.kind == "peek_result").data["cards"]
            await inter.response.send_message(
                "Top three policies (top first): " + ", ".join(self.policy(table, c) for c in cards)
                + f"\n_Saved to `/{self.COMMAND_GROUP} info`._", ephemeral=True)
            await inter.message.edit(view=None)
            return events, step_before
        if act == "power":
            check(arg)
            target = int(values[0])
            events = g.use_power(uid, target)
            res = [e for e in events if e.kind == "investigate_result"]
            if res:
                party = t[res[0].data["party"] + "_party"]
                await inter.response.send_message(
                    f"🔍 {table.name(target)} belongs to the **{party}s**.\n_Saved to "
                    f"`/{self.COMMAND_GROUP} info`. You may share this or lie about it._", ephemeral=True)
                await inter.message.edit(view=None)
            else:
                await inter.response.edit_message(view=None)
            return events, step_before
        raise GameError("Unknown action.")

    async def show_hand(self, inter, table: Table):
        g: SecretHitlerGame = table.game
        uid, t, rtag = inter.user.id, self.N, f"r{g.round}"
        if g.phase == E.LEG_PRES and uid == g.president:
            items = [self.ui.button(table, f"Discard {t[c + '_policy']}", "discard", f"{i}_{rtag}",
                                    emoji=t[c + "_emoji"]) for i, c in enumerate(g.pres_hand)]
            await inter.response.send_message(
                "Your hand: " + ", ".join(self.policy(table, c) for c in g.pres_hand)
                + f"\nChoose one to **discard**. The other two go to the {t['chancellor']}.",
                view=self.ui.view(*items), ephemeral=True)
        elif g.phase == E.LEG_CHAN and uid == g.chancellor:
            items = [self.ui.button(table, f"Enact {t[c + '_policy']}", "enact", f"{i}_{rtag}",
                                    emoji=t[c + "_emoji"], style=discord.ButtonStyle.primary)
                     for i, c in enumerate(g.chan_hand)]
            if g.veto_available():
                items.append(self.ui.button(table, "Propose veto", "veto", rtag, discord.ButtonStyle.danger, "🛑"))
            await inter.response.send_message(
                "Your hand: " + ", ".join(self.policy(table, c) for c in g.chan_hand) + "\nChoose one to **enact**.",
                view=self.ui.view(*items), ephemeral=True)
        else:
            raise GameError("You don't have a hand right now.")

    # ================================================================ claims & stats
    def legislative_governments(self, table: Table) -> list[dict]:
        return [h for h in table.game.history
                if not h.get("chaos") and (h.get("policy") or h.get("vetoed"))]

    def claims_board(self, table: Table, history: bool = False) -> str:
        g, t = table.game, self.N
        ini = self.initials(table)
        rows = []
        for h in self.legislative_governments(table):
            r = h["round"]
            pc = table.claims.get(f"government:{r}:{h['president']}")
            cc = table.claims.get(f"government:{r}:{h['chancellor']}")
            outcome = (f"enacted {self.policy(table, h['policy'])}" if h.get("policy") else "vetoed")
            line = (f"**R{r}** {table.name(h['president'])} → {table.name(h['chancellor'])} ({outcome}): "
                    f"{t['president']} {pc['cards'] if pc else '—'}, {t['chancellor']} {cc['cards'] if cc else '—'}")
            flags = []
            if pc and cc and not passable(pc["cards"], cc["cards"]):
                flags.append("claims conflict")
            if cc and h.get("policy") and ini[h["policy"]] not in cc["cards"]:
                flags.append(f"{t['chancellor']}'s claim doesn't include the enacted policy")
            if pc and h.get("policy") and ini[h["policy"]] not in pc["cards"]:
                flags.append(f"{t['president']}'s claim doesn't include the enacted policy")
            if flags:
                line += "  ⚠️ " + "; ".join(flags)
            rows.append(line)
        public_inspections = {(e["president"], e["target"]) for e in table.options.get("inspections", [])}
        for key, c in table.claims.items():
            if key.startswith("inv:"):
                party = t[c["result"] + "_party"]
                line = f"🔍 {table.name(c['uid'])} says {table.name(c['target'])} is **{party}**"
                if (c["uid"], c["target"]) not in public_inspections:
                    line += "  ⚠️ no public record of that inspection"
                rows.append(line)
            elif key.startswith("peek:"):
                line = f"👁️ {table.name(c['uid'])} says the peek showed {c['cards']}"
                if c["uid"] not in table.options.get("peekers", []):
                    line += "  ⚠️ no public record of a peek by them"
                rows.append(line)
            elif key.startswith("note:"):
                rows.append(f"📝 {table.name(c['uid'])}: {c['text']}")
        legend = f"Letters: {ini['liberal']} = {t['liberal_policy']}, {ini['fascist']} = {t['fascist_policy']}. Claims are not checked against the real cards."
        out = "\n".join(rows) or "No claims yet."
        if history and table.claim_log:
            out += "\n\n**Claim history**\n" + "\n".join(
                f"{timeparse.stamp(c['t'], 't')} {table.name(c['uid'])}: {c['text']}" for c in table.claim_log[-30:])
        return out + "\n_" + legend + "_"

    def vote_stats(self, table: Table, full: bool) -> str:
        g, t = table.game, self.N
        rows = []
        for p in g.seats:
            ja = nein = ja_fascist = ja_liberal = ja_veto = ja_team = elections = 0
            for h in g.history:
                if "votes" not in h or p not in h["votes"]:
                    continue
                elections += 1
                v = h["votes"][p]
                if v:
                    ja += 1
                    if h.get("policy") == "fascist":
                        ja_fascist += 1
                    elif h.get("policy") == "liberal":
                        ja_liberal += 1
                    elif h.get("vetoed"):
                        ja_veto += 1
                    if full and any(g.roles.get(x) != "liberal" for x in (h["president"], h["chancellor"])):
                        ja_team += 1
                else:
                    nein += 1
            pct = f"{100 * ja_fascist / (ja_fascist + ja_liberal):.0f}%" if ja_fascist + ja_liberal else "—"
            line = (f"**{table.name(p)}** — {t['yes']} {ja} · {t['no']} {nein} · {t['yes']} on "
                    f"{t['liberal_policy']} {ja_liberal} / {t['fascist_policy']} {ja_fascist} / vetoed {ja_veto} · "
                    f"{t['fascist_policy']} share {pct}")
            if full:
                line += f" · {t['yes']} on governments with a {t['fascist_party']} member: {ja_team}"
                line += f"  _({self.role_name(table, g.roles[p])})_"
            rows.append(line)
        head = ("Votes on every government. 'Share' = enacted " + t["fascist_policy"] + " ÷ all enacted, among "
                "governments the player voted " + t["yes"] + " on.")
        if not full:
            head += " Only public results are used while the game runs."
        return head + "\n" + "\n".join(rows)

    async def table_or_last(self, inter) -> Table:
        """The running game here, or the last finished one (for stats, votes and claims)."""
        t = self.table_in_channel(inter.channel_id)
        if t and t.started:
            return t
        data = await self.store.last_game_in_channel(self.GAME_KEY, inter.channel_id)
        if data and data.get("game"):
            return Table.from_dict(data, self.ENGINE)
        raise GameError("No game has been played in this channel yet.")

    async def apply_events(self, table: Table, events: list, step_before, actor=None):
        # remember public inspections and peeks for the claims board
        for ev in events:
            if ev.kind == "investigated":
                table.options.setdefault("inspections", []).append(
                    {"president": ev.data["president"], "target": ev.data["target"]})
            elif ev.kind == "peek_done":
                table.options.setdefault("peekers", []).append(ev.data["president"])
        await super().apply_events(table, events, step_before, actor)

    # ================================================================ extra commands
    def add_game_commands(self, group: app_commands.Group, host: app_commands.Group):
        cog = self
        G = self.COMMAND_GROUP

        @group.command(name="history", description="Every government so far")
        async def history(inter: discord.Interaction):
            async with Guard(inter):
                table = await cog.table_or_last(inter)
                rows = []
                for h in table.game.history:
                    if h.get("chaos"):
                        rows.append(f"R{h['round']}: chaos → {cog.policy(table, h['policy'])}")
                        continue
                    if h.get("skipped"):
                        rows.append(f"R{h['round']}: {table.name(h['president'])} didn't nominate in time")
                        continue
                    government = f"{table.name(h['president'])} + {table.name(h['chancellor'])}"
                    yes = sum(1 for v in h.get("votes", {}).values() if v)
                    tally = f" ({yes}/{len(h.get('votes', {}))})" if h.get("votes") else ""
                    if h.get("rejected"):
                        rows.append(f"R{h['round']}: {government} — rejected{tally}")
                    elif h.get("vetoed"):
                        rows.append(f"R{h['round']}: {government}{tally} — vetoed")
                    elif h.get("hitler_elected"):
                        rows.append(f"R{h['round']}: {government}{tally} — elected (game over)")
                    else:
                        rows.append(f"R{h['round']}: {government}{tally} → {cog.policy(table, h['policy'])}")
                await reply_ephemeral(inter, "\n".join(rows[-40:]) or "Nothing yet.")

        @group.command(name="votes", description="How everyone voted on a government, or every vote in order")
        @app_commands.describe(round="Round number (default: the latest vote)",
                               history="List every vote and change in order, with times")
        async def votes(inter: discord.Interaction, round: Optional[int] = None, history: bool = False):
            async with Guard(inter):
                table = await cog.table_or_last(inter)
                t = cog.N
                voted = [h for h in table.game.history if h.get("votes")]
                if not voted:
                    raise GameError("No vote has finished yet.")
                h = next((x for x in voted if x["round"] == round), None) if round else voted[-1]
                if h is None:
                    raise GameError("No finished vote in that round.")
                ys = [table.name(p) for p, v in h["votes"].items() if v]
                ns = [table.name(p) for p, v in h["votes"].items() if not v]
                out = (f"**Round {h['round']}**: {table.name(h['president'])} + {table.name(h['chancellor'])}\n"
                       f"{t['yes']} ({len(ys)}): {', '.join(ys) or '—'}\n{t['no']} ({len(ns)}): {', '.join(ns) or '—'}")
                if history:
                    log_ = [v for v in table.vote_log if v["step"] == f"r{h['round']}"]
                    out += "\n\n" + ("\n".join(
                        f"{timeparse.stamp(v['t'], 'T')} {table.name(v['voter'])} → "
                        f"{t['yes'] if v['yes'] else t['no']}{' (changed)' if v['changed'] else ''}"
                        for v in log_) or "_No button or typed votes recorded (missing votes were filled in "
                                           "when time ran out)._")
                await reply_ephemeral(inter, out)

        @group.command(name="votestats", description="Each player's votes against what got enacted")
        @app_commands.describe(private="Hosts: send privately (default) or post publicly")
        async def votestats(inter: discord.Interaction, private: bool = True):
            async with Guard(inter):
                table = await cog.table_or_last(inter)
                full = not table.active
                if table.active and not table.hosts_play() and table.is_host(inter.user.id):
                    full = True   # a non-playing host may see alignment-based stats
                text = cog.vote_stats(table, full)
                if full and table.active and not private:
                    text = cog.vote_stats(table, False)
                if private:
                    await reply_ephemeral(inter, text[:1990])
                else:
                    await inter.response.send_message(text[:1990], allowed_mentions=NO_MENTIONS)

        @group.command(name="claim", description="Publicly claim your cards, an inspection, a peek, or a note")
        @app_commands.describe(cards="Cards you say you had, e.g. RRD (3 as the leader, 2 as the second)",
                               round="Which government (default: your latest one)",
                               inspected="Who you say you inspected", result="What you say they are",
                               peek="The top three you say you saw", note="Any other claim")
        @app_commands.choices(result=[app_commands.Choice(name="Liberal", value="liberal"),
                                      app_commands.Choice(name="Fascist", value="fascist")])
        async def claim(inter: discord.Interaction, cards: Optional[str] = None, round: Optional[int] = None,
                        inspected: Optional[discord.Member] = None, result: Optional[str] = None,
                        peek: Optional[str] = None, note: Optional[app_commands.Range[str, 1, 300]] = None):
            async with Guard(inter):
                table = cog.running(inter, need_player=True)
                uid = inter.user.id
                ini = cog.initials(table)
                letters = set(ini.values())
                said = []
                async with cog.lock(table):
                    if cards:
                        cards = cards.upper().replace(" ", "")
                        if not cards or set(cards) - letters:
                            raise GameError(f"Use only {ini['liberal']} and {ini['fascist']} for cards.")
                        govs = [h for h in cog.legislative_governments(table)
                                if uid in (h["president"], h["chancellor"]) and (round is None or h["round"] == round)]
                        if not govs:
                            raise GameError("You haven't been in a government that drew cards"
                                            + (" in that round." if round else "."))
                        h = govs[-1]
                        seat = "president" if h["president"] == uid else "chancellor"
                        need = 3 if seat == "president" else 2
                        if len(cards) != need:
                            raise GameError(f"As {cog.N[seat]} in round {h['round']} you'd claim {need} cards.")
                        table.claims[f"government:{h['round']}:{uid}"] = {"round": h["round"], "uid": uid,
                                                                   "seat": seat, "cards": cards}
                        said.append(f"R{h['round']} cards: **{cards}**")
                    if inspected or result:
                        if not (inspected and result):
                            raise GameError("Give both who you inspected and the result.")
                        table.claims[f"inv:{uid}:{inspected.id}"] = {"uid": uid, "target": inspected.id,
                                                                     "result": result}
                        said.append(f"{table.name(inspected.id)} is **{cog.N[result + '_party']}**")
                    if peek:
                        peek = peek.upper().replace(" ", "")
                        if len(peek) != 3 or set(peek) - letters:
                            raise GameError(f"A peek claim is three letters of {ini['liberal']}/{ini['fascist']}.")
                        table.claims[f"peek:{uid}"] = {"uid": uid, "cards": peek}
                        said.append(f"peek showed **{peek}**")
                    if note:
                        table.claims[f"note:{uid}"] = {"uid": uid, "text": note}
                        said.append(f"note: {note}")
                    if not said:
                        raise GameError("Claim something: cards, an inspection, a peek or a note.")
                    table.claim_log.append({"t": time.time(), "uid": uid, "text": "; ".join(said)})
                    await cog.save(table)
                await inter.response.send_message(f"📣 **{inter.user.display_name}** claims " + "; ".join(said),
                                                  allowed_mentions=NO_MENTIONS)

        @group.command(name="unclaim", description="Withdraw all your claims")
        async def unclaim(inter: discord.Interaction):
            async with Guard(inter):
                table = cog.running(inter, need_player=True)
                uid = inter.user.id
                async with cog.lock(table):
                    mine = [k for k, c in table.claims.items() if c.get("uid") == uid]
                    if not mine:
                        raise GameError("You have no claims to withdraw.")
                    for k in mine:
                        table.claims.pop(k)
                    table.claim_log.append({"t": time.time(), "uid": uid, "text": "withdrew all claims"})
                    await cog.save(table)
                await inter.response.send_message(f"↩️ **{inter.user.display_name}** withdrew their claims.",
                                                  allowed_mentions=NO_MENTIONS)

        @group.command(name="claims", description="The claims board, with conflicts flagged")
        @app_commands.describe(history="Also list every claim change in order")
        async def claims(inter: discord.Interaction, history: bool = False):
            async with Guard(inter):
                table = await cog.table_or_last(inter)
                await reply_ephemeral(inter, cog.claims_board(table, history)[:1990])

        @host.command(name="modkill", description="Remove an inactive or rule-breaking player (between governments)")
        async def h_modkill(inter: discord.Interaction, player: discord.Member, reason: Optional[str] = None):
            async with Guard(inter):
                table = cog.running(inter)
                await cog.require_host(inter, table)
                await inter.response.defer(ephemeral=True)
                async with cog.lock(table):
                    step_before = cog.step_key(table.game)
                    events = table.game.modkill(player.id)
                    if reason:
                        await cog.post(table, f"Reason given: {reason}", allowed_mentions=NO_MENTIONS)
                    await cog.apply_events(table, events, step_before)
                    if step_before == cog.step_key(table.game):
                        await cog.post_prompt(table)   # eligible nominees changed
                await inter.followup.send("Removed.", ephemeral=True)


def passable(pres: str, chan: str) -> bool:
    """Could the president's 3 cards, minus one, be the chancellor's 2 (as multisets)?"""
    if len(pres) != 3 or len(chan) != 2:
        return True
    p, c = Counter(pres), Counter(chan)
    return all(p[k] >= v for k, v in c.items())


def rules_text(t: dict) -> str:
    B, R, H = t["liberal_party"], t["fascist_party"], t["hitler_role"]
    P, C = t["president"], t["chancellor"]
    bp, rp = t["liberal_policy"], t["fascist_policy"]
    text = f"""## {t['title']} — how to play
**Teams.** Most players are {B}s. A hidden minority are {R}s, and one of them is {H}. The {R}s know each other. With 5–6 players {H} also knows the {R}; with 7+ {H} plays blind.

**Winning.** {B}s win with 5 {bp} policies or by {t['killing_verb']} {H}. {R}s win with 6 {rp} policies, or by electing {H} as {C} once 3 {rp} policies are down.

**Each round**
1. The {P} (rotating around the table) nominates a {C}. The last elected {P} and {C} can't be nominated (with 5 players left, only the last {C} is blocked).
2. Everyone votes {t['yes']} or {t['no']}. A strict majority elects the pair. Three failed governments in a row force the top policy into effect.
3. The {P} draws 3 policies, discards 1 secretly, and passes 2. The {C} enacts 1. Table talk is allowed, lying is allowed, showing your hand is not.

**Powers.** Some {rp} policies give the {P} a power: inspect a player's team, look at the top 3 policies, choose the next {P}, or {t['kill_verb']} a player. After 5 {rp} policies the {C} may propose a veto; if the {P} agrees, both cards are discarded and it counts as a failed government.

The deck has 6 {bp} and 11 {rp} policies. `/sh claim` records what you say you drew; `/sh claims` flags claims that can't both be true."""
    if t.get("attribution"):
        text += f"\n\n_{t['attribution']}_"
    text += ("\n\n_Rules summarised from Secret Hitler (Goat, Wolf, & Cabbage), CC BY-NC-SA 4.0: "
             "https://creativecommons.org/licenses/by-nc-sa/4.0/ — reworded for Discord. Unofficial._")
    return text


async def setup(bot):
    await bot.add_cog(SecretHitlerCog(bot))
