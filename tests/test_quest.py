import random

import pytest

from hrbots.quest import engine as E
from hrbots.quest.engine import QuestGame, GameError, validate_roles

ALL_COMBOS = [
    [],
    ["oracle"],
    ["oracle", "warden"],
    ["oracle", "warden", "mimic"],
    ["oracle", "warden", "mimic", "phantom"],
    ["oracle", "phantom"],
    ["oracle", "rogue"],
]


def play_random(n, specials, seer, seed):
    rng = random.Random(seed)
    g = QuestGame(list(range(1, n + 1)), specials=specials, seer_token=seer,
                  rng=random.Random(seed + 7))
    steps = 0
    while g.phase != E.OVER:
        steps += 1
        assert steps < 2000
        if g.phase == E.PROPOSE:
            g.propose(g.leader, rng.sample(g.seats, g.team_size()))
        elif g.phase == E.VOTE:
            for p in g.seats:
                if g.phase != E.VOTE:
                    break
                g.vote(p, rng.random() < 0.55)
        elif g.phase == E.QUEST:
            for p in list(g.team):
                if g.phase != E.QUEST:
                    break
                g.play_card(p, True if g.is_good(p) else rng.random() < 0.4)
        elif g.phase == E.SEER:
            g.use_seer(g.seer_holder, rng.choice(g.seer_targets()))
        elif g.phase == E.ASSASSINATE:
            g.assassinate(g.assassin(), rng.choice(g.assassin_choices()))
    return g


@pytest.mark.parametrize("n", range(5, 11))
def test_random_games(n):
    reasons = set()
    for i, specials in enumerate(ALL_COMBOS):
        try:
            validate_roles(n, specials)
        except GameError:
            continue
        for seed in range(150):
            g = play_random(n, specials, seed % 2 == 0, seed * 31 + n + i)
            reasons.add((g.winner, g.win_reason))
            assert g.winner in ("good", "evil")
            if g.win_reason == "quests" and g.winner == "evil":
                assert g.failures() == 3
            if g.winner == "good":
                assert g.successes() == 3
    assert {r for _, r in reasons} >= {"quests", "rejects", "assassin"}


def test_team_counts():
    for n, (good, evil) in E.TEAM_COUNTS.items():
        g = QuestGame(list(range(n)), specials=["oracle"], rng=random.Random(n))
        assert sum(g.is_good(p) for p in g.seats) == good
        assert sum(not g.is_good(p) for p in g.seats) == evil


def test_validate_roles_auto_adds_assassin_and_rejects_bad_combos():
    assert "assassin" in validate_roles(5, ["oracle"])
    with pytest.raises(GameError):
        validate_roles(5, ["warden"])
    with pytest.raises(GameError):
        validate_roles(5, ["oracle", "phantom", "rogue"])  # 3 evil specials > 2 evil seats


def roles_game(n, specials, seed=0):
    return QuestGame(list(range(1, n + 1)), specials=specials, rng=random.Random(seed))


def who(g, role):
    return next(p for p, r in g.roles.items() if r == role)


def test_knowledge_rules():
    g = roles_game(10, ["oracle", "warden", "mimic", "phantom", "rogue"])
    oracle, warden, mimic = who(g, "oracle"), who(g, "warden"), who(g, "mimic")
    phantom, rogue, assassin = who(g, "phantom"), who(g, "rogue"), who(g, "assassin")
    seen_by_oracle = {p for p, _ in g.knowledge(oracle)}
    assert phantom not in seen_by_oracle and rogue in seen_by_oracle and mimic in seen_by_oracle
    assert {p for p, _ in g.knowledge(warden)} == {oracle, mimic}
    assert g.knowledge(rogue) == []
    seen_by_assassin = {p for p, _ in g.knowledge(assassin)}
    assert rogue not in seen_by_assassin and phantom in seen_by_assassin
    loyal = who(g, "loyal")
    assert g.knowledge(loyal) == []


