"""One bot running both games at once: same channel, same players, interleaved turns."""
import asyncio
import random

import discord
from discord.ext import commands

from hrbots import core
from hrbots.quest import cog as quest_mod, engine as QE
from hrbots.secret_gov import cog as gov_mod, engine as GE
from test_discord_smoke import FakeBot, FakeChannel, FakeInteraction, FakeUser, click


def make(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DATA_DIR", tmp_path)
    bot = FakeBot()
    ch = FakeChannel(777, bot.user)
    bot.channels[ch.id] = ch
    return bot, ch, gov_mod.SecretGovCog(bot), quest_mod.QuestCog(bot)


async def open_lobby(cog, ch, users, host):
    await cog.new.callback(cog, FakeInteraction(ch, users[host]), None)
    for uid in users:
        if uid != host:
            await click(cog, ch, users, uid, "join")
    await click(cog, ch, users, host, "start")
    for uid in users:
        await click(cog, ch, users, uid, "role")


async def gov_step(cog, ch, users, rng):
    t = cog.store.get(ch.id)
    if t is None:
        return False
    g = t.game
    if g.phase == GE.NOMINATE:
        await click(cog, ch, users, g.president, "nominate", [str(rng.choice(g.eligible_chancellors()))])
    elif g.phase == GE.VOTE:
        for p in list(g.alive):
            if g.phase != GE.VOTE:
                break
            await click(cog, ch, users, p, "vote", arg_start="y" if rng.random() < 0.7 else "n")
    elif g.phase == GE.LEG_PRES:
        await click(cog, ch, users, g.president, "hand")
        await click(cog, ch, users, g.president, "discard")
    elif g.phase == GE.LEG_CHAN:
        await click(cog, ch, users, g.chancellor, "hand")
        await click(cog, ch, users, g.chancellor, "veto" if g.veto_available() and rng.random() < 0.3
                    else "enact")
    elif g.phase == GE.VETO:
        await click(cog, ch, users, g.president, "veto_answer", arg_start=rng.choice("yn"))
    elif g.phase == GE.POWER:
        if g.pending_power == GE.PEEK:
            await click(cog, ch, users, g.president, "peek")
        else:
            await click(cog, ch, users, g.president, "power", [str(rng.choice(g.power_targets()))])
    return True


async def quest_step(cog, ch, users, rng):
    t = cog.store.get(ch.id)
    if t is None:
        return False
    g = t.game
    if g.phase == QE.PROPOSE:
        await click(cog, ch, users, g.leader, "propose", [str(p) for p in rng.sample(g.seats, g.team_size())])
    elif g.phase == QE.VOTE:
        for p in g.seats:
            if g.phase != QE.VOTE:
                break
            await click(cog, ch, users, p, "vote", arg_start="y" if rng.random() < 0.6 else "n")
    elif g.phase == QE.QUEST:
        for p in list(g.team):
            if g.phase != QE.QUEST:
                break
            await click(cog, ch, users, p, "card_open")
            fail = (not g.is_good(p)) and rng.random() < 0.5
            await click(cog, ch, users, p, "card", arg_start="f" if fail else "s")
    elif g.phase == QE.SEER:
        await click(cog, ch, users, g.seer_holder, "seer", [str(rng.choice(g.seer_targets()))])
    elif g.phase == QE.ASSASSINATE:
        await click(cog, ch, users, g.assassin(), "assassinate", [str(rng.choice(g.assassin_choices()))])
    return True


def test_both_games_same_channel_same_players(tmp_path, monkeypatch):
    for seed in range(6):
        bot, ch, gov, quest = make(tmp_path / str(seed), monkeypatch)
        rng = random.Random(seed)
        everyone = {uid: FakeUser(uid) for uid in range(10, 20)}
        # 7 play the government game, 8 play the quest game; 5 people are in both
        gov_players = {u: everyone[u] for u in range(10, 17)}
        quest_players = {u: everyone[u] for u in range(12, 20)}

        async def run():
            await open_lobby(gov, ch, gov_players, 10)
            await open_lobby(quest, ch, quest_players, 12)
            assert gov.store.get(ch.id).started and quest.store.get(ch.id).started
            gov_game = gov.store.get(ch.id).game
            quest_game = quest.store.get(ch.id).game
            for _ in range(500):
                a = await gov_step(gov, ch, gov_players, rng)
                b = await quest_step(quest, ch, quest_players, rng)
                if not a and not b:
                    break
            assert gov.store.get(ch.id) is None and quest.store.get(ch.id) is None
            assert gov_game.winner and quest_game.winner
            # neither game's buttons were ever refused as stale by the other
            stale = [m for m in ch.messages if m.ephemeral and "belongs to a game that's over" in m.content]
            assert not stale

        asyncio.run(run())


def test_both_cogs_load_in_one_real_bot(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DATA_DIR", tmp_path)

    async def run():
        bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())
        await bot.load_extension("hrbots.secret_gov.cog")
        await bot.load_extension("hrbots.quest.cog")
        names = sorted(c.name for c in bot.tree.get_commands())
        assert names == ["gov", "quest"]
        for c in bot.tree.get_commands():
            c.to_dict(bot.tree)  # payload Discord would receive is valid
        templates = list(bot._connection._view_store._dynamic_items)
        gov_id = "sg:777:abc123:vote:y_r3"
        quest_id = "qs:777:abc123:vote:y_p3q1"
        assert sum(bool(t.fullmatch(gov_id)) for t in templates) == 1
        assert sum(bool(t.fullmatch(quest_id)) for t in templates) == 1
        await bot.close()

    asyncio.run(run())
