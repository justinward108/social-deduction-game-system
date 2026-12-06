"""Rules engine for The Resistance: Avalon (5-10 players).

Pure Python, no Discord code. The Discord layer calls the action methods and renders
the Event objects they return. Role keys:

  good:  "servant" (Loyal Servant of Arthur), "merlin" (knows evil),
         "percival" (sees Merlin and Morgana without knowing which is which)
  evil:  "minion" (Minion of Mordred), "assassin" (names Merlin at the end),
         "morgana" (looks like Merlin to Percival), "mordred" (hidden from Merlin),
         "oberon" (doesn't know the other evil players and they don't know him)

The optional Lady of the Lake is "lady".
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Optional

from ..errors import GameError  # noqa: F401  (re-exported)
from ..serial import int_keys, opt_int, rng_dump, rng_load


@dataclass
class Event:
    kind: str
    data: dict = field(default_factory=dict)
    private_to: Optional[int] = None


GOOD_ROLES = {"servant", "merlin", "percival"}
EVIL_ROLES = {"minion", "assassin", "morgana", "mordred", "oberon"}
SPECIAL_ROLES = ["merlin", "percival", "assassin", "morgana", "mordred", "oberon"]

TEAM_COUNTS = {5: (3, 2), 6: (4, 2), 7: (4, 3), 8: (5, 3), 9: (6, 3), 10: (6, 4)}
QUEST_SIZES = {
    5: [2, 3, 2, 3, 3],
    6: [2, 3, 4, 3, 4],
    7: [2, 3, 3, 4, 4],
    8: [3, 4, 4, 5, 5],
    9: [3, 4, 4, 5, 5],
    10: [3, 4, 4, 5, 5],
}
MAX_REJECTS = 5          # the fifth rejected team in a row on one quest loses for good
LADY_AFTER_QUESTS = (2, 3, 4)

PROPOSE = "propose"
VOTE = "vote"
QUEST = "quest"
LADY = "lady"
ASSASSINATE = "assassinate"
OVER = "over"


def fails_needed(n_players: int, quest_index: int) -> int:
    """Quest 4 (index 3) needs two fails to fail in games of 7+ players."""
    return 2 if (n_players >= 7 and quest_index == 3) else 1


def validate_roles(n_players: int, specials: list[str]) -> list[str]:
    """Check and normalise a requested set of special roles. Returns the final list."""
    if n_players not in TEAM_COUNTS:
        raise GameError("This game needs 5 to 10 players.")
    specials = list(dict.fromkeys(specials))  # dedupe, keep order
    for r in specials:
        if r not in SPECIAL_ROLES:
            raise GameError(f"Unknown role: {r}")
    if "merlin" in specials and "assassin" not in specials:
        specials.append("assassin")
    if "percival" in specials and "merlin" not in specials:
        raise GameError("The percival role needs the merlin in the game.")
    if "morgana" in specials and "percival" not in specials:
        raise GameError("The morgana role only matters with the percival in the game.")
    if "assassin" in specials and "merlin" not in specials:
        raise GameError("The assassin role needs the merlin in the game.")
    n_good, n_evil = TEAM_COUNTS[n_players]
    good = [r for r in specials if r in GOOD_ROLES]
    evil = [r for r in specials if r in EVIL_ROLES]
    if len(good) > n_good:
        raise GameError(f"Too many special good roles for {n_players} players (max {n_good}).")
    if len(evil) > n_evil:
        raise GameError(f"Too many special evil roles for {n_players} players (max {n_evil}).")
    return specials


class AvalonGame:
    def __init__(self, player_ids: list[int], specials: list[str] | None = None,
                 lady_of_the_lake: bool = False, rng: Optional[random.Random] = None):
        n = len(player_ids)
        if len(set(player_ids)) != n:
            raise GameError("Duplicate players.")
        specials = validate_roles(n, ["merlin"] if specials is None else specials)
        self.rng = rng or random.Random()
        self.specials = specials

        self.seats: list[int] = list(player_ids)
        self.rng.shuffle(self.seats)
        n_good, n_evil = TEAM_COUNTS[n]
        good = [r for r in specials if r in GOOD_ROLES]
        evil = [r for r in specials if r in EVIL_ROLES]
        roles = (good + ["servant"] * (n_good - len(good))
                 + evil + ["minion"] * (n_evil - len(evil)))
        self.rng.shuffle(roles)
        self.roles: dict[int, str] = dict(zip(self.seats, roles))

        self.leader_idx = 0
        self.quest_index = 0                 # 0..4
        self.results: list[Optional[bool]] = [None] * 5   # True = success
        self.fail_counts: list[Optional[int]] = [None] * 5
        self.rejects = 0                     # rejected teams in a row this quest
        self.team: list[int] = []
        self.votes: dict[int, bool] = {}
        self.cards: dict[int, bool] = {}     # True = success card
        self.phase = PROPOSE
        self.winner: Optional[str] = None
        self.win_reason: Optional[str] = None
        self.assassin_target: Optional[int] = None
        self.history: list[dict] = []
        self.private_log: dict[int, list] = {p: [] for p in self.seats}

        self.lady_enabled = lady_of_the_lake
        self.lady_holder: Optional[int] = None
        self.lady_past: set[int] = set()
        if lady_of_the_lake:
            self.lady_holder = self.seats[(self.leader_idx - 1) % n]
            self.lady_past.add(self.lady_holder)

    # ------------------------------------------------------------------ info
    @property
    def n_players(self) -> int:
        return len(self.seats)

    @property
    def leader(self) -> int:
        return self.seats[self.leader_idx]

    def team_size(self) -> int:
        return QUEST_SIZES[self.n_players][self.quest_index]

    def is_good(self, pid: int) -> bool:
        return self.roles[pid] in GOOD_ROLES

    def successes(self) -> int:
        return sum(1 for r in self.results if r is True)

    def failures(self) -> int:
        return sum(1 for r in self.results if r is False)

    def assassin(self) -> Optional[int]:
        return next((p for p, r in self.roles.items() if r == "assassin"), None)

    def knowledge(self, pid: int) -> list[tuple[int, str]]:
        """What a player learns at the start: [(player, label)].

        Labels: "evil" (known evil), "merlin_or_morgana" (Percival's view).
        """
        role = self.roles[pid]
        out: list[tuple[int, str]] = []
        if role == "merlin":
            out = [(p, "evil") for p, r in self.roles.items()
                   if r in EVIL_ROLES and r != "mordred"]
        elif role == "percival":
            out = [(p, "merlin_or_morgana") for p, r in self.roles.items()
                   if r in ("merlin", "morgana")]
        elif role in EVIL_ROLES and role != "oberon":
            out = [(p, "evil") for p, r in self.roles.items()
                   if r in EVIL_ROLES and r != "oberon" and p != pid]
        out.sort(key=lambda t: self.seats.index(t[0]))  # seat order leaks nothing
        return out

    def lady_targets(self) -> list[int]:
        if self.phase != LADY:
            return []
        return [p for p in self.seats if p not in self.lady_past]

    # --------------------------------------------------------------- helpers
    def _require(self, phase: str, actor: Optional[int], expected: Optional[int]):
        if self.phase == OVER:
            raise GameError("The game is over.")
        if self.phase != phase:
            raise GameError("That action isn't available right now.")
        if expected is not None and actor != expected:
            raise GameError("It isn't your turn to do that.")

    def _advance_leader(self):
        self.leader_idx = (self.leader_idx + 1) % self.n_players

    def _end(self, winner: str, reason: str, events: list[Event]):
        self.phase = OVER
        self.winner = winner
        self.win_reason = reason
        events.append(Event("game_over", {"winner": winner, "reason": reason,
                                          "roles": dict(self.roles)}))

    def _next_proposal(self, events: list[Event]):
        self.team = []
        self.votes = {}
        self.cards = {}
        self.phase = PROPOSE
        events.append(Event("propose", {"leader": self.leader, "size": self.team_size(),
                                        "quest": self.quest_index + 1,
                                        "rejects": self.rejects}))

    # --------------------------------------------------------------- actions
    def propose(self, actor: int, team: list[int]) -> list[Event]:
        self._require(PROPOSE, actor, self.leader)
        team = list(dict.fromkeys(team))
        if len(team) != self.team_size():
            raise GameError(f"This quest needs exactly {self.team_size()} players.")
        if any(p not in self.roles for p in team):
            raise GameError("Everyone on the team must be in the game.")
        self.team = team
        self.votes = {}
        self.phase = VOTE
        return [Event("vote_open", {"leader": actor, "team": list(team),
                                    "quest": self.quest_index + 1})]

    def vote(self, actor: int, approve: bool) -> list[Event]:
        self._require(VOTE, actor, None)
        if actor not in self.roles:
            raise GameError("You're not in this game.")
        self.votes[actor] = approve
        events = [Event("vote_cast", {"count": len(self.votes), "needed": self.n_players})]
        if len(self.votes) == self.n_players:
            events += self._resolve_vote()
        return events

    def _resolve_vote(self) -> list[Event]:
        events: list[Event] = []
        yes = sum(1 for v in self.votes.values() if v)
        passed = yes > self.n_players / 2
        events.append(Event("vote_result", {"votes": dict(self.votes), "passed": passed,
                                            "team": list(self.team), "leader": self.leader}))
        self.history.append({"quest": self.quest_index + 1, "leader": self.leader,
                             "team": list(self.team), "approved": passed,
                             "votes": dict(self.votes)})
        self._advance_leader()
        if passed:
            self.rejects = 0
            self.cards = {}
            self.phase = QUEST
            events.append(Event("quest_open", {"team": list(self.team),
                                               "quest": self.quest_index + 1,
                                               "fails_needed": fails_needed(self.n_players,
                                                                            self.quest_index)}))
        else:
            self.rejects += 1
            if self.rejects >= MAX_REJECTS:
                self._end("evil", "rejects", events)
            else:
                self._next_proposal(events)
        return events

    def play_card(self, actor: int, success: bool) -> list[Event]:
        self._require(QUEST, actor, None)
        if actor not in self.team:
            raise GameError("You're not on this quest.")
        if actor in self.cards:
            raise GameError("You've already played your card.")
        if not success and self.is_good(actor):
            raise GameError("Good players must play success.")
        self.cards[actor] = success
        events = [Event("card_played", {"count": len(self.cards), "needed": len(self.team)})]
        if len(self.cards) == len(self.team):
            events += self._resolve_quest()
        return events

    def _resolve_quest(self) -> list[Event]:
        events: list[Event] = []
        fails = sum(1 for c in self.cards.values() if not c)
        need = fails_needed(self.n_players, self.quest_index)
        success = fails < need
        q = self.quest_index
        self.results[q] = success
        self.fail_counts[q] = fails
        self.history[-1]["fails"] = fails
        self.history[-1]["success"] = success
        events.append(Event("quest_result", {"quest": q + 1, "success": success, "fails": fails,
                                             "team": list(self.team)}))
        if self.failures() >= 3:
            self._end("evil", "quests", events)
            return events
        if self.successes() >= 3:
            if self.assassin() is not None:
                self.phase = ASSASSINATE
                events.append(Event("assassinate", {"assassin": self.assassin()}))
            else:
                self._end("good", "quests", events)
            return events
        self.quest_index += 1
        if self.lady_enabled and (q + 1) in LADY_AFTER_QUESTS:
            self.phase = LADY
            events.append(Event("lady", {"holder": self.lady_holder}))
            return events
        self._next_proposal(events)
        return events

    def use_lady(self, actor: int, target: int) -> list[Event]:
        self._require(LADY, actor, self.lady_holder)
        if target not in self.lady_targets():
            raise GameError("You can't examine that player.")
        good = self.is_good(target)
        self.private_log[actor].append(("lady", target, "good" if good else "evil"))
        events = [Event("lady_result", {"target": target, "good": good}, private_to=actor),
                  Event("lady_used", {"holder": actor, "target": target})]
        self.lady_holder = target
        self.lady_past.add(target)
        self._next_proposal(events)
        return events

    def assassinate(self, actor: int, target: int) -> list[Event]:
        self._require(ASSASSINATE, actor, self.assassin())
        if target not in self.assassin_choices():
            raise GameError("Pick a player who isn't on your known evil team.")
        self.assassin_target = target
        events: list[Event] = [Event("assassinated", {"assassin": actor, "target": target,
                                                      "hit": self.roles[target] == "merlin"})]
        if self.roles[target] == "merlin":
            self._end("evil", "assassin", events)
        else:
            self._end("good", "quests", events)
        return events

    def assassin_choices(self) -> list[int]:
        """Players the assassin may pick: anyone not known to the evil team as evil."""
        a = self.assassin()
        if a is None:
            return []
        known_evil = {p for p, _ in self.knowledge(a)} | {a}
        return [p for p in self.seats if p not in known_evil]

    # ------------------------------------------------------------ deadlines
    def timeout(self) -> list[Event]:
        """Apply the default action when the current step's deadline passes.

        propose     -> leadership passes and it counts as a rejected team
        vote        -> anyone who hasn't voted counts as a reject
        quest       -> missing cards count as success
        lady token  -> a random eligible player is examined
        assassinate -> a random eligible player is named
        """
        if self.phase == OVER:
            raise GameError("The game is over.")
        events: list[Event] = []
        if self.phase == PROPOSE:
            events.append(Event("timeout", {"step": PROPOSE, "player": self.leader}))
            self.history.append({"quest": self.quest_index + 1, "leader": self.leader, "team": [],
                                 "approved": False, "votes": {}, "skipped": True})
            self._advance_leader()
            self.rejects += 1
            if self.rejects >= MAX_REJECTS:
                self._end("evil", "rejects", events)
            else:
                self._next_proposal(events)
        elif self.phase == VOTE:
            missing = [p for p in self.seats if p not in self.votes]
            events.append(Event("timeout", {"step": VOTE, "missing": missing}))
            for p in missing:
                self.votes[p] = False
            events += self._resolve_vote()
        elif self.phase == QUEST:
            missing = [p for p in self.team if p not in self.cards]
            events.append(Event("timeout", {"step": QUEST, "missing": missing}))
            for p in missing:
                self.cards[p] = True
            events += self._resolve_quest()
        elif self.phase == LADY:
            events.append(Event("timeout", {"step": LADY, "player": self.lady_holder}))
            events += self.use_lady(self.lady_holder, self.rng.choice(self.lady_targets()))
        elif self.phase == ASSASSINATE:
            events.append(Event("timeout", {"step": ASSASSINATE, "player": self.assassin()}))
            events += self.assassinate(self.assassin(), self.rng.choice(self.assassin_choices()))
        return events

    # ---------------------------------------------------------- persistence
    def to_dict(self) -> dict:
        return {
            "rng": rng_dump(self.rng), "specials": self.specials, "seats": self.seats,
            "roles": self.roles, "leader_idx": self.leader_idx, "quest_index": self.quest_index,
            "results": self.results, "fail_counts": self.fail_counts, "rejects": self.rejects,
            "team": self.team, "votes": self.votes, "cards": self.cards, "phase": self.phase,
            "winner": self.winner, "win_reason": self.win_reason,
            "assassin_target": self.assassin_target, "history": self.history,
            "private_log": self.private_log, "lady_enabled": self.lady_enabled,
            "lady_holder": self.lady_holder, "lady_past": sorted(self.lady_past),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "AvalonGame":
        g = cls.__new__(cls)
        g.rng = rng_load(d["rng"])
        g.specials = list(d["specials"])
        g.seats = [int(x) for x in d["seats"]]
        g.roles = {int(k): v for k, v in d["roles"].items()}
        g.leader_idx, g.quest_index = d["leader_idx"], d["quest_index"]
        g.results, g.fail_counts = list(d["results"]), list(d["fail_counts"])
        g.rejects = d["rejects"]
        g.team = [int(x) for x in d["team"]]
        g.votes = int_keys(d["votes"])
        g.cards = int_keys(d["cards"])
        g.phase, g.winner, g.win_reason = d["phase"], d["winner"], d["win_reason"]
        g.assassin_target = opt_int(d["assassin_target"])
        g.history = []
        for h in d["history"]:
            h = dict(h)
            h["leader"] = int(h["leader"])
            h["team"] = [int(x) for x in h["team"]]
            h["votes"] = int_keys(h["votes"])
            g.history.append(h)
        g.private_log = {int(k): [(e[0], int(e[1]), e[2]) for e in v]
                         for k, v in d["private_log"].items()}
        g.lady_enabled = d["lady_enabled"]
        g.lady_holder = opt_int(d["lady_holder"])
        g.lady_past = {int(x) for x in d["lady_past"]}
        return g

    # ---------------------------------------------------------- moderation
    def replace_player(self, old: int, new: int):
        if old not in self.roles:
            raise GameError("That person isn't in this game.")
        if new in self.roles:
            raise GameError("The replacement is already in this game.")

        def swap(x):
            return new if x == old else x

        self.seats = [swap(p) for p in self.seats]
        self.roles = {swap(p): r for p, r in self.roles.items()}
        self.private_log = {swap(p): v for p, v in self.private_log.items()}
        self.votes = {swap(p): v for p, v in self.votes.items()}
        self.cards = {swap(p): v for p, v in self.cards.items()}
        self.team = [swap(p) for p in self.team]
        self.lady_holder = swap(self.lady_holder)
        self.lady_past = {swap(p) for p in self.lady_past}
        for log in self.private_log.values():
            for i, entry in enumerate(log):
                log[i] = (entry[0], swap(entry[1]), entry[2])
        for h in self.history:
            h["leader"] = swap(h["leader"])
            h["team"] = [swap(p) for p in h["team"]]
            h["votes"] = {swap(p): v for p, v in h["votes"].items()}
