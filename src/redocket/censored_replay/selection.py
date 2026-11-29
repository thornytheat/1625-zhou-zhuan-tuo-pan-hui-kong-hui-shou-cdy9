"""逐线路版本裁决：在途（右删失）托盘也计入回放证据。

只看先归还的托盘会系统性偏向乐观版本，慢线路上的托盘往往更晚才结案。
因此：

* 已结案托盘给出真实误差；
* 仍在途且在途天数已超过两版预估天数的「成熟删失」托盘，至少能证明
  ``|age - 估计|`` 这一误差差距（真实差距只会更大）；
* 其余未结案托盘的误差没有下界，按随访期内可实现的最坏情况处理；
* 只有新版在最坏情况下仍严格优于旧版已证表现时才换版，否则线路沿用旧版。
"""

from statistics import mean

from ..return_survival.estimator import FOLLOW_UP
from ..settings import GROUPS
from .contracts import Champions, LaneVerdict, ReplayRow


def is_mature(row: ReplayRow) -> bool:
    """在途天数已超过两版预估天数：该删失点能证明两版各自的误差差距。"""
    return (
        not row.occurred
        and row.elapsed is not None
        and row.elapsed > row.predicted
        and row.elapsed > row.incumbent
    )


def proven_loss(row: ReplayRow, use_trained: bool) -> float:
    """该托盘截至回放时点已经能证明的误差。"""
    estimate = row.predicted if use_trained else row.incumbent
    if row.occurred:
        return abs(row.actual - estimate)
    if is_mature(row):
        # 真实回空时长 T >= elapsed，故 |T - 估计| >= elapsed - 估计。
        return row.elapsed - estimate
    return 0.0


def worst_loss(row: ReplayRow, use_trained: bool) -> float:
    """该托盘在随访期内仍可实现的最大误差。

    已结案托盘误差固定；在途托盘的真实时长 T 落在 [elapsed, FOLLOW_UP]，
    误差关于 T 单调，最大误差取区间端点中离估计更远的一个。
    """
    estimate = row.predicted if use_trained else row.incumbent
    if row.occurred:
        return abs(row.actual - estimate)
    elapsed = row.elapsed if row.elapsed is not None else 0.0
    return max(abs(elapsed - estimate), abs(FOLLOW_UP - estimate))


def _average(values):
    return mean(values) if values else None


def decide_lane(group: str, rows: list[ReplayRow]) -> LaneVerdict:
    if not rows:
        return LaneVerdict(group, "incumbent", None, None, 0, 0, False, "NO_REPLAY")
    open_rows = [row for row in rows if not row.occurred]
    mature = [row for row in open_rows if is_mature(row)]
    proven_trained = _average([proven_loss(row, True) for row in rows])
    proven_incumbent = _average([proven_loss(row, False) for row in rows])
    # 新版要扛住每个未结案托盘都落到对它最不利的随访端点；
    # 旧版只拿已证误差作比较，任何可翻转的情形都留给旧版。
    worst_trained = _average([worst_loss(row, True) for row in rows])
    decisive = worst_trained < proven_incumbent
    source = "trained" if decisive else "incumbent"
    if not open_rows:
        reason = "OBSERVED_WIN" if decisive else "OBSERVED_LOSS"
    elif decisive:
        reason = "ROBUST_WIN"
    else:
        reason = "OPEN_CASES_RETAIN_INCUMBENT"
    return LaneVerdict(
        group,
        source,
        proven_trained,
        proven_incumbent,
        len(open_rows),
        len(mature),
        decisive,
        reason,
    )


def select_champions(rows: list[ReplayRow]) -> Champions:
    grouped = {group: [] for group in GROUPS}
    for row in rows:
        grouped.setdefault(row.group, []).append(row)
    lanes = tuple(
        decide_lane(group, grouped.get(group, []))
        for group in sorted(grouped)
    )
    return Champions(
        {lane.group: lane.source for lane in lanes},
        lanes,
    )
