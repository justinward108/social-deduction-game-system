"""Discord front end for the Avalon-style quest game, on top of the shared BaseGameCog."""
from __future__ import annotations

import re
import time
from typing import Optional

import discord
from discord import app_commands

from .. import timeparse
from ..base import NO_MENTIONS, BaseGameCog, Guard
from ..core import HIDDEN, MAJORITY, GameError, Table, cap, mention, reply_ephemeral
from . import engine as E
from .engine import QuestGame, validate_roles

TOGGLES = ["oracle", "warden", "mimic", "phantom", "rogue", "seer"]
UNIQUE_ROLES = {"oracle", "warden", "assassin", "mimic", "phantom", "rogue"}


class QuestCog(BaseGameCog):
    GAME_KEY = "quest"
    PREFIX = "qs"
    COMMAND_GROUP = "quest"
    DEFAULT_THEME = "expedition"
    ICON = "🧭"
    ENGINE = QuestGame
    HAS_DEATHS = False
    GAME_DESCRIPTION = "the quest-team game"

    def rname(self, table: Table, role: str) -> str:
        return self.T(table)[role]

    # ================================================================ base hooks
    def init_options(self, table: Table):
        table.options = {"roles": ["oracle"], "seer": False}

    def specials(self, table: Table) -> list[str]:
        roles = list(table.options.get("roles", ["oracle"]))
        if "oracle" in roles:
            roles.append("assassin")
        return roles

    def validate_start(self, table: Table):
        validate_roles(len(table.lobby), self.specials(table))

    def make_game(self, table: Table):
        return QuestGame(table.lobby, specials=self.specials(table),
                         seer_token=table.options.get("seer", False))

    def step_key(self, g) -> list:
        return [g.phase, len(g.history), g.quest_index]

    def team_of_seat(self, table: Table, uid: int) -> str:
        return MAJORITY if table.game.is_good(uid) else HIDDEN

    def team_chat_members(self, table: Table) -> list[int]:
        # Everyone evil who knows the others; the rogue doesn't, so they're left out.
        g = table.game
        return [p for p in g.seats if not g.is_good(p) and g.roles[p] != "rogue"]

    def team_chat_name(self, table: Table) -> str:
        return re.sub(r"[^a-z0-9-]+", "-", self.T(table)["evil_team"].lower()) + "-chat"

    def team_label(self, table: Table, team: str) -> str:
        t = self.T(table)
        return t["good_team"] if team == MAJORITY else t["evil_team"]

    def waiting_on(self, table: Table) -> list[int]:
        g = table.game
        if g.phase == E.PROPOSE:
            return [g.leader]
        if g.phase == E.VOTE:
            return [p for p in g.seats if p not in g.votes]
        if g.phase == E.QUEST:
            return [p for p in g.team if p not in g.cards]
        if g.phase == E.SEER:
            return [g.seer_holder]
        if g.phase == E.ASSASSINATE:
            return [g.assassin()]
        return []

    def step_label(self, table: Table) -> str:
        g, t = table.game, self.T(table)
        return {E.PROPOSE: f"The {t['leader']}'s {t['team']}", E.VOTE: "The vote",
                E.QUEST: f"{t['Quest']} {g.quest_index + 1}", E.SEER: f"{cap(t['seer'])}",
                E.ASSASSINATE: f"{cap(t['assassin'])}'s guess"}.get(g.phase, "This step")

    def vote_step_id(self, g) -> str:
        return f"p{len(g.history)}"

    def is_voting(self, g) -> bool:
        return g.phase == E.VOTE

    def vote_words(self, table: Table):
        t = self.T(table)
        norm = lambda w: re.sub(r"[^\w\s]", "", w).strip().lower()  # noqa: E731
        return {norm(t["approve"]), "yes"}, {norm(t["reject"]), "no"}

    def private_text(self, table: Table, ev) -> str:
        if ev.kind == "seer_result":
            t = self.T(table)
            team = t["good_team"] if ev.data["good"] else t["evil_team"]
            return f"🏮 {table.name(ev.data['target'])} is on the **{team}** side."
        return ""

    def tag(self, g) -> str:
        return f"p{len(g.history)}q{g.quest_index}"

    # ================================================================ text
    def quest_row(self, table: Table) -> str:
        g = table.game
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
        g, t = table.game, self.T(table)
        e = discord.Embed(title=title or t["title"], color=0x2B2D31)
        e.add_field(name=f"{t['Quest']}s (team size, ★ = needs 2 fails)", value=self.quest_row(table), inline=False)
        e.add_field(name=f"Rejected teams this {t['quest']}",
                    value="●" * g.rejects + "○" * (E.MAX_REJECTS - g.rejects)
                          + f"  ({E.MAX_REJECTS} = {t['evil_team']} win)", inline=False)
        seats = []
        for p in g.seats:
            tags = []
            if p == g.leader and g.phase != E.OVER:
                tags.append("👑 " + t["leader"])
            if g.seer_enabled and p == g.seer_holder:
                tags.append("🏮 " + t["seer_short"])
            if p in table.needs_replacement:
                tags.append("needs a sub")
            seats.append(table.name(p) + (f" — {', '.join(tags)}" if tags else ""))
        e.add_field(name="Seating (leader passes down the list)", value="\n".join(seats), inline=False)
        e.add_field(name="Special roles in play",
                    value=", ".join(self.rname(table, r) for r in g.specials) or "none", inline=False)
        if table.deadline and g.phase != E.OVER:
            e.add_field(name="Deadline", value=f"{self.step_label(table)}: {self.deadline_line(table)}", inline=False)
        return e

    def role_text(self, table: Table, uid: int) -> str:
        g, t = table.game, self.T(table)
        role = g.roles[uid]
        team = t["good_team"] if g.is_good(uid) else t["evil_team"]
        lines = [f"## You are **{self.rname(table, role)}**", f"Team: **{team}**", t["role_help"].get(role, "")]
        known = g.knowledge(uid)
        if role == "oracle":
            lines.append(f"**{t['evil_team']} you can see:** " + (", ".join(table.name(p) for p, _ in known) or "none"))
            if "phantom" in g.specials:
                lines.append(f"({cap(self.rname(table, 'phantom'))} is hidden from you.)")
        elif role == "warden":
            names = " and ".join(table.name(p) for p, _ in known)
            lines.append(f"**One of these is {self.rname(table, 'oracle')}:** {names}" if len(known) == 2
                         else f"**{cap(self.rname(table, 'oracle'))} is:** {names}")
        elif not g.is_good(uid) and role != "rogue":
            lines.append(f"**Your fellow {t['evil_team']}:** " + (", ".join(table.name(p) for p, _ in known) or "none"))
            if "rogue" in g.specials:
                lines.append(f"({cap(self.rname(table, 'rogue'))} is also on your team, but you don't know who.)")
            if "team" in table.channels:
                lines.append(f"Your team chat: <#{table.channels['team']}>"
                             + (f" ({self.rname(table, 'rogue')} isn't in it)." if "rogue" in g.specials else "."))
        lines.append(f"\n_Keep this secret. `/{self.COMMAND_GROUP} role` shows it again._")
        return "\n".join(x for x in lines if x)

    def info_text(self, table: Table, uid: int) -> str:
        g, t = table.game, self.T(table)
        out = []
        for _kind, target, result in g.private_log.get(uid, []):
            team = t["good_team"] if result == "good" else t["evil_team"]
            out.append(f"🏮 {table.name(target)} is on the **{team}** side.")
        return "\n".join(out) or "You have no private results yet."

    def start_text(self, table: Table) -> str:
        g, t = table.game, self.T(table)
        good, evil = E.TEAM_COUNTS[g.n_players]
        return (f"# {self.ICON} {t['title']} begins!\n{' '.join(mention(p) for p in g.seats)}\n"
                f"{good} {t['good_team']} and {evil} {t['evil_team']}. "
                "**Everyone: press the button to see your secret role.**")

    def overview_text(self, table: Table) -> str:
        g, t = table.game, self.T(table)
        return "\n".join(f"• {table.name(p)} — {self.rname(table, g.roles[p])} "
                         f"({t['good_team'] if g.is_good(p) else t['evil_team']})" for p in g.seats)

    def reveal_lines(self, table: Table) -> str:
        return self.overview_text(table)

    def rules_text(self, table: Optional[Table]) -> str:
        return rules_text(self.T(table) if table else self.themes[self.DEFAULT_THEME])

    def vote_text(self, table: Table) -> str:
        g, t = table.game, self.T(table)
        waiting = [table.name(p) for p in g.seats if p not in g.votes]
        return (f"🗳️ **Vote on the {t['team']}** for {t['quest']} {g.quest_index + 1}: "
                f"{', '.join(mention(p) for p in g.team)} (proposed by {table.name(g.leader)})\n"
                f"Voted {len(g.votes)}/{g.n_players}. You can change your vote until everyone has voted."
                + (f"\nWaiting on: {', '.join(waiting)}" if waiting else "")
                + (f"\n{self.deadline_line(table)}" if table.deadline else ""))

    def quest_text(self, table: Table) -> str:
        g, t = table.game, self.T(table)
        waiting = [mention(p) for p in g.team if p not in g.cards]
        return (f"🧭 **{t['Quest']} {g.quest_index + 1} is underway.** {', '.join(mention(p) for p in g.team)}: "
                f"play your card in secret.\nPlayed {len(g.cards)}/{len(g.team)}."
                + (f" Waiting on: {', '.join(waiting)}" if waiting else "")
                + (f"\n{self.deadline_line(table)}" if table.deadline else ""))

    # ================================================================ prompts
    async def post_prompt(self, table: Table):
        g, t, ui = table.game, self.T(table), self.ui
        tag = self.tag(g)
        dl = f"\n{self.deadline_line(table)}" if table.deadline else ""
        if g.phase == E.PROPOSE:
            k, need = g.team_size(), E.fails_needed(g.n_players, g.quest_index)
            sel = ui.select(table, "propose", [(table.name(p), str(p)) for p in g.seats],
                            f"Pick exactly {k} players", k, k, arg=tag)
            warn = (f"\n⚠️ Last chance: if this {t['team']} is rejected, the {t['evil_team']} win."
                    if g.rejects == E.MAX_REJECTS - 1 else "")
            await self.post(table, f"**{t['Quest']} {g.quest_index + 1}.** {mention(g.leader)}, you are "
                                   f"{t['leader']}. Pick a {t['team']} of **{k}** (you may include yourself). "
                                   f"It fails on {need} {t['fail']} card{'s' if need > 1 else ''}. "
                                   f"Rejected so far: {g.rejects}/{E.MAX_REJECTS}.{warn}{dl}", view=ui.view(sel))
        elif g.phase == E.VOTE:
            msg = await self.post(table, self.vote_text(table), view=ui.view(
                ui.button(table, t["approve"], "vote", f"y_{tag}", discord.ButtonStyle.success),
                ui.button(table, t["reject"], "vote", f"n_{tag}", discord.ButtonStyle.danger)))
            if msg:
                table.msgs["vote"] = msg.id
        elif g.phase == E.QUEST:
            msg = await self.post(table, self.quest_text(table), view=ui.view(
                ui.button(table, "Play my card", "card_open", tag, discord.ButtonStyle.primary, "🂠")))
            if msg:
                table.msgs["quest"] = msg.id
        elif g.phase == E.SEER:
            sel = ui.select(table, "seer", [(table.name(p), str(p)) for p in g.seer_targets()],
                            "Choose a player to examine", arg=tag)
            await self.post(table, f"🏮 {mention(g.seer_holder)}, you hold {t['seer']}. Examine one player's "
                                   f"loyalty; {t['seer']} then passes to them.{dl}", view=ui.view(sel))
        elif g.phase == E.ASSASSINATE:
            sel = ui.select(table, "assassinate", [(table.name(p), str(p)) for p in g.assassin_choices()],
                            f"Who is {self.rname(table, 'oracle')}?", arg=tag)
            await self.post(table,
                            f"# 🎯 The {t['good_team']} completed three {t['quest']}s… but it isn't over.\n"
                            f"{mention(g.assassin())} is **{self.rname(table, 'assassin')}**. The {t['evil_team']} "
                            f"may reveal themselves and talk it over. {cap(self.rname(table, 'assassin'))} then "
                            f"names who they think is {self.rname(table, 'oracle')}. A hit wins it for the "
                            f"{t['evil_team']}.{dl}", view=ui.view(sel), pin=True)

    async def refresh_quest_message(self, table: Table):
        mid = table.msgs.get("quest")
        if not mid:
            return
        try:
            ch = await self.game_channel(table)
            msg = await ch.fetch_message(mid)
            await msg.edit(content=self.quest_text(table))
        except (discord.HTTPException, StopIteration, AttributeError):
            pass

    # ================================================================ narration
    async def narrate(self, table: Table, events: list):
        g, t = table.game, self.T(table)
        lines: list[str] = []
        board_after = pin = False
        for ev in events:
            if ev.private_to is not None:
                continue
            d, k = ev.data, ev.kind
            if k == "timeout":
                step = d["step"]
                if step == E.PROPOSE:
                    lines.append(f"⏰ {table.name(d['player'])} didn't propose a {t['team']} in time. Leadership "
                                 f"passes and it counts as a rejected {t['team']}.")
                elif step == E.VOTE:
                    lines.append("⏰ Voting time is up." + (f" Counted as {t['reject']}: "
                                 + ", ".join(table.name(p) for p in d["missing"]) + "." if d["missing"] else ""))
                elif step == E.QUEST:
                    lines.append(f"⏰ Time is up for the {t['quest']}." + (" Missing cards count as "
                                 f"{t['success']}: " + ", ".join(table.name(p) for p in d["missing"]) + "."
                                 if d["missing"] else ""))
                elif step == E.SEER:
                    lines.append(f"⏰ {table.name(d['player'])} didn't use {t['seer']} in time, so the bot chose "
                                 "a player at random.")
                elif step == E.ASSASSINATE:
                    lines.append(f"⏰ {cap(self.rname(table, 'assassin'))} didn't guess in time, so the bot "
                                 "named a player at random.")
            elif k == "vote_result":
                ys = [table.name(p) for p, v in d["votes"].items() if v]
                ns = [table.name(p) for p, v in d["votes"].items() if not v]
                verdict = "**approved**" if d["passed"] else "**rejected**"
                lines.append(f"The {t['team']} is {verdict}.\n{t['approve']}: {', '.join(ys) or '—'}\n"
                             f"{t['reject']}: {', '.join(ns) or '—'}")
            elif k == "quest_result":
                outcome = "✅ **succeeds**" if d["success"] else "❌ **fails**"
                lines.append(f"{t['Quest']} {d['quest']} ({', '.join(table.name(p) for p in d['team'])}) {outcome} "
                             f"with {d['fails']} {t['fail']} card{'s' if d['fails'] != 1 else ''}.")
                board_after = pin = True
            elif k == "seer_used":
                lines.append(f"🏮 {table.name(d['holder'])} examined {table.name(d['target'])}. "
                             f"{cap(t['seer'])} passes to {table.name(d['target'])}.")
            elif k == "assassinated":
                lines.append(f"🎯 {table.name(d['assassin'])} names {table.name(d['target'])}… "
                             + ("**a hit!**" if d["hit"] else "**a miss!**"))
            elif k == "game_over":
                await self.post_game_over(table, lines)
                return
        if lines:
            await self.post(table, "\n".join(lines), pin=pin, allowed_mentions=NO_MENTIONS)
        if board_after:
            await self.post(table, embed=self.board_embed(table))

    async def post_game_over(self, table: Table, lines: list[str]):
        g, t = table.game, self.T(table)
        reason = {("evil", "quests"): f"three {t['quest']}s failed",
                  ("evil", "rejects"): f"{E.MAX_REJECTS} {t['team']}s were rejected in a row",
                  ("evil", "assassin"): f"{self.rname(table, 'assassin')} found {self.rname(table, 'oracle')}",
                  ("good", "quests"): f"three {t['quest']}s succeeded"}[(g.winner, g.win_reason)]
        team = t["good_team"] if g.winner == "good" else t["evil_team"]
        lines.append(f"# 🏆 The {team} win: {reason}!")
        e = self.board_embed(table, title="Final board")
        e.add_field(name="Roles", value=self.reveal_lines(table), inline=False)
        await self.post(table, "\n".join(lines), pin=True, embed=e, allowed_mentions=NO_MENTIONS)

    # ================================================================ buttons
    async def handle_game_component(self, inter, table, act, arg, values):
        g, t = table.game, self.T(table)
        uid = inter.user.id
        tag = self.tag(g)
        step_before = self.step_key(g)

        def check(x):
            if x != tag:
                raise GameError("That button is out of date.")

        if act == "propose":
            check(arg)
            events = g.propose(uid, [int(v) for v in values])
            await inter.response.edit_message(
                content=f"{table.name(uid)} proposed: {', '.join(table.name(int(v)) for v in values)}", view=None)
            return events, step_before
        if act == "vote":
            choice, vtag = arg.split("_", 1)
            check(vtag)
            events, step_before = await self.record_vote(table, uid, choice == "y")
            if g.phase == E.VOTE:
                await inter.response.send_message(
                    f"You voted **{t['approve'] if choice == 'y' else t['reject']}**.", ephemeral=True)
                try:
                    await inter.message.edit(content=self.vote_text(table))
                except discord.HTTPException:
                    pass
            else:
                await inter.response.edit_message(
                    content=f"🗳️ Voting closed on {', '.join(table.name(p) for p in g.history[-1]['team'])}.",
                    view=None)
                table.msgs.pop("vote", None)
            return events, step_before
        if act == "card_open":
            check(arg)
            if g.phase != E.QUEST or uid not in g.team:
                raise GameError(f"You're not on this {t['quest']}.")
            if uid in g.cards:
                raise GameError("You've already played your card.")
            items = [self.ui.button(table, t["success"], "card", f"s_{tag}", discord.ButtonStyle.success, "✅")]
            note = ""
            if g.is_good(uid):
                note = f"\n_As one of the {t['good_team']} you can only play {t['success']}._"
            else:
                items.append(self.ui.button(table, t["fail"], "card", f"f_{tag}", discord.ButtonStyle.danger, "❌"))
            await inter.response.send_message("Choose your card." + note, view=self.ui.view(*items), ephemeral=True)
            return None
        if act == "card":
            choice, ctag = arg.split("_", 1)
            check(ctag)
            events = g.play_card(uid, choice == "s")
            await inter.response.edit_message(
                content=f"You played **{t['success'] if choice == 's' else t['fail']}**.", view=None)
            if g.phase == E.QUEST:
                await self.refresh_quest_message(table)
            return events, step_before
        if act == "seer":
            check(arg)
            target = int(values[0])
            events = g.use_seer(uid, target)
            good = next(e for e in events if e.kind == "seer_result").data["good"]
            team = t["good_team"] if good else t["evil_team"]
            await inter.response.send_message(
                f"🏮 {table.name(target)} is on the **{team}** side.\n_Saved to `/{self.COMMAND_GROUP} info`. "
                "You may tell the truth or lie._", ephemeral=True)
            await inter.message.edit(view=None)
            return events, step_before
        if act == "assassinate":
            check(arg)
            events = g.assassinate(uid, int(values[0]))
            await inter.response.edit_message(view=None)
            return events, step_before
        raise GameError("Unknown action.")

    async def apply_events(self, table: Table, events: list, step_before, actor=None):
        for ev in events:
            if ev.kind == "seer_used":
                table.options.setdefault("seer_uses", []).append(
                    {"holder": ev.data["holder"], "target": ev.data["target"]})
        await super().apply_events(table, events, step_before, actor)

    # ================================================================ lobby
    def lobby_setup_text(self, table: Table) -> str:
        t = self.T(table)
        on = table.options.get("roles", [])
        parts = [f"{'✅' if r in on else '⬜'} {self.rname(table, r)}" for r in TOGGLES[:-1]]
        parts.append(f"{'✅' if table.options.get('seer') else '⬜'} {t['seer']} (inspection token)")
        if "oracle" in on:
            parts.append(f"↳ {self.rname(table, 'assassin')} comes with {self.rname(table, 'oracle')}.")
        return "\n".join(parts)

    def lobby_extra_items(self, table: Table) -> list:
        t = self.T(table)
        return [self.ui.button(table, f"Toggle {t['seer_short'] if k == 'seer' else self.rname(table, k)}",
                               "toggle", k) for k in TOGGLES]

    async def lobby_action(self, inter, table, act, arg) -> bool:
        if act != "toggle":
            return False
        await self.require_host(inter, table)
        if arg == "seer":
            table.options["seer"] = not table.options.get("seer", False)
        elif arg in TOGGLES:
            roles = table.options.setdefault("roles", [])
            if arg in roles:
                roles.remove(arg)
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
        await self.save(table)
        await inter.response.edit_message(embed=self.signup_embed(table), view=self.signup_view(table))
        return True

    # ================================================================ claims & stats
    def claims_board(self, table: Table, history: bool = False) -> str:
        g, t = table.game, self.T(table)
        rows = []
        role_claims: dict[str, list[int]] = {}
        for key, c in table.claims.items():
            if key.startswith("role:"):
                role_claims.setdefault(c["role"], []).append(c["uid"])
        for role, uids in role_claims.items():
            label = (t["good_team"] if role == "good" else t["evil_team"] if role == "evil"
                     else self.rname(table, role))
            line = f"🎭 **{label}**: " + ", ".join(table.name(u) for u in uids)
            if role in UNIQUE_ROLES and len(uids) > 1:
                line += "  ⚠️ counterclaim"
            if role in UNIQUE_ROLES and role not in g.specials:
                line += "  ⚠️ that role isn't in this game"
            rows.append(line)
        uses = {(u["holder"], u["target"]) for u in table.options.get("seer_uses", [])}
        for key, c in table.claims.items():
            if key.startswith("seer:"):
                team = t["good_team"] if c["result"] == "good" else t["evil_team"]
                line = f"🏮 {table.name(c['uid'])} says {table.name(c['target'])} is **{team}**"
                if (c["uid"], c["target"]) not in uses:
                    line += f"  ⚠️ no public record of that {t['seer_short']} use"
                rows.append(line)
            elif key.startswith("note:"):
                rows.append(f"📝 {table.name(c['uid'])}: {c['text']}")
        out = "\n".join(rows) or "No claims yet."
        if history and table.claim_log:
            out += "\n\n**Claim history**\n" + "\n".join(
                f"{timeparse.stamp(c['t'], 't')} {table.name(c['uid'])}: {c['text']}" for c in table.claim_log[-30:])
        return out + "\n_Claims are not checked against the real roles._"

    def vote_stats(self, table: Table, full: bool) -> str:
        g, t = table.game, self.T(table)
        rows = []
        for p in g.seats:
            app = rej = app_ok = app_bad = on_failed = led_failed = app_evil = 0
            for h in g.history:
                if h.get("skipped"):
                    continue
                v = h["votes"].get(p)
                done = "success" in h
                if v is True:
                    app += 1
                    if done and h["success"]:
                        app_ok += 1
                    elif done:
                        app_bad += 1
                    if full and any(not g.is_good(x) for x in h["team"]):
                        app_evil += 1
                elif v is False:
                    rej += 1
                if done and not h["success"]:
                    if p in h["team"]:
                        on_failed += 1
                    if h["leader"] == p:
                        led_failed += 1
            line = (f"**{table.name(p)}** — {t['approve']} {app} · {t['reject']} {rej} · approved teams that "
                    f"succeeded {app_ok} / failed {app_bad} · on failed {t['quest']}s {on_failed} · "
                    f"led failed {t['quest']}s {led_failed}")
            if full:
                line += f" · approved teams with {t['evil_team']} {app_evil}  _({self.rname(table, g.roles[p])})_"
            rows.append(line)
        head = "Votes and results per player."
        if not full:
            head += " Only public results are used while the game runs."
        return head + "\n" + "\n".join(rows)

    async def table_or_last(self, inter) -> Table:
        t = self.table_in_channel(inter.channel_id)
        if t and t.started:
            return t
        data = await self.store.last_game_in_channel(self.GAME_KEY, inter.channel_id)
        if data and data.get("game"):
            return Table.from_dict(data, self.ENGINE)
        raise GameError("No game has been played in this channel yet.")

    # ================================================================ extra commands
    def add_game_commands(self, group: app_commands.Group, host: app_commands.Group):
        cog = self

        @group.command(name="history", description="Every proposed team, vote and result so far")
        async def history(inter: discord.Interaction):
            async with Guard(inter):
                table = await cog.table_or_last(inter)
                t = cog.T(table)
                rows = []
                for i, h in enumerate(table.game.history, 1):
                    if h.get("skipped"):
                        rows.append(f"#{i} {t['Quest']} {h['quest']}: {table.name(h['leader'])} didn't propose in time")
                        continue
                    team = ", ".join(table.name(p) for p in h["team"])
                    yes = sum(1 for v in h["votes"].values() if v)
                    line = f"#{i} {t['Quest']} {h['quest']}: {table.name(h['leader'])} → [{team}] {yes}/{len(h['votes'])} approve"
                    if h["approved"] and "success" in h:
                        line += f" → {'✅' if h['success'] else '❌'} ({h['fails']} {t['fail']})"
                    elif not h["approved"]:
                        line += " → rejected"
                    rows.append(line)
                await reply_ephemeral(inter, "\n".join(rows[-30:]) or "Nothing yet.")

        @group.command(name="votes", description="How everyone voted on a team, or every vote in order")
        @app_commands.describe(proposal="Proposal number from /quest history (default: the latest vote)",
                               history="List every vote and change in order, with times")
        async def votes(inter: discord.Interaction, proposal: Optional[int] = None, history: bool = False):
            async with Guard(inter):
                table = await cog.table_or_last(inter)
                t = cog.T(table)
                hist = table.game.history
                voted = [(i, h) for i, h in enumerate(hist, 1) if h.get("votes")]
                if not voted:
                    raise GameError("No vote has finished yet.")
                pick = next(((i, h) for i, h in voted if i == proposal), None) if proposal else voted[-1]
                if pick is None:
                    raise GameError("No finished vote with that number.")
                i, h = pick
                ys = [table.name(p) for p, v in h["votes"].items() if v]
                ns = [table.name(p) for p, v in h["votes"].items() if not v]
                out = (f"**Proposal #{i}** ({t['Quest']} {h['quest']}, by {table.name(h['leader'])}): "
                       f"{', '.join(table.name(p) for p in h['team'])}\n{t['approve']} ({len(ys)}): {', '.join(ys) or '—'}\n"
                       f"{t['reject']} ({len(ns)}): {', '.join(ns) or '—'}")
                if history:
                    log_ = [v for v in table.vote_log if v["step"] == f"p{i - 1}"]
                    out += "\n\n" + ("\n".join(
                        f"{timeparse.stamp(v['t'], 'T')} {table.name(v['voter'])} → "
                        f"{t['approve'] if v['yes'] else t['reject']}{' (changed)' if v['changed'] else ''}"
                        for v in log_) or "_No button or typed votes recorded._")
                await reply_ephemeral(inter, out)

        @group.command(name="votestats", description="Each player's votes against how quests went")
        @app_commands.describe(private="Send privately (default) or post publicly")
        async def votestats(inter: discord.Interaction, private: bool = True):
            async with Guard(inter):
                table = await cog.table_or_last(inter)
                full = not table.active or (not table.hosts_play() and table.is_host(inter.user.id) and private)
                text = cog.vote_stats(table, full)
                if private:
                    await reply_ephemeral(inter, text[:1990])
                else:
                    await inter.response.send_message(text[:1990], allowed_mentions=NO_MENTIONS)

        async def role_ac(inter: discord.Interaction, current: str):
            table = cog.table_in_channel(inter.channel_id)
            if not table or not table.started:
                return []
            t = cog.T(table)
            opts = [("good", t["good_team"]), ("evil", t["evil_team"])]
            opts += [(r, cog.rname(table, r)) for r in table.game.specials]
            return [app_commands.Choice(name=label[:100], value=key) for key, label in opts
                    if current.lower() in label.lower()][:25]

        @group.command(name="claim", description="Publicly claim a role, an inspection result, or a note")
        @app_commands.describe(role="The role or side you claim", examined="Who you say you examined",
                               result="What you say they are", note="Any other claim")
        @app_commands.choices(result=[app_commands.Choice(name="Majority side", value="good"),
                                      app_commands.Choice(name="Hidden side", value="evil")])
        @app_commands.autocomplete(role=role_ac)
        async def claim(inter: discord.Interaction, role: Optional[str] = None,
                        examined: Optional[discord.Member] = None, result: Optional[str] = None,
                        note: Optional[app_commands.Range[str, 1, 300]] = None):
            async with Guard(inter):
                table = cog.running(inter, need_player=True)
                t = cog.T(table)
                uid = inter.user.id
                said = []
                async with cog.lock(table):
                    if role:
                        if role not in ("good", "evil") and role not in E.SPECIAL_ROLES:
                            raise GameError("Pick a role from the list.")
                        table.claims[f"role:{uid}"] = {"uid": uid, "role": role}
                        label = t["good_team"] if role == "good" else t["evil_team"] if role == "evil" else cog.rname(table, role)
                        said.append(f"role: **{label}**")
                    if examined or result:
                        if not (examined and result):
                            raise GameError("Give both who you examined and the result.")
                        table.claims[f"seer:{uid}:{examined.id}"] = {"uid": uid, "target": examined.id, "result": result}
                        said.append(f"{table.name(examined.id)} is **{t['good_team'] if result == 'good' else t['evil_team']}**")
                    if note:
                        table.claims[f"note:{uid}"] = {"uid": uid, "text": note}
                        said.append(f"note: {note}")
                    if not said:
                        raise GameError("Claim something: a role, an examination or a note.")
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

        @group.command(name="claims", description="The claims board, with counterclaims flagged")
        @app_commands.describe(history="Also list every claim change in order")
        async def claims(inter: discord.Interaction, history: bool = False):
            async with Guard(inter):
                table = await cog.table_or_last(inter)
                await reply_ephemeral(inter, cog.claims_board(table, history)[:1990])


def rules_text(t: dict) -> str:
    G, V = t["good_team"], t["evil_team"]
    q = t["quest"]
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
• {cap(t['rogue'])}: a {t['minion']} who doesn't know the others and isn't known by them (and isn't in team chat), but {t['oracle']} sees them.
• {cap(t['seer'])} (optional token): after {q}s 2, 3 and 4 its holder privately learns one player's side, then hands it to them. Nobody holds it twice.

`/quest claim` records role claims; `/quest claims` flags counterclaims."""


async def setup(bot):
    await bot.add_cog(QuestCog(bot))
