import random

import pytest

from hrbots.secret_gov import engine as E
from hrbots.secret_gov.engine import SecretGovGame, GameError


def cards_total(g):
    return (len(g.deck) + len(g.discard) + len(g.pres_hand) + len(g.chan_hand)
            + g.blue_enacted + g.red_enacted)


def play_random(n, seed):
    rng = random.Random(seed)
    g = SecretGovGame(list(range(100, 100 + n)), rng=random.Random(seed + 1))
    steps = 0
    while g.phase != E.OVER:
        steps += 1
        assert steps < 2000, "game did not terminate"
        assert cards_total(g) == 17
        assert g.president in g.alive
        if g.phase == E.NOMINATE:
            el = g.eligible_chancellors()
            assert g.president not in el
            assert g.last_chancellor not in el
            if len(g.alive) > 5:
                assert g.last_president not in el or g.last_president is None
            g.nominate(g.president, rng.choice(el))
        elif g.phase == E.VOTE:
            for p in list(g.alive):
                if g.phase != E.VOTE:
                    break
                g.vote(p, rng.random() < 0.6)
        elif g.phase == E.LEG_PRES:
            assert len(g.pres_hand) == 3
            g.president_discard(g.president, rng.randrange(3))
        elif g.phase == E.LEG_CHAN:
            assert len(g.chan_hand) == 2
            if g.veto_available() and rng.random() < 0.3:
                g.propose_veto(g.chancellor)
            else:
                g.chancellor_enact(g.chancellor, rng.randrange(2))
        elif g.phase == E.VETO:
            g.answer_veto(g.president, rng.random() < 0.5)
        elif g.phase == E.POWER:
            if g.pending_power == E.PEEK:
                g.peek(g.president)
            else:
                g.use_power(g.president, rng.choice(g.power_targets()))
    assert g.winner in ("blue", "red")
    return g


@pytest.mark.parametrize("n", range(5, 11))
def test_many_random_games_terminate_with_valid_state(n):
    reasons = set()
    for seed in range(400):
        g = play_random(n, seed * 13 + n)
        reasons.add((g.winner, g.win_reason))
        if g.win_reason == "policies":
            assert (g.blue_enacted == 5) if g.winner == "blue" else (g.red_enacted == 6)
        if g.win_reason == "boss_killed":
            assert g.boss() not in g.alive
    # every way to win should show up across 400 random games
    assert {r for _, r in reasons} >= {"policies", "boss_elected", "boss_killed"}


def test_role_counts_and_knowledge():
    for n, (b, r) in E.ROLE_COUNTS.items():
        g = SecretGovGame(list(range(n)), rng=random.Random(n))
        roles = list(g.roles.values())
        assert roles.count("blue") == b and roles.count("red") == r and roles.count("boss") == 1
        boss = g.boss()
        reds = [p for p, x in g.roles.items() if x == "red"]
        for p in reds:
            known = {q for q, _ in g.knowledge(p)}
            assert known == set(reds + [boss]) - {p}
        if n <= 6:
            assert {q for q, _ in g.knowledge(boss)} == set(reds)
        else:
            assert g.knowledge(boss) == []
        blues = [p for p, x in g.roles.items() if x == "blue"]
        assert all(g.knowledge(p) == [] for p in blues)


def fresh(n=7, seed=0):
    return SecretGovGame(list(range(1, n + 1)), rng=random.Random(seed))


def elect(g, chancellor):
    g.nominate(g.president, chancellor)
    for p in list(g.alive):
        if g.phase == E.VOTE:
            g.vote(p, True)


def test_chaos_after_three_failed_elections_clears_term_limits():
    g = fresh()
    # one successful government to set term limits
    p0 = g.president
    c0 = g.eligible_chancellors()[0]
    elect(g, c0)
    g.president_discard(g.president, 0)
    g.chancellor_enact(g.chancellor, 0)
    if g.phase == E.POWER:
        g.use_power(g.president, g.power_targets()[0]) if g.pending_power != E.PEEK else g.peek(g.president)
    assert g.last_president == p0 and g.last_chancellor == c0
    for _ in range(3):
        if g.phase == E.OVER:
            return
        g.nominate(g.president, g.eligible_chancellors()[0])
        for p in list(g.alive):
            if g.phase == E.VOTE:
                g.vote(p, False)
    assert g.election_tracker == 0
    assert g.last_president is None and g.last_chancellor is None
    assert g.history[-1].get("chaos") is True


def test_term_limit_with_five_alive_only_blocks_chancellor():
    g = fresh(n=5, seed=3)
    p0 = g.president
    c0 = g.eligible_chancellors()[0]
    elect(g, c0)
    g.president_discard(g.president, 0)
    g.chancellor_enact(g.chancellor, 0)
    assert g.phase == E.NOMINATE
    el = g.eligible_chancellors()
    assert c0 not in el
    if g.president != p0:
        assert p0 in el  # with 5 alive the last president may be nominated


def test_special_election_returns_to_left_of_caller():
    g = fresh(n=7, seed=5)
    # force state: 2 red policies enacted, next red triggers special election
    g.red_enacted = 2
    caller = g.president
    g.deck = ["red", "red", "red"] + g.deck
    elect(g, g.eligible_chancellors()[0])
    if g.phase == E.OVER:
        return
    g.president_discard(g.president, 0)
    g.chancellor_enact(g.chancellor, 0)
    assert g.phase == E.POWER and g.pending_power == E.SPECIAL
    # pick someone far around the table
    target = g.power_targets()[-1]
    g.use_power(caller, target)
    assert g.president == target and g.phase == E.NOMINATE
    # the special president's government fails
    g.nominate(target, g.eligible_chancellors()[0])
    for p in list(g.alive):
        g.vote(p, False)
    assert g.president == g._next_alive_after(caller)


