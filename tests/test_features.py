"""The Modfather-derived features, one by one."""
import random
import time

import discord
import pytest

from fakes import FakeInteraction, FakeMessage, World, run
from sdgsystem import config
from sdgsystem.general import GeneralCog, help_page
from sdgsystem import learning
from sdgsystem.avalon import engine as QE
from sdgsystem.avalon.cog import AvalonCog
from sdgsystem.secret_hitler import engine as E
from sdgsystem.secret_hitler.cog import SecretHitlerCog
from test_secret_hitler_flow import sh_step
from test_avalon_flow import avalon_step


def world(tmp_path, *cogs):
    w = World(tmp_path)
    return w


# ---------------------------------------------------------------- signups & subs
def test_signups_max_players_subs_and_leave(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        await w.run(cog, "new", w.people[100], players=5)
        for uid in range(101, 106):
            await w.click(cog, uid, "join")
        t = cog.table_in_channel(w.channel.id)
        assert len(t.lobby) == 5 and t.subs == [105]          # sixth person goes to the sub list
        await w.click(cog, 105, "sub")                          # sub button toggles off
        assert t.subs == []
        await w.run(cog, "sub join", w.people[106])
        assert t.subs == [106]
        await w.run(cog, "host players", w.people[100], count=6)
        assert t.max_players == 6
        await w.run(cog, "host add", w.people[100], member=w.people[107])
        assert 107 in t.lobby
        await w.click(cog, 100, "start")
        assert t.started
        signup = next(m for m in w.channel.messages if m.embeds and "signups closed" in m.embeds[0].title)
        assert signup.pinned
        # Leave after the start asks for a replacement instead of dropping the player
        await w.click(cog, 101, "leave")
        assert 101 in t.needs_replacement and t.in_game(101)
        assert any("substitute is needed" in m.content for m in w.channel.public)
        # host replaces with the first sub
        await w.run(cog, "host replace", w.people[100], player=w.people[101])
        assert t.in_game(106) and not t.in_game(101) and 106 not in t.subs
        assert any("You've replaced" in dm for dm in w.people[106].dms)
        assert not w.crashes()
        await w.store.close()

    run(go())


def test_signup_post_recovery(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(AvalonCog)
        await w.run(cog, "new", w.people[100])
        t = cog.table_in_channel(w.channel.id)
        old = t.msgs["signup"]
        w.channel.messages = [m for m in w.channel.messages if m.id != old]   # someone deleted it
        await w.run(cog, "host signups", w.people[100])
        assert t.msgs["signup"] != old
        assert any(m.id == t.msgs["signup"] for m in w.channel.messages)
        await w.store.close()

    run(go())


def test_member_leaving_server_requests_replacement(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        t = await w.lobby(cog, list(range(100, 107)))
        await cog.on_member_remove(w.people[103])
        assert 103 in t.needs_replacement
        await w.store.close()

    run(go())


# ---------------------------------------------------------------- re-entry rule
def test_fascist_cannot_return_as_liberal(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        t = await w.lobby(cog, list(range(100, 107)))
        g = t.game
        fascist = next(p for p in g.seats if g.roles[p] != "liberal")
        liberals = [p for p in g.seats if g.roles[p] == "liberal" and p != 100]
        # fascist player 'fascist' is replaced by an outsider, then tries to come back into a liberal seat
        await w.run(cog, "host replace", w.people[100], player=w.people[fascist], new=w.people[110])
        inter = await w.run(cog, "host replace", w.people[100], player=w.people[liberals[0]], new=w.people[fascist])
        assert any("already played for the Fascists" in m.content for m in w.channel.messages if m.ephemeral)
        assert g.roles.get(fascist) is None
        await w.store.close()

    run(go())


# ---------------------------------------------------------------- hosts & secrets
def test_non_playing_host_gets_secret_overview_and_team_chat(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        t = await w.lobby(cog, list(range(101, 108)), host=100)   # host 100 isn't playing
        assert not t.hosts_play() and t.host_room_secret
        host_room = w.guild.get_channel(t.channels["host"])
        assert any("Private overview (secret)" in m.content for m in host_room.messages)
        team = w.guild.get_channel(t.channels["team"])
        assert team.can_view(w.people[100])
        # a player can't be made co-host once the host room holds secrets
        await w.run(cog, "host cohost", w.people[100], member=w.people[101])
        assert 101 not in t.cohosts
        # an outsider can, and gets the host room
        await w.run(cog, "host cohost", w.people[100], member=w.people[109])
        assert 109 in t.cohosts and host_room.can_view(w.people[109])
        # private results are copied to the host room for a non-playing host
        g = t.game
        g.phase, g.pending_power = E.POWER, E.INVESTIGATE
        await cog.post_prompt(t)
        await w.click(cog, g.president, "power", [str(g.power_targets()[0])])
        assert any(m.content.startswith("🔒") for m in host_room.messages)
        await w.store.close()

    run(go())


def test_playing_host_gets_no_secrets(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        t = await w.lobby(cog, list(range(100, 107)), host=100)
        host_room = w.guild.get_channel(t.channels["host"])
        assert t.hosts_play() and not t.host_room_secret
        assert not any("secret" in m.content.lower() and "•" in m.content for m in host_room.messages)
        g = t.game
        if g.roles[100] == "liberal":
            assert not w.guild.get_channel(t.channels["team"]).can_view(w.people[100])
        await w.store.close()

    run(go())


def test_transfer_and_assistants(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(AvalonCog)
        t = await w.lobby(cog, list(range(101, 106)), host=100)
        await w.run(cog, "host assistant", w.people[100], member=w.people[110], scope="gm")
        host_room = w.guild.get_channel(t.channels["host"])
        assert host_room.can_view(w.people[110])
        await w.run(cog, "host assistant", w.people[100], member=w.people[101], scope="gm")
        assert any("Living players can't be assistants" in m.content for m in w.channel.messages if m.ephemeral)
        await w.run(cog, "host assistant", w.people[100], member=w.people[110], remove=True)
        assert not host_room.can_view(w.people[110])
        await w.run(cog, "host transfer", w.people[100], new_host=w.people[111])
        assert t.host_id == 111 and 100 in t.former_hosts
        await w.store.close()

    run(go())


# ---------------------------------------------------------------- deadlines
def test_deadlines_reminders_and_auto_timeout(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        await w.run(cog, "new", w.people[100], timing="deadline", step_hours=2.0)
        for uid in range(101, 107):
            await w.click(cog, uid, "join")
        await w.click(cog, 100, "start")
        t = cog.table_in_channel(w.channel.id)
        assert t.deadline and abs(t.deadline - time.time() - 7200) < 60
        assert "⏰ Due" in next(m.content for m in reversed(w.channel.public) if "Nominate" in m.content)
        pres = t.game.president
        await cog.tick(t.deadline - 1800)       # inside the 1h reminder window
        assert any(m.content.startswith("⏰ The President's nomination is due") for m in w.channel.public)
        await cog.tick(t.deadline + 1)          # deadline passes: presidency moves on
        assert t.game.president != pres and t.game.election_tracker == 1
        assert t.deadline > time.time()          # the new step has its own deadline
        assert not w.crashes()
        await w.store.close()

    run(go())


def test_host_decides_timeouts_then_skip_and_extend(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(AvalonCog)
        await w.run(cog, "new", w.people[100], timing="deadline")
        await w.run(cog, "host settings", w.people[100], on_timeout="host")
        for uid in range(101, 105):
            await w.click(cog, uid, "join")
        await w.click(cog, 100, "start")
        t = cog.table_in_channel(w.channel.id)
        leader = t.game.leader
        await cog.tick(t.deadline + 1)
        assert t.game.leader == leader                       # nothing happened automatically
        assert any("Waiting on the host" in m.content for m in w.channel.public)
        await w.run(cog, "host extend", w.people[100], by="3h")
        assert t.deadline > time.time() + 3 * 3600 - 60
        await w.run(cog, "host deadline", w.people[100], when="none")
        assert t.deadline is None
        await w.run(cog, "host skip", w.people[100])
        assert t.game.leader != leader and t.game.rejects == 1
        await w.store.close()

    run(go())


def test_timeout_only_game_finishes_through_discord(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        await w.run(cog, "new", w.people[100], timing="deadline")
        for uid in range(101, 108):
            await w.click(cog, uid, "join")
        await w.click(cog, 100, "start")
        t = cog.table_in_channel(w.channel.id)
        for _ in range(400):
            if cog.table_in_channel(w.channel.id) is None:
                break
            await cog.tick(t.deadline + 1)
        assert cog.table_in_channel(w.channel.id) is None
        # inspections done by timeout still reach the president privately (DM copy)
        for uid, log_ in t.game.private_log.items():
            for entry in log_:
                if entry[0] == "investigate":
                    assert any(dm and "🔍" in dm for dm in w.people[uid].dms), uid
        assert not w.crashes()
        await w.store.close()

    run(go())


# ---------------------------------------------------------------- text votes
def test_typed_votes(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TEXT_VOTES", True)
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        t = await w.lobby(cog, list(range(100, 107)))
        g = t.game
        await w.click(cog, g.president, "nominate", [str(g.eligible_chancellors()[0])])
        voters = list(g.alive)
        for i, p in enumerate(voters):
            msg = FakeMessage(w.channel, "Ja!" if i % 2 == 0 else "vote: nein")
            msg.author = w.people[p]
            msg.guild = w.guild
            await cog.on_message(msg)
            if g.phase != E.VOTE:
                break
            assert "✅" in msg.reactions
        assert g.phase != E.VOTE
        assert len([v for v in t.vote_log]) == len(voters)
        await w.store.close()

    run(go())


# ---------------------------------------------------------------- claims & stats
def test_gov_claims_flag_conflicts(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        t = await w.lobby(cog, list(range(100, 107)))
        g = t.game
        g.deck = ["liberal", "liberal", "fascist"] + g.deck
        pres, chan = g.president, g.eligible_chancellors()[0]
        await w.click(cog, pres, "nominate", [str(chan)])
        for p in list(g.alive):
            if g.phase == E.VOTE:
                await w.click(cog, p, "vote", arg_start="y")
        await w.click(cog, pres, "hand")
        await w.click(cog, pres, "discard")
        await w.click(cog, chan, "hand")
        await w.click(cog, chan, "enact")
        await w.run(cog, "claim", w.people[pres], cards="LLF")
        await w.run(cog, "claim", w.people[chan], cards="FF")
        board = cog.claims_board(t)
        assert "claims conflict" in board
        await w.run(cog, "claim", w.people[pres], inspected=w.people[chan], result="fascist")
        assert "no public record of that inspection" in cog.claims_board(t)
        await w.run(cog, "unclaim", w.people[chan])
        assert "FF" not in cog.claims_board(t)
        assert len(t.claim_log) == 4
        assert not w.crashes()
        await w.store.close()

    run(go())


def test_quest_counterclaims(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(AvalonCog)
        t = await w.lobby(cog, list(range(100, 107)))
        await w.run(cog, "claim", w.people[101], role="merlin")
        await w.run(cog, "claim", w.people[102], role="merlin")
        await w.run(cog, "claim", w.people[103], role="mordred")
        board = cog.claims_board(t)
        assert "counterclaim" in board and "isn't in this game" in board
        await w.store.close()

    run(go())


def test_votestats_hide_alignment_until_the_end(tmp_path):
    w = World(tmp_path)
    rng = random.Random(2)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        t = await w.lobby(cog, list(range(100, 107)))
        for _ in range(8):
            await sh_step(w, cog, rng)
        mid = cog.vote_stats(t, full=False)
        assert "governments with a" not in mid
        for role in ("Fascist", "Hitler"):
            assert f"({role})" not in mid
        for _ in range(400):
            if not await sh_step(w, cog, rng):
                break
        await w.run(cog, "votestats", w.people[100])
        last = next(m for m in reversed(w.channel.messages) if m.ephemeral and "Votes on every" in m.content)
        assert "governments with a" in last.content
        await w.store.close()

    run(go())


def test_vote_history_with_times(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(AvalonCog)
        t = await w.lobby(cog, list(range(100, 105)))
        g = t.game
        await w.click(cog, g.leader, "propose", [str(p) for p in g.seats[:2]])
        await w.click(cog, 101, "vote", arg_start="y")
        await w.click(cog, 101, "vote", arg_start="n")    # change of mind
        for p in g.seats:
            if g.phase == QE.VOTE and p != 101:
                await w.click(cog, p, "vote", arg_start="y")
        await w.run(cog, "votes", w.people[100], history=True)
        out = next(m for m in reversed(w.channel.messages) if m.ephemeral and "Proposal #1" in m.content)
        assert "(changed)" in out.content and "<t:" in out.content
        await w.store.close()

    run(go())


# ---------------------------------------------------------------- moderation
def test_modkill_and_end_and_cleanup(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        t = await w.lobby(cog, list(range(100, 108)))
        g = t.game
        victim = next(p for p in g.alive if p != g.president and g.roles[p] != "hitler")
        await w.run(cog, "host modkill", w.people[100], player=w.people[victim], reason="inactive")
        assert victim not in g.alive and not w.channel.can_send(w.people[victim])
        await w.run(cog, "host announce", w.people[100], text="Day two starts soon")
        assert any(m.pinned and "Host announcement" in m.content for m in w.channel.public)
        made = set(t.channels.values())
        await w.run(cog, "host end", w.people[100], winner="majority")
        assert cog.table_in_channel(w.channel.id) is None
        assert w.channel.overwrites == {}                       # permissions restored
        await w.run(cog, "host cleanup", w.people[100])
        assert not (made & set(w.guild.channels))
        assert not any("Players" in r.name for r in w.guild.roles.values())
        assert not w.crashes()
        await w.store.close()

    run(go())


def test_cancel_during_signups(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(AvalonCog)
        await w.run(cog, "new", w.people[100])
        await w.click(cog, 100, "cancel")
        assert cog.table_in_channel(w.channel.id) is None
        await w.run(cog, "new", w.people[100])                  # can start again right away
        assert cog.table_in_channel(w.channel.id) is not None
        await w.store.close()

    run(go())


def test_non_host_cannot_use_host_controls(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        t = await w.lobby(cog, list(range(100, 107)))
        await w.run(cog, "host skip", w.people[102])
        assert any("Only the game's host" in m.content for m in w.channel.messages if m.ephemeral)
        await w.store.close()

    run(go())


def test_host_role_config(tmp_path):
    w = World(tmp_path)

    async def go():
        cog, gen = await w.open(SecretHitlerCog, GeneralCog)
        admin = w.guild.add_member(500, admin=True)
        role = await w.guild.create_role("Hosts")
        inter = FakeInteraction(w.channel, admin)
        await gen.config_cmd.callback(gen, inter, host_role=role, timezone="America/Chicago")
        assert (await w.store.get_config(1))["host_role_id"] == role.id
        await w.run(cog, "new", w.people[100])
        assert cog.table_in_channel(w.channel.id) is None       # no host role, not allowed
        await w.people[100].add_roles(role)
        await w.run(cog, "new", w.people[100])
        assert cog.table_in_channel(w.channel.id) is not None
        bad = FakeInteraction(w.channel, admin)
        await gen.config_cmd.callback(gen, bad, timezone="Mars/Olympus")
        assert any("Unknown timezone" in m.content for m in w.channel.messages if m.ephemeral)
        await w.store.close()

    run(go())


# ---------------------------------------------------------------- notes, help, learn
def test_notebook(tmp_path):
    w = World(tmp_path)

    async def go():
        cog, gen = await w.open(AvalonCog, GeneralCog)
        await w.lobby(cog, list(range(100, 105)))
        inter = FakeInteraction(w.channel, w.people[101])
        await gen.notes_edit.callback(gen, inter)
        modal = inter.response.modal
        modal.note_text._value = "Suspect P103"
        sub = FakeInteraction(w.channel, w.people[101])
        await modal.on_submit(sub)
        view = FakeInteraction(w.channel, w.people[101])
        await gen.notes_view.callback(gen, view)
        assert any("Suspect P103" in m.content for m in w.channel.messages if m.ephemeral and m.to == 101)
        # a stale editor can't overwrite the newer save
        stale_inter = FakeInteraction(w.channel, w.people[101])
        await gen.notes_edit.callback(gen, stale_inter)
        stale = stale_inter.response.modal
        fresh_inter = FakeInteraction(w.channel, w.people[101])
        await gen.notes_edit.callback(gen, fresh_inter)
        fresh_inter.response.modal.note_text._value = "newest"
        await fresh_inter.response.modal.on_submit(FakeInteraction(w.channel, w.people[101]))
        stale.note_text._value = "old draft"
        await stale.on_submit(FakeInteraction(w.channel, w.people[101]))
        note = await w.store.latest_note(1, 101)
        assert note["text"] == "newest"
        # someone outside the game has no notebook here
        await gen.notes_view.callback(gen, FakeInteraction(w.channel, w.people[110]))
        assert any("Run this in a game" in m.content for m in w.channel.messages if m.ephemeral and m.to == 110)
        await w.store.close()

    run(go())


def test_notes_need_a_choice_when_both_games_share_a_channel(tmp_path):
    w = World(tmp_path)

    async def go():
        sh, av, gen = await w.open(SecretHitlerCog, AvalonCog, GeneralCog)
        await w.lobby(sh, list(range(100, 105)))
        await w.lobby(av, list(range(100, 105)))
        inter = FakeInteraction(w.channel, w.people[101])
        await gen.notes_view.callback(gen, inter)
        assert any("Both games are running here" in m.content for m in w.channel.messages if m.ephemeral)
        await w.store.close()

    run(go())


def test_help_and_learn_pages(tmp_path):
    w = World(tmp_path)

    async def go():
        sh, av, gen = await w.open(SecretHitlerCog, AvalonCog, GeneralCog)
        for topic in ("overview", "sh", "avalon", "hosting", "other"):
            embed, view = help_page(w.bot, 1, topic)
            FakeMessage(w.channel, embed=embed, view=view)      # size checks
        embed, _ = help_page(w.bot, 1, command="sh host deadline")
        assert "deadline" in embed.title
        for i in range(len(learning.LESSONS)):
            for ans in (None, 0, 1, 2):
                embed, view = learning.page(1, i, ans)
                FakeMessage(w.channel, embed=embed, view=view)
        await w.store.close()

    run(go())


# ---------------------------------------------------------------- both games together
def test_both_games_same_channel_same_players(tmp_path):
    for seed in range(4):
        (tmp_path / str(seed)).mkdir()
        w = World(tmp_path / str(seed))
        rng = random.Random(seed)

        async def go():
            sh, av = await w.open(SecretHitlerCog, AvalonCog)
            await w.lobby(sh, list(range(100, 107)))
            await w.lobby(av, list(range(102, 110)), host=102)
            for _ in range(600):
                a = await sh_step(w, sh, rng)
                b = await avalon_step(w, av, rng)
                if not a and not b:
                    break
            assert sh.table_in_channel(w.channel.id) is None and av.table_in_channel(w.channel.id) is None
            assert not [m for m in w.channel.messages if "belongs to a game that's over" in m.content]
            assert not w.crashes()
            await w.store.close()

        run(go())


def test_rules_text_fits():
    from sdgsystem.secret_hitler import cog as shc
    from sdgsystem.avalon import cog as av
    assert len(shc.rules_text(shc.NAMES)) <= 2000
    assert len(av.rules_text(av.NAMES)) <= 2000


def test_private_result_from_a_timed_out_power_reaches_the_president(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        await w.run(cog, "new", w.people[100], timing="deadline")
        for uid in range(101, 109):
            await w.click(cog, uid, "join")
        await w.click(cog, 100, "start")
        t = cog.table_in_channel(w.channel.id)
        g = t.game
        g.phase, g.pending_power = E.POWER, E.INVESTIGATE
        await cog.set_step_deadline(t)
        pres = g.president
        await cog.tick(t.deadline + 1)
        assert g.private_log[pres] and g.private_log[pres][0][0] == "investigate"
        assert any(dm and "🔍" in dm for dm in w.people[pres].dms)
        assert any("didn't use their power in time" in m.content for m in w.channel.public)
        # and /sh info shows it too
        await w.run(cog, "info", w.people[pres])
        assert any("🔍" in m.content for m in w.channel.messages if m.ephemeral and m.to == pres)
        await w.store.close()

    run(go())


def test_manual_lock_and_unlock_keep_dead_players_muted(tmp_path):
    w = World(tmp_path)

    async def go():
        (cog,) = await w.open(SecretHitlerCog)
        t = await w.lobby(cog, list(range(100, 108)))
        g = t.game
        victim = next(p for p in g.alive if p != g.president and g.roles[p] != "hitler")
        await w.run(cog, "host modkill", w.people[100], player=w.people[victim])
        await w.run(cog, "host lock", w.people[100])
        assert all(not w.channel.can_send(w.people[p]) for p in g.alive)
        await w.run(cog, "host unlock", w.people[100])
        assert all(w.channel.can_send(w.people[p]) for p in g.alive)
        assert not w.channel.can_send(w.people[victim])          # still muted
        await w.run(cog, "host end", w.people[100])
        assert w.channel.overwrites == {}
        assert not w.crashes()
        await w.store.close()

    run(go())


# ---------------------------------------------------------------- guides inside the bot
def test_guides_render_and_navigate(tmp_path):
    from sdgsystem import guides
    w = World(tmp_path)

    async def go():
        sh, av, gen = await w.open(SecretHitlerCog, AvalonCog, GeneralCog)
        for which in ("player", "host"):
            ps = guides.pages(which)
            assert len(ps) >= 5
            for i in range(len(ps)):
                embed, view = guides.page(7, which, i)
                FakeMessage(w.channel, embed=embed, view=view)       # Discord size limits
                assert "|---" not in embed.description and "\n## " not in embed.description
        # every section of the markdown made it in
        for which, path in guides.FILES.items():
            headings = [l[3:].strip() for l in path.read_text().splitlines() if l.startswith("## ")]
            assert [p.heading for p in guides.pages(which) if not p.heading.endswith("(cont.)")][1:] == headings
        # /guide opens privately, then the menu and buttons move through it
        user = w.people[101]
        inter = FakeInteraction(w.channel, user)
        await gen.guide_cmd.callback(gen, inter, which="host", section="Timing")
        card = w.channel.messages[-1]
        assert card.ephemeral and "Timing" in card.embeds[0].title
        nxt = next(i for i in card.components if i.custom_id.endswith(":next"))
        click = FakeInteraction(w.channel, user, card)
        click.data = {"custom_id": nxt.custom_id}
        await gen.on_interaction(click)
        assert "Settings" in card.embeds[0].title
        sel = next(i for i in card.components if i.custom_id.endswith(":sec"))
        pick = FakeInteraction(w.channel, user, card, values=["0"])
        pick.data = {"custom_id": sel.custom_id, "values": ["0"]}
        await gen.on_interaction(pick)
        assert card.embeds[0].title.startswith("Host guide")
        # someone else can't drive my card
        other = FakeInteraction(w.channel, w.people[102], card)
        other.data = {"custom_id": nxt.custom_id}
        await gen.on_interaction(other)
        assert "someone else's guide" in w.channel.messages[-1].content
        # the guide buttons on /help and /learn open the guide privately
        for embed, view in (help_page(w.bot, 101), learning.page(101, 0)):
            btn = next(i for i in view.children if getattr(i, "custom_id", "") and ":player:0:open" in i.custom_id)
            msg = FakeMessage(w.channel, embed=embed, view=view, ephemeral=True, to=101)
            w.channel.messages.append(msg)
            c = FakeInteraction(w.channel, user, msg)
            c.data = {"custom_id": btn.custom_id}
            await gen.on_interaction(c)
            assert w.channel.messages[-1].embeds[0].title.startswith("Player guide")
        await w.store.close()

    run(go())


def test_install_scripts_ship_the_guides():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for script in ("install.sh", "update.sh"):
        text = (root / "deploy" / script).read_text()
        assert '"$SRC"/docs' in text and "themes" not in text
