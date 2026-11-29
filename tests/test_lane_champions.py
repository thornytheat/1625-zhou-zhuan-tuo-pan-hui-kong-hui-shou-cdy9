"""逐线路版本裁决（含在途托盘）的回归用例。"""

import pytest

from redocket.censored_replay.contracts import ReplayRow
from redocket.censored_replay.selection import (
    decide_lane,
    is_mature,
    proven_loss,
    select_champions,
    worst_loss,
)
from redocket.return_survival.estimator import FOLLOW_UP

GROUP = "县域专线"


def row(case_id, actual, predicted, incumbent, occurred, elapsed=None):
    return ReplayRow(
        case_id, GROUP, actual, predicted, incumbent, occurred, elapsed
    )


def observed(case_id, actual, predicted, incumbent):
    return row(case_id, actual, predicted, incumbent, True)


def censored(case_id, elapsed, predicted, incumbent):
    return row(case_id, elapsed, predicted, incumbent, False, elapsed)


def test_mature_censored_pallet_proves_error_gap_for_both_versions():
    # 在途 15 天，两版都只预估 6~8 天：真实误差至少是 age - 估计。
    pallet = censored("P-慢", 15.0, 8.0, 6.0)
    assert is_mature(pallet)
    assert proven_loss(pallet, True) == pytest.approx(7.0)
    assert proven_loss(pallet, False) == pytest.approx(9.0)


def test_immature_censored_pallet_has_no_proven_gap_but_keeps_worst_case():
    # 在途 3 天，两版预估都更长：还证明不了任何误差差距。
    pallet = censored("P-早", 3.0, 8.0, 6.0)
    assert not is_mature(pallet)
    assert proven_loss(pallet, True) == 0.0
    assert proven_loss(pallet, False) == 0.0
    # 但随访期内它仍可能走到 25 天，误差上界对两版都成立。
    assert worst_loss(pallet, True) == pytest.approx(FOLLOW_UP - 8.0)
    assert worst_loss(pallet, False) == pytest.approx(FOLLOW_UP - 6.0)


def test_only_returned_pallets_would_misjudge_slow_lane():
    # 已结案的两笔上新版略胜；但一笔成熟在途托盘证明新版误差差距更大，
    # 计入后旧版的线路平均已证误差反而更小。
    rows = [
        observed("A", 10.0, 9.8, 9.0),
        observed("B", 10.0, 9.8, 9.0),
        censored("慢", 20.0, 7.0, 9.0),
    ]
    observed_only = rows[:2]
    assert decide_lane(GROUP, observed_only).source == "trained"
    verdict = decide_lane(GROUP, rows)
    assert verdict.source == "incumbent"
    assert verdict.mature_censored == 1
    assert verdict.proven_loss_incumbent < verdict.proven_loss_trained


def test_open_cases_that_can_flip_score_retain_incumbent():
    # 已结案部分新版略好，但未结案托盘在随访期内的最坏误差足以翻转。
    rows = [
        observed("A", 9.0, 9.0, 8.5),
        observed("B", 9.0, 9.0, 8.5),
        observed("C", 9.0, 9.0, 8.5),
        censored("未决", 2.0, 9.0, 8.5),
    ]
    verdict = decide_lane(GROUP, rows)
    assert verdict.source == "incumbent"
    assert verdict.open_cases == 1
    assert verdict.reason == "OPEN_CASES_RETAIN_INCUMBENT"


def test_trained_wins_only_when_robust_against_all_open_outcomes():
    # 新版在已结案与在途证据上都领先，且最坏情况仍优于旧版已证表现。
    rows = [
        observed("A", 9.5, 9.0, 2.0),
        observed("B", 9.5, 9.0, 2.0),
        censored("在途", 10.0, 9.0, 2.0),
    ]
    verdict = decide_lane(GROUP, rows)
    assert verdict.source == "trained"
    assert verdict.decided is True
    assert verdict.reason == "ROBUST_WIN"


def test_overall_lead_does_not_switch_a_losing_lane():
    # 两条线路：一条新版稳健获胜，另一条输给旧版，冠军必须逐线路独立。
    winner = [
        ReplayRow("W", "同城循环", 9.5, 9.0, 1.0, True, None),
        ReplayRow("W2", "同城循环", 10.0, 9.0, 1.0, False, 10.0),
    ]
    loser = [
        ReplayRow("L", GROUP, 9.0, 9.0, 6.0, True, None),
        ReplayRow("L2", GROUP, 15.0, 8.0, 6.0, False, 15.0),
    ]
    champions = select_champions([*winner, *loser])
    assert champions.sources["同城循环"] == "trained"
    assert champions.sources[GROUP] == "incumbent"


def test_empty_lane_defaults_to_incumbent():
    verdict = decide_lane("不存在的线路", [])
    assert verdict.source == "incumbent"
    assert verdict.decided is False
