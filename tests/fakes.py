"""Fake Discord objects that copy the parts of discord.py the bot uses.

Every click goes through the real custom IDs parsed with the bot's own pattern, and
Discord's size limits are checked on every message, embed and component.
"""
from __future__ import annotations

import asyncio
import itertools
import re

import discord

from sdgsystem.store import Store

_ids = itertools.count(10_000)
MISSING = object()   # "argument not passed" (Discord keeps existing components)
PATTERN = re.compile(r"(?P<p>\w+):(?P<ch>\d+):(?P<gid>[0-9a-f]+):(?P<act>[a-z_]+):(?P<arg>[\w-]*)(?::sel)?$")


class Perms:
    def __init__(self, admin=False):
        self.manage_guild = admin
        self.manage_channels = admin
        self.administrator = False


class FakeRole:
    def __init__(self, guild, name, rid=None):
        self.id = rid or next(_ids)
        self.name = name
        self.guild = guild
        self.deleted = False

    async def delete(self, reason=None):
        self.deleted = True
        self.guild.roles.pop(self.id, None)

    def __hash__(self):
        return hash(("role", self.id))

    def __eq__(self, other):
        return getattr(other, "id", None) == self.id


class FakeMember:
    def __init__(self, guild, uid, name=None, admin=False, bot=False):
        self.id = uid
        self.display_name = name or f"P{uid}"
        self.name = self.display_name
        self.guild = guild
        self.guild_permissions = Perms(admin)
        self.roles: list = []
        self.bot = bot
        self.dms: list[str] = []
        self.dm_closed = False
        self.mention = f"<@{uid}>"

    async def add_roles(self, *roles, reason=None):
        for r in roles:
            if r not in self.roles:
                self.roles.append(r)

    async def remove_roles(self, *roles, reason=None):
        self.roles = [r for r in self.roles if r not in roles]

    async def send(self, content=None, embed=None, **_):
        if self.dm_closed:
            raise discord.Forbidden(FakeResp(), "closed")
        assert content is None or len(content) <= 2000
        self.dms.append(content or "")

    def __hash__(self):
        return hash(("member", self.id))

    def __eq__(self, other):
        return getattr(other, "id", None) == self.id


class FakeResp:
    status = 403
    reason = "Forbidden"


class FakeMessage:
    def __init__(self, channel, content=None, embed=None, view=MISSING, ephemeral=False, to=None):
        self.id = next(_ids)
        self.channel = channel
        self.ephemeral = ephemeral
        self.to = to
        self.author = channel.bot_user
        self.components: list = []
        self.embeds: list = []
        self.pinned = False
        self.content = ""
        self.reactions: list[str] = []
        self.set(content, embed, view)

    def set(self, content=None, embed=None, view=MISSING, **_):
        if content is not None:
            assert len(content) <= 2000, f"content too long ({len(content)})"
            self.content = content
        if embed is not None:
            d = embed.to_dict()
            assert len(d.get("fields", [])) <= 25
            for f in d.get("fields", []):
                assert f["value"] and len(f["value"]) <= 1024, f
                assert len(f["name"]) <= 256
            assert len(d.get("title", "")) <= 256
            assert len(d.get("description", "")) <= 4096
            self.embeds = [embed]
        if view is MISSING:
            return
        self.components = []
        if view is not None:
            assert len(view.children) <= 25
            for item in view.children:
                if getattr(item, "url", None):
                    continue
                assert len(item.custom_id) <= 100, item.custom_id
                if isinstance(item, discord.ui.Select):
                    assert 1 <= len(item.options) <= 25
                    assert item.max_values <= len(item.options)
                    for o in item.options:
                        assert len(o.label) <= 100
                self.components.append(item)

    async def edit(self, content=None, embed=None, view=MISSING, **kw):
        self.set(content, embed, view)

    async def pin(self, reason=None):
        self.pinned = True

    async def add_reaction(self, emoji):
        self.reactions.append(emoji)

    async def reply(self, content=None, **kw):
        await self.channel.send(content)

    @property
    def text(self):
        out = self.content or ""
        for e in self.embeds:
            d = e.to_dict()
            out += "\n" + d.get("title", "") + "\n" + d.get("description", "")
            for f in d.get("fields", []):
                out += "\n" + f["name"] + "\n" + f["value"]
        return out


