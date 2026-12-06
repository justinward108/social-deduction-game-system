"""Complete Avalon games through the Discord layer."""
import random

import pytest

from fakes import World, run
from sdgsystem.avalon import engine as E
from sdgsystem.avalon.cog import AvalonCog


async def avalon_step(w: World, cog, rng):
    t = cog.table_in_channel(w.channel.id)
    if t is None:
        return False
    g = t.game
    if g.phase == E.PROPOSE:
        await w.click(cog, g.leader, "propose", [str(p) for p in rng.sample(g.seats, g.team_size())])
    elif g.phase == E.VOTE:
        for p in g.seats:
            if g.phase != E.VOTE:
                break
            await w.click(cog, p, "vote", arg_start="y" if rng.random() < 0.6 else "n")
    elif g.phase == E.QUEST:
        for p in list(g.team):
            if g.phase != E.QUEST:
                break
            await w.click(cog, p, "card_open")
            m, _, _ = w.find("card", p, cog.ui.prefix)
            if g.is_good(p):
                assert all(":card:f_" not in i.custom_id for i in m.components)
            fail = (not g.is_good(p)) and rng.random() < 0.5
            await w.click(cog, p, "card", arg_start="f" if fail else "s")
    elif g.phase == E.LADY:
        await w.click(cog, g.lady_holder, "lady", [str(rng.choice(g.lady_targets()))])
    elif g.phase == E.ASSASSINATE:
        await w.click(cog, g.assassin(), "assassinate", [str(rng.choice(g.assassin_choices()))])
    return True


@pytest.mark.parametrize("n,seed,toggles", [
    (5, 1, ()), (6, 2, ("lady",)), (7, 3, ("percival", "morgana")), (8, 4, ("percival", "mordred", "lady")),
    (10, 5, ("morgana", "mordred", "oberon", "lady")), (9, 6, ("merlin",)),   # merlin toggled OFF
])
def test_full_game(tmp_path, n, seed, toggles):
    w = World(tmp_path)
    rng = random.Random(seed)

    async def go():
        (cog,) = await w.open(AvalonCog)
        table = await w.lobby(cog, list(range(100, 100 + n)), extra_clicks=[("toggle", k) for k in toggles])
        g = table.game
        if "merlin" in toggles:
            assert "merlin" not in g.specials and "assassin" not in g.specials
        # team chat: every evil player except the oberon
        if "team" in table.channels:
            team = w.guild.get_channel(table.channels["team"])
            for p in g.seats:
                should = (not g.is_good(p)) and g.roles[p] != "oberon"
                assert team.can_view(w.people[p]) == should, (p, g.roles[p])
        assert "dead" not in table.channels   # nobody dies in this game
        for _ in range(300):
            if not await avalon_step(w, cog, rng):
                break
            if cog.table_in_channel(w.channel.id):
                for path in ("board", "history", "info", "role", "votes", "claims", "votestats"):
                    await w.run(cog, path, w.people[g.leader])
        assert cog.table_in_channel(w.channel.id) is None
        assert g.winner in ("good", "evil")
        public = w.channel.public
        for m in public:
            assert "You are **" not in m.content
        vote_posts = sum(1 for m in public if m.content.startswith("🗳️"))
        assert vote_posts == len(g.history)
        quest_posts = sum(1 for m in public if m.content.startswith("🧭 **"))
        assert quest_posts == sum(1 for h in g.history if h["approved"])
        assert not w.crashes(), w.crashes()
        await w.store.close()

    run(go())


def test_oberon_left_out_of_team_chat(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(AvalonCog)
        table = await w.lobby(cog, list(range(100, 110)), extra_clicks=[("toggle", "oberon")])
        g = table.game
        oberon = next(p for p, r in g.roles.items() if r == "oberon")
        team = w.guild.get_channel(table.channels["team"])
        assert not team.can_view(w.people[oberon])
        assert "isn't in it" in cog.role_text(table, next(p for p in g.seats if g.roles[p] == "assassin"))
        await w.store.close()

    run(go())
