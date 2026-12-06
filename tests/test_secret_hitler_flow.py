"""Complete Secret Hitler games through the Discord layer, plus restart in the middle."""
import random

import pytest

from fakes import World, run
from sdgsystem.secret_hitler import engine as E
from sdgsystem.secret_hitler.cog import SecretHitlerCog


async def sh_step(w: World, cog, rng):
    t = cog.table_in_channel(w.channel.id)
    if t is None:
        return False
    g = t.game
    if g.phase == E.NOMINATE:
        await w.click(cog, g.president, "nominate", [str(rng.choice(g.eligible_chancellors()))])
    elif g.phase == E.VOTE:
        for p in list(g.alive):
            if g.phase != E.VOTE:
                break
            await w.click(cog, p, "vote", arg_start="y" if rng.random() < 0.7 else "n")
    elif g.phase == E.LEG_PRES:
        await w.click(cog, g.president, "hand")
        await w.click(cog, g.president, "discard")
    elif g.phase == E.LEG_CHAN:
        await w.click(cog, g.chancellor, "hand")
        await w.click(cog, g.chancellor, "veto" if g.veto_available() and rng.random() < 0.3 else "enact")
    elif g.phase == E.VETO:
        await w.click(cog, g.president, "veto_answer", arg_start=rng.choice("yn"))
    elif g.phase == E.POWER:
        if g.pending_power == E.PEEK:
            await w.click(cog, g.president, "peek")
        else:
            await w.click(cog, g.president, "power", [str(rng.choice(g.power_targets()))])
    return True


@pytest.mark.parametrize("n,seed", [(5, 1), (6, 2), (7, 3), (8, 4), (9, 5), (10, 6), (5, 7), (7, 8)])
def test_full_game(tmp_path, n, seed):
    w = World(tmp_path)
    rng = random.Random(seed)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        players = list(range(100, 100 + n))
        table = await w.lobby(cog, players)
        g = table.game
        # channels: host room, team chat (fascists only, never the hitler), dead chat
        assert {"category", "host", "team", "dead"} <= set(table.channels)
        team = w.guild.get_channel(table.channels["team"])
        hitler = g.hitler()
        fascists = [p for p in g.seats if g.roles[p] == "fascist"]
        for p in g.seats:
            assert team.can_view(w.people[p]) == (p in fascists), (p, g.roles[p])
        assert not team.can_view(w.people[hitler])
        # roles were DMed
        for p in g.seats:
            assert any("You are **" in dm for dm in w.people[p].dms)
        # host 100 is playing, so the host room gets no secrets
        host_room = w.guild.get_channel(table.channels["host"])
        assert not any("secret" in m.content.lower() and "overview" in m.content.lower() for m in host_room.messages)
        # wrong player can't nominate
        other = next(p for p in g.alive if p != g.president)
        errs = await w.click(cog, other, "nominate", [str(g.eligible_chancellors()[0])], expect_ok=False)
        assert errs
        for _ in range(400):
            if not await sh_step(w, cog, rng):
                break
            for path in ("board", "history", "info", "role", "votes", "claims", "votestats"):
                if cog.table_in_channel(w.channel.id) is None:
                    break
                try:
                    await w.run(cog, path, w.people[g.president])
                except AssertionError:
                    raise
        assert cog.table_in_channel(w.channel.id) is None
        assert g.phase == E.OVER
        public = w.channel.public
        assert any("win" in m.content for m in public)
        assert any(m.pinned for m in public)
        for m in public:
            assert "Your hand" not in m.content and "Top three" not in m.content and "You are **" not in m.content
        # dead players were muted and the channel permissions were restored at the end
        assert w.channel.overwrites == {}
        # one vote post per election
        vote_posts = sum(1 for m in public if m.content.startswith("🗳️ **Vote") or m.content.startswith("🗳️ Voting closed"))
        elections = sum(1 for h in g.history if "votes" in h)
        assert vote_posts == elections, (vote_posts, elections)
        # finished game is still in the database for stats
        data = await w.store.last_game_in_channel("secret_hitler", w.channel.id)
        assert data["active"] is False and data["game"]["phase"] == "over"
        await w.run(cog, "votestats", w.people[100])   # after the game: full breakdown
        assert not w.crashes(), w.crashes()
        await w.store.close()

    run(go())


def test_dead_player_is_muted_mid_game(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        table = await w.lobby(cog, list(range(100, 107)))
        g = table.game
        g.fascist_enacted = 3
        g.phase, g.pending_power = E.POWER, E.KILL
        target = next(p for p in g.power_targets() if g.roles[p] != "hitler")
        await cog.post_prompt(table)
        await w.click(cog, g.president, "power", [str(target)])
        assert target not in g.alive
        assert not w.channel.can_send(w.people[target])
        dead = w.guild.get_channel(table.channels["dead"])
        assert dead.can_view(w.people[target])
        assert any(r.name.endswith("Dead") for r in w.people[target].roles)
        # a dead fascist can still read but not speak in team chat
        if g.roles[target] == "fascist":
            team = w.guild.get_channel(table.channels["team"])
            assert team.can_view(w.people[target]) and not team.can_send(w.people[target])
        assert not w.crashes(), w.crashes()
        await w.store.close()

    run(go())


def test_restart_mid_game_continues(tmp_path):
    w = World(tmp_path)
    rng = random.Random(3)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        await w.lobby(cog, list(range(100, 108)))
        for _ in range(6):
            await sh_step(w, cog, rng)
        old = cog.table_in_channel(w.channel.id)
        before = old.to_dict()
        # "restart": a brand-new cog loading from the same database
        w.bot.cogs.clear()
        (cog2,) = await w.open(SecretHitlerCog)
        t2 = cog2.table_in_channel(w.channel.id)
        assert t2.to_dict() == before
        await cog2.on_ready()
        for _ in range(400):
            if not await sh_step(w, cog2, rng):
                break
        assert cog2.table_in_channel(w.channel.id) is None
        assert not w.crashes(), w.crashes()
        await w.store.close()

    run(go())