class FakeChannel:
    def __init__(self, guild, cid=None, name="game", overwrites=None, category=None):
        self.id = cid or next(_ids)
        self.name = name
        self.guild = guild
        self.bot_user = guild.me
        self.messages: list[FakeMessage] = []
        self.overwrites: dict = dict(overwrites or {})
        self.category = category
        self.deleted = False

    async def send(self, content=None, embed=None, view=None, **_):
        m = FakeMessage(self, content, embed, view if view is not None else MISSING)
        self.messages.append(m)
        return m

    async def fetch_message(self, mid):
        for m in self.messages:
            if m.id == mid:
                return m
        raise discord.NotFound(FakeResp(), "gone")

    async def history(self, limit=15):
        for m in reversed(self.messages[-limit:]):
            yield m

    async def set_permissions(self, target, overwrite=MISSING, reason=None, **perms):
        if overwrite is None:
            self.overwrites.pop(target, None)
            return
        if overwrite is MISSING:
            ow = self.overwrites.get(target, discord.PermissionOverwrite())
            ow = discord.PermissionOverwrite.from_pair(*ow.pair())
            ow.update(**perms)
        else:
            ow = overwrite
        self.overwrites[target] = ow

    async def edit(self, overwrites=None, reason=None, **_):
        if overwrites is not None:
            self.overwrites = dict(overwrites)

    async def delete(self, reason=None):
        self.deleted = True
        self.guild.channels.pop(self.id, None)

    def can_send(self, member) -> bool:
        ow = self.overwrites.get(member)
        return not (ow and ow.send_messages is False)

    def can_view(self, member) -> bool:
        ow = self.overwrites.get(member)
        if ow and ow.view_channel is not None:
            return ow.view_channel
        default = self.overwrites.get(self.guild.default_role)
        return not (default and default.view_channel is False)

    @property
    def public(self):
        return [m for m in self.messages if not m.ephemeral]


class FakeGuild:
    def __init__(self, gid=1):
        self.id = gid
        self.default_role = FakeRole(self, "@everyone", rid=gid)
        self.roles = {self.default_role.id: self.default_role}
        self.members: dict[int, FakeMember] = {}
        self.channels: dict[int, FakeChannel] = {}
        self.me = FakeMember(self, 1, "Bot", bot=True)
        self.members[1] = self.me
        self.fail_channels = False

    def add_member(self, uid, **kw) -> FakeMember:
        m = FakeMember(self, uid, **kw)
        self.members[uid] = m
        return m

    def get_member(self, uid):
        return self.members.get(uid)

    def get_role(self, rid):
        return self.roles.get(rid)

    def get_channel(self, cid):
        return self.channels.get(cid)

    async def create_role(self, name, mentionable=False, reason=None):
        r = FakeRole(self, name)
        self.roles[r.id] = r
        return r

    async def create_category(self, name, overwrites=None):
        if self.fail_channels:
            raise discord.Forbidden(FakeResp(), "no")
        c = FakeChannel(self, name=name, overwrites=overwrites)
        self.channels[c.id] = c
        return c

    async def create_text_channel(self, name, category=None, overwrites=None):
        c = FakeChannel(self, name=name, overwrites=overwrites, category=category)
        self.channels[c.id] = c
        return c


class FakeTree:
    def __init__(self):
        self.commands = {}

    def add_command(self, cmd):
        self.commands[cmd.name] = cmd

    def remove_command(self, name):
        self.commands.pop(name, None)

    def get_commands(self):
        return list(self.commands.values())


class FakeBot:
    def __init__(self, store, guild):
        self.store = store
        self.guild = guild
        self.user = guild.me
        self.tree = FakeTree()
        self.cogs = {}
        self.start_schedulers = False

    def add_dynamic_items(self, *items):
        pass

    def get_guild(self, gid):
        return self.guild if gid == self.guild.id else None

    def get_channel(self, cid):
        return self.guild.channels.get(cid)

    async def fetch_channel(self, cid):
        ch = self.get_channel(cid)
        if ch is None:
            raise discord.NotFound(FakeResp(), "x")
        return ch

    def get_user(self, uid):
        return self.guild.members.get(uid)

    async def fetch_user(self, uid):
        u = self.get_user(uid)
        if u is None:
            raise discord.NotFound(FakeResp(), "x")
        return u