def test_investigation_shows_boss_as_red_and_cannot_repeat():
    g = fresh(n=9, seed=8)
    g.deck = ["red", "red", "red"] + g.deck
    pres = g.president
    elect(g, g.eligible_chancellors()[0])
    if g.phase == E.OVER:
        return
    g.president_discard(pres, 0)
    g.chancellor_enact(g.chancellor, 0)
    assert g.pending_power == E.INVESTIGATE
    target = g.boss() if g.boss() != pres else g.power_targets()[0]
    ev = g.use_power(pres, target)
    res = [e for e in ev if e.kind == "investigate_result"][0]
    assert res.private_to == pres
    assert res.data["party"] == g.party_of(target)
    if target == g.boss():
        assert res.data["party"] == "red"
    assert target in g.investigated


def test_kill_boss_wins_for_blue():
    g = fresh(n=5, seed=2)
    g.red_enacted = 3
    g.phase = E.POWER
    g.pending_power = E.KILL
    if g.boss() == g.president:
        g.president = g._next_alive_after(g.president)
    g.use_power(g.president, g.boss())
    assert g.winner == "blue" and g.win_reason == "boss_killed"


def test_veto_flow():
    g = fresh(n=6, seed=11)
    g.red_enacted = 5
    elect(g, g.eligible_chancellors()[0])
    if g.phase == E.OVER:
        return  # boss elected
    g.president_discard(g.president, 0)
    assert g.veto_available()
    g.propose_veto(g.chancellor)
    g.answer_veto(g.president, False)
    assert g.phase == E.LEG_CHAN and not g.veto_available()
    with pytest.raises(GameError):
        g.propose_veto(g.chancellor)


def test_wrong_actor_rejected():
    g = fresh()
    other = next(p for p in g.alive if p != g.president)
    with pytest.raises(GameError):
        g.nominate(other, g.president)


def test_replace_player_keeps_role():
    g = fresh()
    old = g.seats[2]
    role = g.roles[old]
    g.replace_player(old, 999)
    assert g.roles[999] == role and old not in g.roles and 999 in g.alive


# ------------------------------------------------------------ timeouts, modkill, saving
import json


def roundtrip(g):
    return SecretGovGame.from_dict(json.loads(json.dumps(g.to_dict())))


@pytest.mark.parametrize("n", [5, 7, 10])
def test_games_driven_only_by_timeouts_finish(n):
    for seed in range(60):
        g = SecretGovGame(list(range(1, n + 1)), rng=random.Random(seed))
        for _ in range(500):
            if g.phase == E.OVER:
                break
            g.timeout()
            g = roundtrip(g)            # save/load between every step
            assert cards_total(g) == 17
        assert g.phase == E.OVER


def test_nominate_timeout_counts_as_failed_government():
    g = fresh()
    pres = g.president
    g.timeout()
    assert g.election_tracker == 1 and g.president != pres
    assert g.history[-1]["skipped"]


def test_vote_timeout_counts_missing_as_no():
    g = fresh()
    g.nominate(g.president, g.eligible_chancellors()[0])
    yes = g.alive[:3]
    for p in yes:
        g.vote(p, True)
    ev = g.timeout()
    res = next(e for e in ev if e.kind == "vote_result")
    assert res.data["passed"] is False  # 3 of 7 is not a majority
    assert all(res.data["votes"][p] is False for p in g.seats if p not in yes)


def test_roundtrip_mid_game_is_identical():
    rng = random.Random(4)
    g = SecretGovGame(list(range(1, 9)), rng=random.Random(9))
    for _ in range(25):
        if g.phase == E.OVER:
            break
        g.timeout()
    h = roundtrip(g)
    assert h.to_dict() == g.to_dict()
    # the random stream continues identically
    assert h.rng.random() == g.rng.random()


def test_modkill_rules():
    g = fresh(n=7, seed=2)
    target = next(p for p in g.alive if p != g.president and g.roles[p] != "boss")
    g.modkill(target)
    assert target not in g.alive and g.phase == E.NOMINATE
    pres = g.president
    g.modkill(pres) if g.roles[pres] != "boss" else None
    if g.roles.get(pres) != "boss":
        assert g.president != pres and g.phase == E.NOMINATE
    g.nominate(g.president, g.eligible_chancellors()[0])
    with pytest.raises(GameError):
        g.modkill(g.alive[0])   # not between governments
    boss_game = fresh(n=7, seed=3)
    ev = boss_game.modkill(boss_game.boss()) if boss_game.boss() != boss_game.president else None
    if ev:
        assert ev[0].data["boss"] and boss_game.phase != E.OVER  # host decides


def test_history_keeps_votes_for_stats():
    g = fresh()
    elect(g, g.eligible_chancellors()[0])
    if g.phase == E.OVER:
        return
    g.president_discard(g.president, 0)
    g.chancellor_enact(g.chancellor, 0)
    assert len(g.history[-1]["votes"]) == len(g.alive)
