"""Private, stateless lessons for both games (same design as The Modfather's /learn).

Never reads or changes a live game. Examples use the default theme names; other themes
rename things but the rules are the same.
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
    Lesson("gov_basics", "/gov: teams and how to win",
        "In the hidden-government game most players are **Reformists**. A few are secret **Usurpers**, and one "
        "of them is **the Tyrant**. Usurpers know each other. Reformists win by passing 5 Reform policies or by "
        "exiling the Tyrant. Usurpers win by passing 6 Decrees, or by getting the Tyrant elected **Steward** once "
        "3 Decrees are on the board.",
        "Three Decrees are down. The Tyrant is nominated as Steward and the vote passes. What happens?",
        ("Nothing special; the round continues", "The Usurpers win immediately", "The Tyrant is exiled"), 1,
        "After 3 Decrees, electing the Tyrant as Steward ends the game for the Usurpers. That's why late-game "
        "votes get tense, and why the bot announces 'confirmed not the Tyrant' when someone else is elected.",
        "Re-read the Usurpers' second way to win."),
    Lesson("gov_round", "/gov: a round step by step",
        "Each round the **Speaker** (rotating around the table) nominates a **Steward**. Everyone votes; a strict "
        "majority elects them. The Speaker draws 3 policies, secretly discards 1 and passes 2; the Steward enacts "
        "1. The last elected Speaker and Steward can't be nominated next time (with 5 players left, only the last "
        "Steward is blocked). Three failed governments in a row force the top policy into effect.",
        "7 players are alive and the vote is 3 Aye, 4 Nay. What happens?",
        ("The government is elected", "It fails and the failed-government tracker moves up", "It's a tie, so it's re-voted"), 1,
        "A strict majority is needed. 3 of 7 isn't one, so the government fails and the tracker advances. Three "
        "failures in a row and the top policy is enacted without a government.",
        "Is 3 out of 7 more than half?"),
    Lesson("gov_powers", "/gov: powers and veto",
        "Some Decree slots give the Speaker a **power** once enacted: inspect someone's party, look at the top 3 "
        "policies, choose the next Speaker, or exile a player. The board shows which slots have powers for your "
        "player count. After 5 Decrees the Steward may propose a **veto**; if the Speaker agrees, both cards are "
        "discarded and it counts as a failed government.",
        "You're Speaker and inspect the Tyrant. What does the bot show you?",
        ("The Tyrant", "Usurper", "Nothing; the Tyrant can't be inspected"), 1,
        "Inspection shows party, not role, so the Tyrant shows as a Usurper. You may share what you saw or lie.",
        "Inspection reveals a team, not a specific role."),
    Lesson("gov_claims", "/gov: card claims",
        "Players often say what they drew. Use `/gov claim cards:` to record it: 3 letters as Speaker, 2 as "
        "Steward (R for Reform, D for Decree in the default theme). `/gov claims` lines up each government's two "
        "claims and flags ones that can't both be true. Claims are never checked against the real cards.",
        "The Speaker claims they drew RRD. The Steward claims they got DD. What does the board show?",
        ("Nothing unusual", "A conflict, because RRD minus one card can't be DD", "The real cards"), 1,
        "From R, R, D the Speaker could pass RR or RD, never DD. Someone is lying (or misremembering), and the "
        "board flags it. It never reveals the real cards.",
        "Take one card away from R, R, D. Can you be left with two Ds?"),
    Lesson("quest_basics", "/quest: teams, quests and cards",
        "In the quest-team game most players are **Explorers** and a few are hidden **Saboteurs**, who know each "
        "other. The **Expedition Leader** picks a party; everyone votes. An approved party plays secret cards: "
        "Explorers must play **Succeed**, Saboteurs may play **Sabotage**. One Sabotage fails an expedition (the "
        "starred 4th expedition with 7+ players needs two). Three successes or three failures decide it.",
        "You're an Explorer on a party. Which cards can you play?",
        ("Succeed or Sabotage", "Only Succeed", "Only Sabotage"), 1,
        "Explorers can only play Succeed. The bot doesn't even show you a Sabotage button. Any Sabotage card came "
        "from a Saboteur.",
        "Think about which team wants expeditions to fail."),
    Lesson("quest_votes", "/quest: leadership and rejected parties",
        "Leadership passes one seat after **every** vote, approved or not. If five parties in a row are rejected "
        "on the same expedition, the Saboteurs win. Rejecting is a real cost, so it's information too.",
        "Four parties have been rejected on this expedition. What happens if the next one is rejected?",
        ("Nothing; voting continues", "The Saboteurs win", "The expedition counts as failed"), 1,
        "The fifth rejection in a row on one expedition wins it for the Saboteurs. The bot warns you on that vote.",
        "The board's rejection tracker has five slots."),
    Lesson("quest_roles", "/quest: the Cartographer and the Hunter",
        "With the **Cartographer** on, one Explorer knows the Saboteurs (except the **Ghost**, if used). The "
        "Saboteurs get a **Hunter**: if the Explorers complete three expeditions, the Hunter names who they think "
        "the Cartographer is. A hit wins for the Saboteurs. The **Scout** sees the Cartographer and the "
        "**Forger** without knowing which is which; the **Drifter** is a Saboteur who doesn't know the others.",
        "Explorers just completed their third expedition. Is the game over?",
        ("Yes, the Explorers win", "Not yet: the Hunter gets one guess at the Cartographer", "The Saboteurs win"), 1,
        "If a Hunter is in play, they get one guess. The Cartographer has to help without being obvious.",
        "Remember what the Hunter is for."),
    Lesson("fair_play", "Fair play, deadlines and substitutes",
        "Private information stays private: don't screenshot or paste your role, hand, or results. You can claim "
        "anything out loud, true or false. Eliminated players stay silent in the game channel. With deadlines on, "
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
    embed.set_footer(text=f"Lesson {index + 1}/{len(LESSONS)} · names vary by theme · no live game is read or changed")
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