class FakeResponse:
    def __init__(self, inter):
        self.inter = inter
        self.done = False
        self.modal = None

    def is_done(self):
        return self.done

    async def send_message(self, content=None, embed=None, view=None, ephemeral=False, **_):
        assert not self.done, "responded twice"
        self.done = True
        ch = self.inter.channel
        ch.messages.append(FakeMessage(ch, content, embed, view if view is not None else MISSING,
                                       ephemeral=ephemeral, to=self.inter.user.id))

    async def edit_message(self, content=None, embed=None, view=MISSING, **kw):
        assert not self.done, "responded twice"
        self.done = True
        await self.inter.message.edit(content=content, embed=embed, view=view)

    async def defer(self, ephemeral=False, **_):
        assert not self.done
        self.done = True

    async def send_modal(self, modal):
        assert not self.done
        self.done = True
        self.modal = modal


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
        self.guild = channel.guild
        self.guild_id = channel.guild.id
        self.user = user
        self.message = message
        self.data = {"values": values or []}
        self.response = FakeResponse(self)
        self.followup = FakeFollowup(self)
        self.type = discord.InteractionType.component


# ---------------------------------------------------------------- harness
class World:
    """One server, one game channel, a store, a bot and whichever game cogs you add."""

    def __init__(self, tmp_path, n_people=12):
        self.guild = FakeGuild()
        self.channel = FakeChannel(self.guild, name="game")
        self.guild.channels[self.channel.id] = self.channel
        self.people = {uid: self.guild.add_member(uid) for uid in range(100, 100 + n_people)}
        self.store = Store(str(tmp_path / "test.db"))
        self.bot = FakeBot(self.store, self.guild)

    def crashes(self) -> list[str]:
        """Replies produced by an unexpected exception anywhere (Guard turns them into text)."""
        out = []
        for ch in list(self.guild.channels.values()):
            out += [m.content for m in ch.messages if "Something went wrong" in (m.content or "")
                    or "hiccupped" in (m.content or "")]
        return out

    async def open(self, *cog_classes):
        await self.store.open()
        cogs = []
        for cls in cog_classes:
            cog = cls(self.bot)
            self.bot.cogs[cls.__name__] = cog
            await cog.cog_load()
            cogs.append(cog)
        return cogs

    def cmd(self, cog, path: str):
        node = cog.group
        for part in path.split():
            node = node.get_command(part)
        return node

    async def run(self, cog, path, user, channel=None, **kw):
        inter = FakeInteraction(channel or self.channel, user)
        await self.cmd(cog, path).callback(inter, **kw)
        return inter

    def find(self, act, user=None, prefix=None, arg_start="", channel=None):
        ch = channel or self.channel
        for m in reversed(ch.messages):
            if m.ephemeral and m.to != user:
                continue
            for item in m.components:
                mt = PATTERN.match(item.custom_id)
                assert mt, item.custom_id
                if mt["act"] == act and (prefix is None or mt["p"] == prefix) and mt["arg"].startswith(arg_start):
                    return m, item, mt
        return None

    async def click(self, cog, uid, act, values=None, expect_ok=True, arg_start="", channel=None):
        ch = channel or self.channel
        hit = self.find(act, uid, cog.ui.prefix, arg_start, ch)
        assert hit, f"no {act} component visible to {uid}"
        m, item, mt = hit
        inter = FakeInteraction(ch, self.people.get(uid) or self.guild.members[uid], m, values)
        before = len(ch.messages)
        await cog.on_component(inter, int(mt["ch"]), mt["gid"], mt["act"], mt["arg"], values or [])
        errs = [x for x in ch.messages[before:] if x.ephemeral and x.content.startswith("⚠️")]
        if expect_ok:
            assert not errs, f"{act} by {uid}: {errs[0].content}"
        return errs

    async def lobby(self, cog, players, host=100, extra_clicks=()):
        await self.run(cog, "new", self.people[host])
        for uid in players:
            if uid != host:
                await self.click(cog, uid, "join")
        if host not in players:
            await self.click(cog, host, "leave")
        for act, arg in extra_clicks:
            await self.click(cog, host, act, arg_start=arg)
        await self.click(cog, host, "start")
        return cog.table_in_channel(self.channel.id)


def run(coro):
    return asyncio.run(coro)
