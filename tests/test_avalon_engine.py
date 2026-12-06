import random

import pytest

from sdgsystem.avalon import engine as E
from sdgsystem.avalon.engine import AvalonGame, GameError, validate_roles

ALL_COMBOS = [
    [],
    ["merlin"],
    ["merlin", "percival"],
    ["merlin", "percival", "morgana"],
    ["merlin", "percival", "morgana", "mordred"],
    ["merlin", "mordred"],
    ["merlin", "oberon"],
]


def play_random(n, specials, lady, seed):
    rng = random.Random(seed)
    g = AvalonGame(list(range(1, n + 1)), specials=specials, lady_of_the_lake=lady,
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
        elif g.phase == E.LADY:
            g.use_lady(g.lady_holder, rng.choice(g.lady_targets()))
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
        g = AvalonGame(list(range(n)), specials=["merlin"], rng=random.Random(n))
        assert sum(g.is_good(p) for p in g.seats) == good
        assert sum(not g.is_good(p) for p in g.seats) == evil


def test_validate_roles_auto_adds_assassin_and_rejects_bad_combos():
    assert "assassin" in validate_roles(5, ["merlin"])
    with pytest.raises(GameError):
        validate_roles(5, ["percival"])
    with pytest.raises(GameError):
        validate_roles(5, ["merlin", "mordred", "oberon"])  # 3 evil specials > 2 evil seats


def roles_game(n, specials, seed=0):
    return AvalonGame(list(range(1, n + 1)), specials=specials, rng=random.Random(seed))


def who(g, role):
    return next(p for p, r in g.roles.items() if r == role)


def test_knowledge_rules():
    g = roles_game(10, ["merlin", "percival", "morgana", "mordred", "oberon"])
    merlin, percival, morgana = who(g, "merlin"), who(g, "percival"), who(g, "morgana")
    mordred, oberon, assassin = who(g, "mordred"), who(g, "oberon"), who(g, "assassin")
    seen_by_merlin = {p for p, _ in g.knowledge(merlin)}
    assert mordred not in seen_by_merlin and oberon in seen_by_merlin and morgana in seen_by_merlin
    assert {p for p, _ in g.knowledge(percival)} == {merlin, morgana}
    assert g.knowledge(oberon) == []
    seen_by_assassin = {p for p, _ in g.knowledge(assassin)}
    assert oberon not in seen_by_assassin and mordred in seen_by_assassin
    servant = who(g, "servant")
    assert g.knowledge(servant) == []


def test_two_fails_needed_on_quest_four_with_seven():
    assert E.fails_needed(7, 3) == 2
    assert E.fails_needed(6, 3) == 1
    assert E.fails_needed(7, 2) == 1


def test_good_cannot_fail_and_no_double_play():
    g = roles_game(5, ["merlin"])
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
    g = roles_game(6, ["merlin"])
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


def test_lady_passes_and_cannot_return():
    g = AvalonGame(list(range(1, 8)), specials=["merlin"], lady_of_the_lake=True, rng=random.Random(4))
    start_holder = g.lady_holder
    assert start_holder == g.seats[-1]  # to the right of the first leader
    # play two successful quests
    for _ in range(2):
        g.propose(g.leader, [p for p in g.seats if g.is_good(p)][: g.team_size()])
        for p in g.seats:
            g.vote(p, True)
        for p in list(g.team):
            g.play_card(p, True)
    assert g.phase == E.LADY
    assert start_holder not in g.lady_targets()
    t = g.lady_targets()[0]
    ev = g.use_lady(start_holder, t)
    assert ev[0].private_to == start_holder
    assert g.lady_holder == t and g.phase == E.PROPOSE


def test_assassin_hit_and_miss():
    for hit in (True, False):
        g = roles_game(5, ["merlin"], seed=9)
        g.phase = E.ASSASSINATE
        g.results = [True, True, True, None, None]
        merlin = who(g, "merlin")
        target = merlin if hit else next(p for p in g.assassin_choices() if p != merlin)
        g.assassinate(g.assassin(), target)
        assert g.winner == ("evil" if hit else "good")


import json


def roundtrip(g):
    return AvalonGame.from_dict(json.loads(json.dumps(g.to_dict())))


@pytest.mark.parametrize("n", [5, 7, 10])
def test_timeout_only_games_finish(n):
    for seed in range(60):
        g = AvalonGame(list(range(1, n + 1)), specials=["merlin", "percival", "morgana"] if n >= 7 else ["merlin"],
                      lady_of_the_lake=True, rng=random.Random(seed))
        for _ in range(300):
            if g.phase == E.OVER:
                break
            g.timeout()
            g = roundtrip(g)
        assert g.phase == E.OVER
        # proposals that time out count as rejected teams, so evil eventually wins by rejects
        assert g.winner == "evil" and g.win_reason == "rejects"


def test_vote_and_quest_timeouts():
    g = AvalonGame(list(range(1, 6)), specials=["merlin"], rng=random.Random(3))
    g.propose(g.leader, g.seats[:2])
    for p in g.seats[:3]:
        g.vote(p, True)
    g.timeout()                       # 3 yes of 5 -> approved; missing counted as reject
    assert g.phase == E.QUEST
    g.timeout()                       # missing cards count as success
    assert g.results[0] is True


def test_quest_roundtrip_identical():
    g = AvalonGame(list(range(1, 9)), specials=["merlin", "percival", "morgana", "mordred"], lady_of_the_lake=True,
                  rng=random.Random(5))
    g.propose(g.leader, g.seats[:3])
    for p in g.seats[:5]:
        g.vote(p, True)
    h = roundtrip(g)
    assert h.to_dict() == g.to_dict()
