"""The player and host guides, readable inside Discord.

The guides are the Markdown files in docs/ (so they read the same on GitHub). They're
split into pages at each "## " heading and shown privately, with a section menu and
Back / Next buttons. Owner-checked and stateless, so old guide cards keep working after
a restart.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

import discord

from .core import ROOT

FILES = {"player": ROOT / "docs" / "PLAYER_GUIDE.md", "host": ROOT / "docs" / "HOST_GUIDE.md"}
TITLES = {"player": "Player guide", "host": "Host guide"}
PAGE_LIMIT = 3800          # embed descriptions allow 4,096 characters


@dataclass(frozen=True)
class Page:
    heading: str
    text: str


def to_discord(md: str) -> str:
    """Markdown that Discord embeds don't render (tables, ### headings) into plain lines."""
    out = []
    lines = md.splitlines()
    sep = re.compile(r"^\s*\|?\s*:?-{3,}")
    for i, line in enumerate(lines):
        if sep.match(line):                                # table separator row
            continue
        if line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            cells = [c for c in cells if c]
            is_header = i + 1 < len(lines) and sep.match(lines[i + 1])
            if cells:
                out.append(f"**{' · '.join(cells)}**" if is_header else "• " + " — ".join(cells))
            continue
        m = re.match(r"^#{3,}\s+(.*)", line)
        if m:
            out.append(f"**{m.group(1)}**")
            continue
        out.append(line)
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    # links to other guide files make no sense inside Discord
    text = re.sub(r"\[([^\]]+)\]\((?!https?://)[^)]+\)", r"\1", text)
    return text.strip()


def split_long(heading: str, text: str) -> list[Page]:
    if len(text) <= PAGE_LIMIT:
        return [Page(heading, text)]
    pages, cur = [], ""
    for para in text.split("\n\n"):
        if cur and len(cur) + len(para) + 2 > PAGE_LIMIT:
            pages.append(cur)
            cur = ""
        cur += ("\n\n" if cur else "") + para
    if cur:
        pages.append(cur)
    return [Page(heading if i == 0 else f"{heading} (cont.)", p) for i, p in enumerate(pages)]


@lru_cache(maxsize=None)
def pages(guide: str) -> tuple[Page, ...]:
    raw = FILES[guide].read_text(encoding="utf-8")
    raw = re.sub(r"^# .*\n", "", raw, count=1)            # the file's own title
    parts = re.split(r"^## +(.*)$", raw, flags=re.M)
    out: list[Page] = []
    intro = to_discord(parts[0])
    if intro:
        out += split_long("Start here", intro)
    for heading, body in zip(parts[1::2], parts[2::2]):
        out += split_long(heading.strip(), to_discord(body))
    return tuple(out)


def find_section(guide: str, name: str | None) -> int:
    if not name:
        return 0
    for i, p in enumerate(pages(guide)):
        if p.heading.lower() == name.lower():
            return i
    for i, p in enumerate(pages(guide)):
        if name.lower() in p.heading.lower():
            return i
    return 0


def open_button(owner: int, guide: str, row: int | None = None) -> discord.ui.Button:
    """A button (for /help, /learn, …) that opens a guide inside Discord."""
    return discord.ui.Button(label=TITLES[guide], style=discord.ButtonStyle.secondary, row=row,
                             custom_id=f"guide:{owner}:{guide}:0:open")


def page(owner: int, guide: str, index: int):
    ps = pages(guide)
    index = max(0, min(index, len(ps) - 1))
    p = ps[index]
    embed = discord.Embed(title=f"{TITLES[guide]} · {p.heading}"[:256], description=p.text, color=0x5865F2)
    embed.set_footer(text=f"Page {index + 1}/{len(ps)} · only you can see this")
    view = discord.ui.View(timeout=1)
    view.add_item(discord.ui.Select(
        placeholder="Jump to a section", custom_id=f"guide:{owner}:{guide}:{index}:sec", row=0,
        options=[discord.SelectOption(label=pg.heading[:100], value=str(i), default=i == index)
                 for i, pg in enumerate(ps)][:25]))
    view.add_item(discord.ui.Button(label="Back", style=discord.ButtonStyle.primary, disabled=index == 0, row=1,
                                    custom_id=f"guide:{owner}:{guide}:{max(index - 1, 0)}:back"))
    view.add_item(discord.ui.Button(label="Next", style=discord.ButtonStyle.primary,
                                    disabled=index == len(ps) - 1, row=1,
                                    custom_id=f"guide:{owner}:{guide}:{min(index + 1, len(ps) - 1)}:next"))
    other = "host" if guide == "player" else "player"
    view.add_item(discord.ui.Button(label=f"Open the {TITLES[other].lower()}", row=1,
                                    custom_id=f"guide:{owner}:{other}:0:open"))
    return embed, view


async def handle(inter: discord.Interaction, custom_id: str):
    try:
        prefix, owner, guide, index, action = custom_id.split(":")
        owner, index = int(owner), int(index)
        if prefix != "guide" or guide not in FILES or action not in ("open", "sec", "back", "next"):
            raise ValueError()
        if action == "open":
            # opened from /help or /learn (possibly someone else's card): a fresh private copy
            embed, view = page(inter.user.id, guide, 0)
            if owner == inter.user.id and inter.message is not None and inter.message.embeds and \
                    (inter.message.embeds[0].title or "").startswith(tuple(TITLES.values())):
                await inter.response.edit_message(embed=embed, view=view)
            else:
                await inter.response.send_message(embed=embed, view=view, ephemeral=True)
            return
        if owner != inter.user.id:
            await inter.response.send_message("This is someone else's guide. Run `/guide` to open your own.",
                                              ephemeral=True)
            return
        if action == "sec":
            index = int(inter.data["values"][0])
        embed, view = page(owner, guide, index)
        await inter.response.edit_message(embed=embed, view=view)
    except (ValueError, KeyError, IndexError, TypeError):
        await inter.response.send_message("That guide control is out of date. Run `/guide` again.", ephemeral=True)
