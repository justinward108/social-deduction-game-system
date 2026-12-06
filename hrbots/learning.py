"""Private, stateless lessons for both games (same design as The Modfather's /learn).

Never reads or changes a live game. Lessons use the games' real names; a game run with
another theme renames things but the rules are the same. All text is original wording.
"""
from __future__ import annotations

from dataclasses import dataclass

import discord

from . import config


@dataclass(frozen=True)
class Lesson:
    key: str
    title: str
    text: str
    question: str
    answers: tuple[str, str, str]
    correct: int
    explanation: str
    hint: str


LESSONS = (
    Lesson("sh_basics", "Secret Hitler: teams and how to win",
        "Most players are **Liberals**. A few are secret **Fascists**, and one of them is **Hitler**. Fascists "
        "know each other and know who Hitler is; Hitler only knows them in 5–6 player games. Liberals win by "
        "enacting 5 Liberal policies or by executing Hitler. Fascists win by enacting 6 Fascist policies, or by "
        "getting Hitler elected **Chancellor** once 3 Fascist policies are down.",
        "Three Fascist policies are down. Hitler is nominated as Chancellor and the vote passes. What happens?",
        ("Nothing special; the round continues", "The Fascists win immediately", "Hitler is executed"), 1,
        "After 3 Fascist policies, electing Hitler as Chancellor ends the game for the Fascists. That's why "
        "late-game votes get tense, and why the bot announces 'confirmed not Hitler' when someone else is elected.",
        "Re-read the Fascists' second way to win."),
    Lesson("sh_round", "Secret Hitler: a round step by step",
        "Each round the **President** (rotating around the table) nominates a **Chancellor**. Everyone votes "
        "Ja! or Nein; a strict majority elects them. The President draws 3 policies, secretly discards 1 and "
        "passes 2; the Chancellor enacts 1. The last elected President and Chancellor can't be nominated next "
        "time (with 5 players left, only the last Chancellor is blocked). Three failed governments in a row "
        "force the top policy into effect.",
        "7 players are alive and the vote is 3 Ja!, 4 Nein. What happens?",
        ("The government is elected", "It fails and the election tracker moves up", "It's a tie, so it's re-voted"), 1,
        "A strict majority is needed. 3 of 7 isn't one, so the government fails and the tracker advances. Three "
        "failures in a row and the top policy is enacted without a government.",
        "Is 3 out of 7 more than half?"),
    Lesson("sh_powers", "Secret Hitler: powers and veto",
        "Some Fascist policy slots give the President a **power** once enacted: investigate someone's party, "
        "peek at the top 3 policies, call a special election, or execute a player. The board shows which slots "
        "have powers for your player count. After 5 Fascist policies the Chancellor may propose a **veto**; if "
        "the President agrees, both cards are discarded and it counts as a failed government.",
        "You're President and investigate Hitler. What does the bot show you?",
        ("Hitler", "Fascist", "Nothing; Hitler can't be investigated"), 1,
        "Investigation shows party, not role, so Hitler shows as a Fascist. You may share what you saw or lie.",
        "Investigation reveals a party, not a specific role."),
    Lesson("sh_claims", "Secret Hitler: card claims",
        "Players usually say what they drew. Use `/sh claim cards:` to record it: 3 letters as President, 2 as "
        "Chancellor (L for Liberal, F for Fascist). `/sh claims` lines up each government's two claims and flags "
        "ones that can't both be true. Claims are never checked against the real cards.",
        "The President claims they drew LLF. The Chancellor claims they got FF. What does the board show?",
        ("Nothing unusual", "A conflict, because LLF minus one card can't be FF", "The real cards"), 1,
        "From L, L, F the President could pass LL or LF, never FF. Someone is lying (or misremembering), and the "
        "board flags it. It never reveals the real cards.",
        "Take one card away from L, L, F. Can you be left with two Fs?"),
    Lesson("avalon_basics", "Avalon: teams, quests and cards",
        "Most players are **Loyal Servants of Arthur** and a few are hidden **Minions of Mordred**, who know each "
        "other. The **Leader** picks a team; everyone votes. An approved team plays secret cards: good players "
        "must play **Success**, evil players may play **Fail**. One Fail ruins a quest (the starred 4th quest "
        "with 7+ players needs two). Three successes or three failures decide it.",
        "You're a Loyal Servant on a team. Which cards can you play?",
        ("Success or Fail", "Only Success", "Only Fail"), 1,
        "Good players can only play Success. The bot doesn't even show you a Fail button. Any Fail card came from "
        "a Minion of Mordred.",
        "Think about which side wants quests to fail."),
    Lesson("avalon_votes", "Avalon: leadership and rejected teams",
        "Leadership passes one seat after **every** vote, approved or not. If five teams in a row are rejected on "
        "the same quest, evil wins. Rejecting has a real cost, so it's information too.",
        "Four teams have been rejected on this quest. What happens if the next one is rejected?",
        ("Nothing; voting continues", "Evil wins", "The quest counts as failed"), 1,
        "The fifth rejection in a row on one quest wins it for evil. The bot warns you on that vote.",
        "The board's rejection tracker has five slots."),
    Lesson("avalon_roles", "Avalon: Merlin, the Assassin and friends",
        "**Merlin** knows the Minions of Mordred (except **Mordred**, if he's in play). Evil gets **the Assassin**: "
        "if good completes three quests, the Assassin names who they think Merlin is, and a hit wins for evil. "
        "**Percival** sees Merlin and **Morgana** without knowing which is which. **Oberon** is evil but doesn't "
        "know the other Minions, they don't know him, and he isn't in their chat.",
        "Good just completed its third quest. Is the game over?",
        ("Yes, good wins", "Not yet: the Assassin gets one guess at Merlin", "Evil wins"), 1,
        "With Merlin in play, the Assassin gets one guess. Merlin has to help without being obvious.",
        "Remember what the Assassin is for."),
    Lesson("fair_play", "Fair play, deadlines and substitutes",
        "Private information stays private: don't screenshot or paste your role, hand, or results. You can claim "
        "anything out loud, true or false. Executed players stay silent in the game channel. With deadlines on, "
        "a missed step gets a default action (a missed vote counts as no). If you need to leave, use `quit` so "
        "the host can bring in a substitute.",
        "Someone asks you to prove your role by posting a screenshot of it. What do you do?",
        ("Post the screenshot", "Make a claim in words instead", "DM it to them"), 1,
        "Claims are part of the game; proof isn't. Use your words (and `claim` if you like). Sharing private "
        "messages breaks the game.",
        "The game is about words and votes, not evidence."),
)


