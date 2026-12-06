"""Drive complete games through the Discord layer with fake Discord objects.

Every click is made by reading the custom_id off a component the bot actually
sent, parsing it with the same regex the live bot uses, and calling the
handler. Discord's size limits are checked on every message.
"""
import asyncio
import itertools
import random
import re

import discord
import pytest

from hrbots import core

_ids = itertools.count(1000)
MISSING = object()  # "argument not passed" (Discord keeps existing components)


class FakeMessage:
    def __init__(self, channel, content=None, embed=None, view=None, ephemeral=False, to=None):
        self.id = next(_ids)
        self.channel = channel
        self.ephemeral = ephemeral
        self.to = to
        self.author = channel.bot_user
        self.components = []
        self.set(content, embed, view)

    def set(self, content=None, embed=None, view=MISSING, **_):
        if content is not None:
            assert len(content) <= 2000, f"content too long ({len(content)})"
            self.content = content
        elif not hasattr(self, "content"):
            self.content = ""
        if embed is not None:
            d = embed.to_dict()
            assert len(d.get("fields", [])) <= 25
            for f in d.get("fields", []):
                assert len(f["value"]) <= 1024 and f["value"], f
                assert len(f["name"]) <= 256
            assert len(d.get("title", "")) <= 256
        if view is MISSING:
            return
        self.components = []
        if view is not None:
            assert len(view.children) <= 25
            for item in view.children:
                cid = item.custom_id
                assert len(cid) <= 100, cid
                if isinstance(item, discord.ui.Select):
                    assert 1 <= len(item.options) <= 25
                    assert item.max_values <= len(item.options)
                    for o in item.options:
                        assert len(o.label) <= 100
                self.components.append(item)

    async def edit(self, content=None, embed=None, view=MISSING, **kw):
        self.set(content, embed, view)


class FakeChannel:
    def __init__(self, cid, bot_user):
        self.id = cid
        self.bot_user = bot_user
        self.messages: list[FakeMessage] = []

    async def send(self, content=None, embed=None, view=None, **_):
        m = FakeMessage(self, content, embed, view if view is not None else MISSING)
        self.messages.append(m)
        return m

    async def fetch_message(self, mid):
        return next(m for m in self.messages if m.id == mid)

    async def history(self, limit=15):
        for m in reversed(self.messages[-limit:]):
            yield m


class Perms:
    manage_guild = False
    manage_channels = False


class FakeUser:
    def __init__(self, uid):
        self.id = uid
        self.display_name = f"P{uid}"
        self.guild_permissions = Perms()


class FakeResponse:
    def __init__(self, inter):
        self.inter = inter
        self.done = False

    def is_done(self):
        return self.done

    async def send_message(self, content=None, embed=None, view=None, ephemeral=False, **_):
        assert not self.done, "responded twice"
        self.done = True
        ch = self.inter.channel
        m = FakeMessage(ch, content, embed, view if view is not None else MISSING,
                        ephemeral=ephemeral, to=self.inter.user.id)
        ch.messages.append(m)

    async def edit_message(self, content=None, embed=None, view=MISSING, **kw):
        assert not self.done, "responded twice"
        self.done = True
        await self.inter.message.edit(content=content, embed=embed, view=view, **kw)


class FakeFollowup:
    def __init__(self, inter):
        self.inter = inter

    async def send(self, content=None, ephemeral=False, **kw):
        ch = self.inter.channel
        ch.messages.append(FakeMessage(ch, content, kw.get("embed"), kw.get("view") or MISSING,
                                       ephemeral=ephemeral, to=self.inter.user.id))


class FakeInteraction:
    def __init__(self, channel, user, message=None, values=None):
        self.channel = channel
        self.channel_id = channel.id
        self.guild = object()
        self.guild_id = 1
        self.user = user
        self.message = message
        self.data = {"values": values or []}
        self.response = FakeResponse(self)
        self.followup = FakeFollowup(self)


class FakeBot:
    def __init__(self):
        self.user = FakeUser(1)
        self.channels = {}

    def add_dynamic_items(self, *items):
        self.items = items

    def get_channel(self, cid):
        return self.channels.get(cid)


def setup_cog(tmp_path, monkeypatch, module):
    monkeypatch.setattr(core, "DATA_DIR", tmp_path)
    bot = FakeBot()
    ch = FakeChannel(555, bot.user)
    bot.channels[ch.id] = ch
    cog = module.__dict__[[k for k in module.__dict__ if k.endswith("Cog") and k != "Cog"][0]](bot)
    return bot, ch, cog


PATTERN = re.compile(r"(?P<p>\w+):(?P<ch>\d+):(?P<gid>[0-9a-f]+):(?P<act>[a-z_]+):(?P<arg>[\w-]*)(?::sel)?$")