def test_two_fails_needed_on_quest_four_with_seven():
    assert E.fails_needed(7, 3) == 2
    assert E.fails_needed(6, 3) == 1
    assert E.fails_needed(7, 2) == 1


def test_good_cannot_fail_and_no_double_play():
    g = roles_game(5, ["oracle"])
    g.propose(g.leader, g.seats[:2])
    for p in g.seats:
        g.vote(p, True)
    good = next(p for p in g.team if g.is_good(p)) if any(g.is_good(p) for p in g.team) else None
    if good:
        with pytest.raises(GameError):
            g.play_card(good, False)
        g.play_card(good, True)
        with pytest.raises(GameError):
            g.play_card(good, True)


def test_five_rejects_lose():
    g = roles_game(6, ["oracle"])
    for _ in range(5):
        g.propose(g.leader, g.seats[: g.team_size()])
        for p in g.seats:
            if g.phase == E.VOTE:
                g.vote(p, False)
    assert g.winner == "evil" and g.win_reason == "rejects"


def test_leader_rotates_every_vote():
    g = roles_game(5, [])
    first = g.leader
    g.propose(first, g.seats[:2])
    for p in g.seats:
        g.vote(p, False)
    assert g.leader != first


def test_seer_token_passes_and_cannot_return():
    g = QuestGame(list(range(1, 8)), specials=["oracle"], seer_token=True, rng=random.Random(4))
    start_holder = g.seer_holder
    assert start_holder == g.seats[-1]  # to the right of the first leader
    # play two successful quests
    for _ in range(2):
        g.propose(g.leader, [p for p in g.seats if g.is_good(p)][: g.team_size()])
        for p in g.seats:
            g.vote(p, True)
        for p in list(g.team):
            g.play_card(p, True)
    assert g.phase == E.SEER
    assert start_holder not in g.seer_targets()
    t = g.seer_targets()[0]
    ev = g.use_seer(start_holder, t)
    assert ev[0].private_to == start_holder
    assert g.seer_holder == t and g.phase == E.PROPOSE


def test_assassin_hit_and_miss():
    for hit in (True, False):
        g = roles_game(5, ["oracle"], seed=9)
        g.phase = E.ASSASSINATE
        g.results = [True, True, True, None, None]
        oracle = who(g, "oracle")
        target = oracle if hit else next(p for p in g.assassin_choices() if p != oracle)
        g.assassinate(g.assassin(), target)
        assert g.winner == ("evil" if hit else "good")


import json


def roundtrip(g):
    return QuestGame.from_dict(json.loads(json.dumps(g.to_dict())))


@pytest.mark.parametrize("n", [5, 7, 10])
def test_timeout_only_games_finish(n):
    for seed in range(60):
        g = QuestGame(list(range(1, n + 1)), specials=["oracle", "warden", "mimic"] if n >= 7 else ["oracle"],
                      seer_token=True, rng=random.Random(seed))
        for _ in range(300):
            if g.phase == E.OVER:
                break
            g.timeout()
            g = roundtrip(g)
        assert g.phase == E.OVER
        # proposals that time out count as rejected teams, so evil eventually wins by rejects
        assert g.winner == "evil" and g.win_reason == "rejects"


def test_vote_and_quest_timeouts():
    g = QuestGame(list(range(1, 6)), specials=["oracle"], rng=random.Random(3))
    g.propose(g.leader, g.seats[:2])
    for p in g.seats[:3]:
        g.vote(p, True)
    g.timeout()                       # 3 yes of 5 -> approved; missing counted as reject
    assert g.phase == E.QUEST
    g.timeout()                       # missing cards count as success
    assert g.results[0] is True


def test_quest_roundtrip_identical():
    g = QuestGame(list(range(1, 9)), specials=["oracle", "warden", "mimic", "phantom"], seer_token=True,
                  rng=random.Random(5))
    g.propose(g.leader, g.seats[:3])
    for p in g.seats[:5]:
        g.vote(p, True)
    h = roundtrip(g)
    assert h.to_dict() == g.to_dict()
