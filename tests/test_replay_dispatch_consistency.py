"""回放口径与线上派车版本一致性的端到端回归。"""

from copy import deepcopy

from redocket.censored_replay.service import backcheck, split
from redocket.engine import plan
from redocket.pallet_custody.service import known_labels, stage
from redocket.route_age.service import encode, learn_bank
from redocket.return_survival.service import fit
from redocket.settings import DEFAULT_DAY, FIELD_BOUNDS, GROUPS


def _replay_sources(packet):
    bounds = split(DEFAULT_DAY)
    book = stage(packet, DEFAULT_DAY)
    historical = stage(packet, bounds.train_before - 1)
    bank = learn_bank(historical.observations, bounds.train_before)
    signals = [encode(row, bank) for row in book.observations]
    history = [encode(row, bank) for row in historical.observations]
    model = fit(history, known_labels(historical, bounds.train_before - 1))
    assessment = backcheck(signals, book, bounds, model)
    return assessment.champions.sources


def test_online_dispatch_matches_offline_lane_champions(report, original):
    # 规则 7：离线回放选定的版本与线上派车逐单使用的版本一致。
    expected = _replay_sources(original)
    for entry in report.body["decisions"]:
        evidence = report.body["row_evidence"][entry["case_id"]]
        assert evidence["lane_version"] == expected[entry["cohort"]]
        if entry["status"] in {"allocated", "deferred", "monitor"}:
            assert entry["source"] == evidence["dispatch_source"]
    # 每条线路都必须出现在回放裁决里。
    assert set(expected) == set(GROUPS)


def test_late_revision_never_replaces_first_intake_measurement(packet, report):
    # 规则 6：重算历史回放时，晚到的改单记录不得替换托盘首次入账时的测量值。
    target = report.body["decisions"][0]["case_id"]
    original_obs = next(
        row for row in packet["observations"] if row["case_id"] == target
    )
    late_revision = deepcopy(original_obs)
    late_revision["revision"] = max(
        row["revision"]
        for row in packet["observations"]
        if row["case_id"] == target
    ) + 1
    # 超出一日入账窗口的改单：在快照时点不可见，测量值在范围内但被改动。
    late_revision["arrived"] = original_obs["day"] + 3
    late_revision["measurements"] = {
        key: (min(value + 1.0, FIELD_BOUNDS[key][1]) if value is not None else None)
        for key, value in original_obs["measurements"].items()
    }
    packet["observations"].append(late_revision)
    revised = plan(packet)
    # 晚到改单只进入隔离证据，不替换首录测量，也不改变任何派车决策。
    assert revised.body["row_evidence"][target]["measurements"] == report.body[
        "row_evidence"
    ][target]["measurements"]
    assert revised.body["decisions"] == report.body["decisions"]
    assert revised.body["model"] == report.body["model"]
    assert revised.body["evaluation"] == report.body["evaluation"]
    base_rejected = sum(report.body["intake"]["reasons"].values())
    revised_rejected = sum(revised.body["intake"]["reasons"].values())
    assert revised_rejected == base_rejected + 1


def test_replay_includes_in_transit_pallets_per_lane(report):
    # 规则 2/3：回放支持数包含仍在途托盘，并暴露成熟删失计数。
    lanes = report.body["evaluation"]["lane_versions"]
    overall = report.body["evaluation"]["overall"]
    assert overall["support"] > overall["observed_support"]
    assert overall["censored"] > 0
    for group in GROUPS:
        card = lanes[group]
        assert card["open_cases"] >= 0
        assert card["source"] in {"trained", "incumbent"}
        assert card["proven_loss_trained"] is not None
        assert card["proven_loss_incumbent"] is not None


def test_losing_lane_is_not_switched_by_any_global_gate(report):
    # 规则 5：全场门限通过也不能替输给旧版的线路换版。
    assert report.body["evaluation_passed"] is True
    for group, card in report.body["evaluation"]["lane_versions"].items():
        if card["source"] == "incumbent":
            for entry in report.body["decisions"]:
                if entry["cohort"] != group:
                    continue
                evidence = report.body["row_evidence"][entry["case_id"]]
                assert evidence["lane_version"] == "incumbent"
                if entry["status"] == "allocated":
                    assert entry["source"] == "champion_incumbent"