def find(ch, act, user=None, prefix=None, arg_start=""):
    """Latest component with this action (and game prefix) that `user` can see."""
    for m in reversed(ch.messages):
        if m.ephemeral and m.to != user:
            continue
        for item in m.components:
            mt = PATTERN.match(item.custom_id)
            assert mt, item.custom_id
            if mt["act"] == act and (prefix is None or mt["p"] == prefix) \
                    and mt["arg"].startswith(arg_start):
                return m, item, mt
    return None


async def click(cog, ch, users, uid, act, values=None, expect_ok=True, arg_start=""):
    hit = find(ch, act, uid, cog.ui.prefix, arg_start)
    assert hit, f"no {act} component visible to {uid}"
    m, item, mt = hit
    inter = FakeInteraction(ch, users[uid], m, values)
    before = len(ch.messages)
    await cog.on_component(inter, int(mt["ch"]), mt["gid"], mt["act"], mt["arg"], values or [])
    errs = [x for x in ch.messages[before:] if x.ephemeral and x.content.startswith("⚠️")]
    if expect_ok:
        assert not errs, f"{act} by {uid}: {errs[0].content}"
    return inter


async def start_lobby(cog, ch, n, toggles=()):
    users = {uid: FakeUser(uid) for uid in range(10, 10 + n)}
    host = users[10]
    inter = FakeInteraction(ch, host)
    await cog.new.callback(cog, inter, None)
    lobby = ch.messages[-1]
    for uid in list(users)[1:]:
        await click(cog, ch, users, uid, "join")
    for key in toggles:
        m, item, mt = next((m, i, PATTERN.match(i.custom_id)) for m in reversed(ch.messages)
                           for i in m.components if i.custom_id.endswith(f":toggle:{key}"))
        await cog.on_component(FakeInteraction(ch, host, m), int(mt["ch"]), mt["gid"], "toggle", key, [])
    await click(cog, ch, users, 10, "start")
    # everyone checks their role
    for uid in users:
        await click(cog, ch, users, uid, "role")
    return users


@pytest.mark.parametrize("n,seed", [(5, 1), (6, 2), (7, 3), (8, 4), (9, 5), (10, 6), (5, 7), (7, 8)])
def test_secret_gov_full_game(tmp_path, monkeypatch, n, seed):
    from hrbots.secret_gov import cog as module, engine as E
    bot, ch, cog = setup_cog(tmp_path, monkeypatch, module)
    rng = random.Random(seed)

    async def run():
        users = await start_lobby(cog, ch, n)
        table = cog.store.get(ch.id)
        g = table.game
        # a non-president trying to nominate is refused
        other = next(p for p in g.alive if p != g.president)
        await click(cog, ch, users, other, "nominate", [str(g.eligible_chancellors()[0])], expect_ok=False)
        assert g.phase == E.NOMINATE
        for _ in range(400):
            if cog.store.get(ch.id) is None:
                break
            if g.phase == E.NOMINATE:
                await click(cog, ch, users, g.president, "nominate", [str(rng.choice(g.eligible_chancellors()))])
            elif g.phase == E.VOTE:
                for p in list(g.alive):
                    if g.phase != E.VOTE:
                        break
                    await click(cog, ch, users, p, "vote" if True else None)  # uses latest vote buttons
                    # click() takes the first matching button (yes); vote again randomly to change it
                    if g.phase == E.VOTE and rng.random() < 0.4:
                        m, item, mt = next((m, i, PATTERN.match(i.custom_id)) for m in reversed(ch.messages)
                                           for i in m.components if ":vote:n_" in i.custom_id)
                        await cog.on_component(FakeInteraction(ch, users[p], m), int(mt["ch"]),
                                               mt["gid"], "vote", mt["arg"], [])
            elif g.phase == E.LEG_PRES:
                await click(cog, ch, users, g.president, "hand")
                await click(cog, ch, users, g.president, "discard")
            elif g.phase == E.LEG_CHAN:
                await click(cog, ch, users, g.chancellor, "hand")
                if g.veto_available() and rng.random() < 0.4:
                    await click(cog, ch, users, g.chancellor, "veto")
                else:
                    await click(cog, ch, users, g.chancellor, "enact")
            elif g.phase == E.VETO:
                await click(cog, ch, users, g.president, "veto_answer")
            elif g.phase == E.POWER:
                if g.pending_power == E.PEEK:
                    await click(cog, ch, users, g.president, "peek")
                else:
                    await click(cog, ch, users, g.president, "power", [str(rng.choice(g.power_targets()))])
            # board / notes / history commands must render at any point
            for cmd in (cog.board, cog.history, cog.notes, cog.role):
                inter = FakeInteraction(ch, users[g.president])
                if cog.store.get(ch.id):
                    await cmd.callback(cog, inter)
        assert cog.store.get(ch.id) is None, "game did not finish"
        assert g.phase == E.OVER
        assert any("win" in (m.content or "") for m in ch.messages if not m.ephemeral)
        # no private info leaked into public messages
        for m in ch.messages:
            if not m.ephemeral:
                assert "Your hand" not in m.content and "Top three" not in m.content
        # exactly one vote message per election (the last one may have ended the game)
        vote_msgs = sum(1 for m in ch.messages if not m.ephemeral and (m.content.startswith("🗳️ **Vote") or m.content == "🗳️ Voting closed."))
        elections = sum(1 for h in g.history if not h.get("chaos"))
        assert vote_msgs in (elections, elections + 1), (vote_msgs, elections)
        # one prompt per step: no duplicate consecutive "draw your three" prompts
        prompts = [m.content for m in ch.messages if not m.ephemeral and "draw your three" in m.content]
        assert len(prompts) == sum(1 for h in g.history if not h.get("chaos") and not h.get("rejected"))

    asyncio.run(run())