def page(owner: int, index: int, answer: int | None = None):
    lesson = LESSONS[index]
    embed = discord.Embed(title=f"Learn · {lesson.title}", description=lesson.text, color=0x5865F2)
    embed.add_field(name="Try it (private practice)", value=lesson.question, inline=False)
    if answer is not None:
        correct = answer == lesson.correct
        embed.add_field(name="✓ That's right" if correct else "Try again",
                        value=lesson.explanation if correct else lesson.hint, inline=False)
        embed.color = 0x58B368 if correct else 0xE0A43A
    embed.set_footer(text=f"Lesson {index + 1}/{len(LESSONS)} · no live game is read or changed")
    view = discord.ui.View(timeout=1)
    view.add_item(discord.ui.Select(
        placeholder="Jump to a topic", custom_id=f"learn:{owner}:{index}:topic", row=0,
        options=[discord.SelectOption(label=l.title[:100], value=str(i), default=i == index)
                 for i, l in enumerate(LESSONS)]))
    for i, label in enumerate(lesson.answers):
        view.add_item(discord.ui.Button(label=label[:80], custom_id=f"learn:{owner}:{index}:answer{i}", row=i + 1))
    for label, dest, disabled, action in (("Back", index - 1, index == 0, "back"),
                                          ("Next", index + 1, index == len(LESSONS) - 1, "next"),
                                          ("Start over", 0, False, "restart")):
        view.add_item(discord.ui.Button(label=label, style=discord.ButtonStyle.primary, disabled=disabled, row=4,
                                        custom_id=f"learn:{owner}:{max(0, min(dest, len(LESSONS) - 1))}:{action}"))
    view.add_item(discord.ui.Button(label="Player guide", url=config.PLAYER_GUIDE, row=4))
    return embed, view


async def handle(inter: discord.Interaction, custom_id: str):
    """Owner-checked and stateless, so old lesson cards keep working after a restart."""
    try:
        prefix, owner, index, action = custom_id.split(":")
        owner, index = int(owner), int(index)
        if owner != inter.user.id:
            await inter.response.send_message("This is someone else's lesson. Run `/learn` to open your own.",
                                              ephemeral=True)
            return
        if prefix != "learn" or not 0 <= index < len(LESSONS):
            raise ValueError()
        answer = None
        if action == "topic":
            index = int(inter.data["values"][0])
            if not 0 <= index < len(LESSONS):
                raise ValueError()
        elif action.startswith("answer"):
            answer = int(action.removeprefix("answer"))
            if answer not in (0, 1, 2):
                raise ValueError()
        elif action not in ("back", "next", "restart"):
            raise ValueError()
        embed, view = page(owner, index, answer)
        await inter.response.edit_message(embed=embed, view=view)
    except (ValueError, KeyError, IndexError, TypeError):
        await inter.response.send_message("That lesson control is out of date. Run `/learn` again.", ephemeral=True)
