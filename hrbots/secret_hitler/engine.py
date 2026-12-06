"""Rules engine for Secret Hitler (5-10 players).

Pure Python, no Discord code. The Discord layer calls the action methods and
renders the Event objects they return.

  parties:  "liberal" / "fascist"
  roles:    "liberal", "fascist", "hitler"
  policies: "liberal" / "fascist"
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
    private_to: Optional[int] = None  # player id if only that player may see it


# Phases
NOMINATE = "nominate"
VOTE = "vote"
LEG_PRES = "leg_president"
LEG_CHAN = "leg_chancellor"
VETO = "veto"
POWER = "power"
OVER = "over"

# Powers
INVESTIGATE = "investigate"
PEEK = "peek"
SPECIAL = "special_election"
KILL = "kill"

# Role counts by player count: (liberal, fascist-not-hitler); hitler is always 1
ROLE_COUNTS = {5: (3, 1), 6: (4, 1), 7: (4, 2), 8: (5, 2), 9: (5, 3), 10: (6, 3)}

# Power granted after the Nth fascist policy (index 0 = first fascist policy)
_POWERS_5_6 = [None, None, PEEK, KILL, KILL]
_POWERS_7_8 = [None, INVESTIGATE, SPECIAL, KILL, KILL]
_POWERS_9_10 = [INVESTIGATE, INVESTIGATE, SPECIAL, KILL, KILL]

LIBERAL_TO_WIN = 5
FASCIST_TO_WIN = 6
VETO_UNLOCK = 5          # fascist policies needed before veto is available
HITLER_DANGER = 3          # fascist policies after which electing the hitler chancellor ends the game
CHAOS_AT = 3             # failed elections in a row before the top policy is forced
DECK_LIBERAL = 6
DECK_FASCIST = 11


def power_table(n_players: int) -> list:
    if n_players <= 6:
        return _POWERS_5_6
    if n_players <= 8:
        return _POWERS_7_8
    return _POWERS_9_10


class SecretHitlerGame:
    def __init__(self, player_ids: list[int], rng: Optional[random.Random] = None):
        n = len(player_ids)
        if n not in ROLE_COUNTS:
            raise GameError("This game needs 5 to 10 players.")
        if len(set(player_ids)) != n:
            raise GameError("Duplicate players.")
        self.rng = rng or random.Random()

        self.seats: list[int] = list(player_ids)
        self.rng.shuffle(self.seats)
        n_liberal, n_fascist = ROLE_COUNTS[n]
        roles = ["liberal"] * n_liberal + ["fascist"] * n_fascist + ["hitler"]
        self.rng.shuffle(roles)
        self.roles: dict[int, str] = dict(zip(self.seats, roles))
        self.alive: list[int] = list(self.seats)

        self.deck: list[str] = ["liberal"] * DECK_LIBERAL + ["fascist"] * DECK_FASCIST
        self.rng.shuffle(self.deck)
        self.discard: list[str] = []

        self.liberal_enacted = 0
        self.fascist_enacted = 0
        self.election_tracker = 0

        self.president: int = self.seats[0]
        self.chancellor: Optional[int] = None   # nominee / sitting chancellor this round
        self.last_president: Optional[int] = None   # term limits (last ELECTED government)
        self.last_chancellor: Optional[int] = None
        self.special_return: Optional[int] = None   # who called a special election

        self.votes: dict[int, bool] = {}
        self.current_votes: dict[int, bool] = {}   # the last completed vote
        self.pres_hand: list[str] = []
        self.chan_hand: list[str] = []
        self.veto_refused = False
        self.pending_power: Optional[str] = None
        self.investigated: set[int] = set()

        self.phase = NOMINATE
        self.winner: Optional[str] = None
        self.win_reason: Optional[str] = None
        self.round = 1
        self.history: list[dict] = []          # public record of each government
        self.private_log: dict[int, list[str]] = {pid: [] for pid in self.seats}

    # ------------------------------------------------------------------ info
    @property
    def n_players(self) -> int:
        return len(self.seats)

    def party_of(self, pid: int) -> str:
        return "liberal" if self.roles[pid] == "liberal" else "fascist"

    def hitler(self) -> int:
        return next(p for p, r in self.roles.items() if r == "hitler")

    def knowledge(self, pid: int) -> list[tuple[int, str]]:
        """What a player is told about others at game start: [(player, role)]."""
        role = self.roles[pid]
        if role == "liberal":
            return []
        team = [(p, r) for p, r in self.roles.items() if r in ("fascist", "hitler") and p != pid]
        if role == "fascist":
            return team
        # hitler: knows teammates only in 5-6 player games
        return team if self.n_players <= 6 else []

    def eligible_chancellors(self) -> list[int]:
        out = []
        for p in self.alive:
            if p == self.president or p == self.last_chancellor:
                continue
            if p == self.last_president and len(self.alive) > 5:
                continue
            out.append(p)
        return out

    def power_targets(self) -> list[int]:
        if self.phase != POWER or self.pending_power == PEEK:
            return []
        targets = [p for p in self.alive if p != self.president]
        if self.pending_power == INVESTIGATE:
            targets = [p for p in targets if p not in self.investigated]
        return targets

    def veto_available(self) -> bool:
        return self.fascist_enacted >= VETO_UNLOCK and not self.veto_refused

    def votes_needed(self) -> int:
        return len(self.alive)

    # --------------------------------------------------------------- helpers
    def _require(self, phase: str, actor: int, expected: Optional[int]):
        if self.phase == OVER:
            raise GameError("The game is over.")
        if self.phase != phase:
            raise GameError("That action isn't available right now.")
        if expected is not None and actor != expected:
            raise GameError("It isn't your turn to do that.")

    def _next_alive_after(self, pid: int) -> int:
        i = self.seats.index(pid)
        for step in range(1, self.n_players + 1):
            cand = self.seats[(i + step) % self.n_players]
            if cand in self.alive:
                return cand
        raise RuntimeError("no living players")

    def _reshuffle_if_needed(self, events: list[Event]):
        if len(self.deck) < 3:
            self.deck += self.discard
            self.discard = []
            self.rng.shuffle(self.deck)
            events.append(Event("reshuffle", {"deck": len(self.deck)}))

    def _end(self, winner: str, reason: str, events: list[Event]):
        self.phase = OVER
        self.winner = winner
        self.win_reason = reason
        events.append(Event("game_over", {"winner": winner, "reason": reason,
                                          "roles": dict(self.roles)}))

    def _new_round(self, events: list[Event]):
        if self.special_return is not None:
            base = self.special_return
            self.special_return = None
        else:
            base = self.president
        self.president = self._next_alive_after(base)
        self._start_nomination(events)

    def _start_nomination(self, events: list[Event]):
        self.chancellor = None
        self.votes = {}
        self.pres_hand = []
        self.chan_hand = []
        self.veto_refused = False
        self.pending_power = None
        self.phase = NOMINATE
        self.round += 1
        events.append(Event("nominate", {"president": self.president}))

    def _failed_government(self, events: list[Event]):
        """Rejected vote or accepted veto: advance tracker, maybe force a policy."""
        self.election_tracker += 1
        events.append(Event("tracker", {"value": self.election_tracker}))
        if self.election_tracker >= CHAOS_AT:
            self._reshuffle_if_needed(events)
            top = self.deck.pop(0)
            self.last_president = None
            self.last_chancellor = None
            events.append(Event("chaos", {"policy": top}))
            self._enact(top, events, chaos=True)
            if self.phase == OVER:
                return
        self._new_round(events)

    def _enact(self, policy: str, events: list[Event], chaos: bool = False):
        if policy == "liberal":
            self.liberal_enacted += 1
        else:
            self.fascist_enacted += 1
        self.election_tracker = 0
        events.append(Event("enacted", {"policy": policy, "chaos": chaos,
                                        "liberal": self.liberal_enacted, "fascist": self.fascist_enacted}))
        entry = {"round": self.round, "president": None if chaos else self.president,
                 "chancellor": None if chaos else self.chancellor,
                 "policy": policy, "chaos": chaos}
        if not chaos:
            entry["votes"] = dict(self.current_votes)
        self.history.append(entry)
        self._reshuffle_if_needed(events)
        if self.liberal_enacted >= LIBERAL_TO_WIN:
            self._end("liberal", "policies", events)
            return
        if self.fascist_enacted >= FASCIST_TO_WIN:
            self._end("fascist", "policies", events)
            return
        if policy == "fascist" and not chaos:
            power = power_table(self.n_players)[self.fascist_enacted - 1]
            if self.fascist_enacted == VETO_UNLOCK:
                events.append(Event("veto_unlocked"))
            if power:
                self.pending_power = power
                self.phase = POWER
                events.append(Event("power", {"power": power, "president": self.president}))
                return

    # --------------------------------------------------------------- actions
    def nominate(self, actor: int, target: int) -> list[Event]:
        self._require(NOMINATE, actor, self.president)
        if target not in self.eligible_chancellors():
            raise GameError("That player can't be nominated (dead, term-limited, or yourself).")
        self.chancellor = target
        self.votes = {}
        self.phase = VOTE
        return [Event("vote_open", {"president": self.president, "chancellor": target})]

    def vote(self, actor: int, ja: bool) -> list[Event]:
        """Record or change a vote. Resolves automatically when all living players have voted."""
        self._require(VOTE, actor, None)
        if actor not in self.alive:
            raise GameError("Dead players can't vote.")
        self.votes[actor] = ja
        events = [Event("vote_cast", {"count": len(self.votes), "needed": len(self.alive)})]
        if len(self.votes) == len(self.alive):
            events += self._resolve_vote()
        return events

    def _resolve_vote(self) -> list[Event]:
        events: list[Event] = []
        yes = sum(1 for v in self.votes.values() if v)
        passed = yes > len(self.alive) / 2
        events.append(Event("vote_result", {"votes": dict(self.votes), "passed": passed,
                                            "president": self.president,
                                            "chancellor": self.chancellor}))
        self.current_votes = dict(self.votes)
        if not passed:
            self.history.append({"round": self.round, "president": self.president,
                                 "chancellor": self.chancellor, "policy": None,
                                 "rejected": True, "votes": dict(self.votes)})
            self._failed_government(events)
            return events
        self.last_president = self.president
        self.last_chancellor = self.chancellor
        if self.fascist_enacted >= HITLER_DANGER:
            if self.roles[self.chancellor] == "hitler":
                self.history.append({"round": self.round, "president": self.president,
                                     "chancellor": self.chancellor, "policy": None,
                                     "hitler_elected": True, "votes": dict(self.votes)})
                self._end("fascist", "hitler_elected", events)
                return events
            events.append(Event("not_hitler", {"chancellor": self.chancellor}))
        self._reshuffle_if_needed(events)
        self.pres_hand = [self.deck.pop(0) for _ in range(3)]
        self.phase = LEG_PRES
        events.append(Event("leg_president", {"president": self.president}))
        return events

    def president_discard(self, actor: int, index: int) -> list[Event]:
        self._require(LEG_PRES, actor, self.president)
        if not 0 <= index < len(self.pres_hand):
            raise GameError("Pick one of your three cards.")
        self.discard.append(self.pres_hand.pop(index))
        self.chan_hand = self.pres_hand
        self.pres_hand = []
        self.phase = LEG_CHAN
        return [Event("leg_chancellor", {"chancellor": self.chancellor,
                                         "veto": self.veto_available()})]

    def chancellor_enact(self, actor: int, index: int) -> list[Event]:
        self._require(LEG_CHAN, actor, self.chancellor)
        if not 0 <= index < len(self.chan_hand):
            raise GameError("Pick one of your two cards.")
        policy = self.chan_hand.pop(index)
        self.discard += self.chan_hand
        self.chan_hand = []
        events: list[Event] = []
        self._enact(policy, events)
        if self.phase not in (OVER, POWER):
            self._new_round(events)
        return events

    def propose_veto(self, actor: int) -> list[Event]:
        self._require(LEG_CHAN, actor, self.chancellor)
        if not self.veto_available():
            raise GameError("Veto isn't available.")
        self.phase = VETO
        return [Event("veto_proposed", {"president": self.president,
                                        "chancellor": self.chancellor})]

    def answer_veto(self, actor: int, accept: bool) -> list[Event]:
        self._require(VETO, actor, self.president)
        events: list[Event] = []
        if accept:
            self.discard += self.chan_hand
            self.chan_hand = []
            events.append(Event("veto_accepted"))
            self.history.append({"round": self.round, "president": self.president,
                                 "chancellor": self.chancellor, "policy": None, "vetoed": True,
                                 "votes": dict(self.current_votes)})
            self._reshuffle_if_needed(events)
            self._failed_government(events)
        else:
            self.veto_refused = True
            self.phase = LEG_CHAN
            events.append(Event("veto_refused", {"chancellor": self.chancellor}))
        return events

    def peek(self, actor: int) -> list[Event]:
        """President views the top three policies, then play continues."""
        self._require(POWER, actor, self.president)
        if self.pending_power != PEEK:
            raise GameError("That isn't the current power.")
        self._reshuffle_if_needed([])
        top = self.deck[:3]
        self.private_log[actor].append(("peek", list(top)))
        events = [Event("peek_result", {"cards": list(top)}, private_to=actor),
                  Event("peek_done", {"president": actor})]
        self._new_round(events)
        return events

    def use_power(self, actor: int, target: int) -> list[Event]:
        self._require(POWER, actor, self.president)
        power = self.pending_power
        if power == PEEK:
            raise GameError("Use the peek button for this power.")
        if target not in self.power_targets():
            raise GameError("That player isn't a valid target.")
        events: list[Event] = []
        if power == INVESTIGATE:
            self.investigated.add(target)
            party = self.party_of(target)
            self.private_log[actor].append(("investigate", target, party))
            events.append(Event("investigate_result", {"target": target, "party": party},
                                private_to=actor))
            events.append(Event("investigated", {"president": actor, "target": target}))
            self._new_round(events)
        elif power == SPECIAL:
            events.append(Event("special_election", {"president": actor, "target": target}))
            self.special_return = self.president
            self.president = target
            self._start_nomination(events)
        elif power == KILL:
            self.alive.remove(target)
            events.append(Event("killed", {"president": actor, "target": target}))
            if self.roles[target] == "hitler":
                self._end("liberal", "hitler_killed", events)
            else:
                self._new_round(events)
        return events

    # ------------------------------------------------------------ deadlines
    def timeout(self) -> list[Event]:
        """Apply the default action when the current step's deadline passes.

        nominate -> the presidency passes and it counts as a failed government
        vote     -> anyone who hasn't voted counts as a no
        hands    -> a random card is discarded / enacted
        veto     -> the veto is refused
        powers   -> peek is shown and logged; other powers pick a random legal target
        """
        if self.phase == OVER:
            raise GameError("The game is over.")
        events: list[Event] = []
        if self.phase == NOMINATE:
            events.append(Event("timeout", {"step": NOMINATE, "player": self.president}))
            self.history.append({"round": self.round, "president": self.president,
                                 "chancellor": None, "policy": None, "skipped": True})
            self._failed_government(events)
        elif self.phase == VOTE:
            missing = [p for p in self.alive if p not in self.votes]
            events.append(Event("timeout", {"step": VOTE, "missing": missing}))
            for p in missing:
                self.votes[p] = False
            events += self._resolve_vote()
        elif self.phase == LEG_PRES:
            events.append(Event("timeout", {"step": LEG_PRES, "player": self.president}))
            events += self.president_discard(self.president, self.rng.randrange(len(self.pres_hand)))
        elif self.phase == LEG_CHAN:
            events.append(Event("timeout", {"step": LEG_CHAN, "player": self.chancellor}))
            events += self.chancellor_enact(self.chancellor, self.rng.randrange(len(self.chan_hand)))
        elif self.phase == VETO:
            events.append(Event("timeout", {"step": VETO, "player": self.president}))
            events += self.answer_veto(self.president, False)
        elif self.phase == POWER:
            events.append(Event("timeout", {"step": POWER, "player": self.president,
                                            "power": self.pending_power}))
            if self.pending_power == PEEK:
                events += self.peek(self.president)
            else:
                events += self.use_power(self.president, self.rng.choice(self.power_targets()))
        return events

    def modkill(self, target: int) -> list[Event]:
        """Remove a player for inactivity or rule-breaking, between governments only.

        Uses no power and changes no tracker. If the hitler is removed the game does NOT
        end automatically; the host decides the result.
        """
        if self.phase != NOMINATE:
            raise GameError("Modkills can only happen between governments, while a nomination "
                            "is pending. Replace the player or wait for the current step to finish.")
        if target not in self.alive:
            raise GameError("That player isn't alive.")
        if len(self.alive) <= 3:
            raise GameError("Too few players are left to remove another one. End the game instead.")
        events = [Event("modkilled", {"target": target, "hitler": self.roles[target] == "hitler"})]
        if target == self.president:
            nxt = self._next_alive_after(target)
            self.alive.remove(target)
            self.president = nxt
            self._start_nomination(events)
        else:
            self.alive.remove(target)
            events.append(Event("nominate", {"president": self.president}))
        return events

    # ---------------------------------------------------------- persistence
    def to_dict(self) -> dict:
        return {
            "rng": rng_dump(self.rng), "seats": self.seats, "roles": self.roles,
            "alive": self.alive, "deck": self.deck, "discard": self.discard,
            "liberal_enacted": self.liberal_enacted, "fascist_enacted": self.fascist_enacted,
            "election_tracker": self.election_tracker, "president": self.president,
            "chancellor": self.chancellor, "last_president": self.last_president,
            "last_chancellor": self.last_chancellor, "special_return": self.special_return,
            "votes": self.votes, "current_votes": self.current_votes,
            "pres_hand": self.pres_hand, "chan_hand": self.chan_hand,
            "veto_refused": self.veto_refused, "pending_power": self.pending_power,
            "investigated": sorted(self.investigated), "phase": self.phase,
            "winner": self.winner, "win_reason": self.win_reason, "round": self.round,
            "history": self.history, "private_log": self.private_log,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SecretHitlerGame":
        g = cls.__new__(cls)
        g.rng = rng_load(d["rng"])
        g.seats = [int(x) for x in d["seats"]]
        g.roles = {int(k): v for k, v in d["roles"].items()}
        g.alive = [int(x) for x in d["alive"]]
        g.deck, g.discard = list(d["deck"]), list(d["discard"])
        g.liberal_enacted, g.fascist_enacted = d["liberal_enacted"], d["fascist_enacted"]
        g.election_tracker = d["election_tracker"]
        g.president = int(d["president"])
        for k in ("chancellor", "last_president", "last_chancellor", "special_return"):
            setattr(g, k, opt_int(d[k]))
        g.votes = {int(k): v for k, v in d["votes"].items()}
        g.current_votes = {int(k): v for k, v in d.get("current_votes", {}).items()}
        g.pres_hand, g.chan_hand = list(d["pres_hand"]), list(d["chan_hand"])
        g.veto_refused, g.pending_power = d["veto_refused"], d["pending_power"]
        g.investigated = {int(x) for x in d["investigated"]}
        g.phase, g.winner, g.win_reason = d["phase"], d["winner"], d["win_reason"]
        g.round = d["round"]
        g.history = []
        for h in d["history"]:
            h = dict(h)
            if "votes" in h:
                h["votes"] = int_keys(h["votes"])
            g.history.append(h)
        g.private_log = {}
        for k, entries in d["private_log"].items():
            out = []
            for e in entries:
                if e[0] == "investigate":
                    out.append(("investigate", int(e[1]), e[2]))
                else:
                    out.append(("peek", list(e[1])))
            g.private_log[int(k)] = out
        return g

    # ---------------------------------------------------------- moderation
    def replace_player(self, old: int, new: int):
        """Swap a seat to a new person (keeps role, position and private notes)."""
        if old not in self.roles:
            raise GameError("That person isn't in this game.")
        if new in self.roles:
            raise GameError("The replacement is already in this game.")

        def swap(x):
            return new if x == old else x

        self.seats = [swap(p) for p in self.seats]
        self.alive = [swap(p) for p in self.alive]
        self.roles = {swap(p): r for p, r in self.roles.items()}
        self.private_log = {swap(p): v for p, v in self.private_log.items()}
        self.votes = {swap(p): v for p, v in self.votes.items()}
        self.current_votes = {swap(p): v for p, v in self.current_votes.items()}
        self.investigated = {swap(p) for p in self.investigated}
        for attr in ("president", "chancellor", "last_president", "last_chancellor",
                     "special_return"):
            setattr(self, attr, swap(getattr(self, attr)))
        for log in self.private_log.values():
            for i, entry in enumerate(log):
                if entry[0] == "investigate":
                    log[i] = (entry[0], swap(entry[1]), entry[2])
        for h in self.history:
            for k in ("president", "chancellor"):
                if h.get(k) == old:
                    h[k] = new
            if "votes" in h:
                h["votes"] = {swap(p): v for p, v in h["votes"].items()}