@pytest.mark.parametrize("n,seed,toggles", [
    (5, 1, ()), (6, 2, ("seer",)), (7, 3, ("warden", "mimic")), (8, 4, ("warden", "phantom", "seer")),
    (10, 5, ("mimic", "phantom", "rogue", "seer")), (9, 6, ("oracle",)),  # oracle toggled OFF
])
def test_quest_full_game(tmp_path, monkeypatch, n, seed, toggles):
    from hrbots.quest import cog as module, engine as E
    bot, ch, cog = setup_cog(tmp_path, monkeypatch, module)
    rng = random.Random(seed)

    async def run():
        users = await start_lobby(cog, ch, n, toggles)
        g = cog.store.get(ch.id).game
        for _ in range(300):
            if cog.store.get(ch.id) is None:
                break
            if g.phase == E.PROPOSE:
                await click(cog, ch, users, g.leader, "propose",
                            [str(p) for p in rng.sample(g.seats, g.team_size())])
            elif g.phase == E.VOTE:
                for p in g.seats:
                    if g.phase != E.VOTE:
                        break
                    want = "y" if rng.random() < 0.6 else "n"
                    m, item, mt = next((m, i, PATTERN.match(i.custom_id)) for m in reversed(ch.messages)
                                       for i in m.components if f":vote:{want}_" in i.custom_id)
                    await cog.on_component(FakeInteraction(ch, users[p], m), int(mt["ch"]), mt["gid"],
                                           "vote", mt["arg"], [])
            elif g.phase == E.QUEST:
                for p in list(g.team):
                    if g.phase != E.QUEST:
                        break
                    await click(cog, ch, users, p, "card_open")
                    m, _, _ = find(ch, "card", p)
                    wants_fail = (not g.is_good(p)) and rng.random() < 0.5
                    item = [i for i in m.components if (":card:f_" in i.custom_id) == wants_fail][0]
                    mt = PATTERN.match(item.custom_id)
                    if g.is_good(p):
                        assert all(":card:f_" not in i.custom_id for i in m.components)
                    await cog.on_component(FakeInteraction(ch, users[p], m), int(mt["ch"]), mt["gid"],
                                           "card", mt["arg"], [])
            elif g.phase == E.SEER:
                await click(cog, ch, users, g.seer_holder, "seer", [str(rng.choice(g.seer_targets()))])
            elif g.phase == E.ASSASSINATE:
                await click(cog, ch, users, g.assassin(), "assassinate",
                            [str(rng.choice(g.assassin_choices()))])
            if cog.store.get(ch.id):
                for cmd in (cog.board, cog.history, cog.notes, cog.role):
                    await cmd.callback(cog, FakeInteraction(ch, users[g.leader]))
        assert cog.store.get(ch.id) is None, "game did not finish"
        assert g.winner in ("good", "evil")
        if "oracle" in toggles:
            assert "oracle" not in g.specials
        for m in ch.messages:
            if not m.ephemeral:
                assert "You are **" not in m.content
        vote_msgs = sum(1 for m in ch.messages if not m.ephemeral and (m.content.startswith("🗳️ **Vote") or m.content.startswith("🗳️ Voting closed")))
        assert vote_msgs == len(g.history), (vote_msgs, len(g.history))
        quest_msgs = sum(1 for m in ch.messages if not m.ephemeral and m.content.startswith("🧭 **"))
        assert quest_msgs == sum(1 for h in g.history if h["approved"])

    asyncio.run(run())


def test_rules_text_fits(tmp_path, monkeypatch):
    from hrbots.secret_gov import cog as sg
    from hrbots.quest import cog as qs
    for t in core.load_themes("secret_gov").values():
        assert len(sg.rules_text(t)) <= 2000
    for t in core.load_themes("quest").values():
        assert len(qs.rules_text(t)) <= 2000


def test_restart_reloads_tables(tmp_path, monkeypatch):
    from hrbots.secret_gov import cog as module
    bot, ch, cog = setup_cog(tmp_path, monkeypatch, module)
    asyncio.run(start_lobby(cog, ch, 5))
    gid = cog.store.get(ch.id).game_id
    bot2, ch2, cog2 = setup_cog(tmp_path, monkeypatch, module)
    t = cog2.store.get(ch.id)
    assert t is not None and t.game_id == gid and t.started
