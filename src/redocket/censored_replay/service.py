from collections import defaultdict
from dataclasses import replace

from ..pallet_custody.service import known_labels
from ..return_survival.service import score
from ..settings import METRIC_LABEL, TARGET
from .contracts import Assessment, Folds, ReplayRow, ScoreCard
from .evaluation import apply_calibration, calibrate, evaluate, percentile
from .selection import select_champions


def split(as_of):
    return Folds(as_of - 63, as_of - 34, as_of - 11, as_of)


def paired(signals, intake, after, before, reference_day, model):
    labels = known_labels(intake, reference_day)
    rows = []
    for item in signals:
        record = item.record
        if not (
            after <= record.day < before
            and record.arrived <= reference_day
            and record.case_id in labels
        ):
            continue
        label = labels[record.case_id]
        # 仍在途的托盘同样进入回放：只看先归还样本会把慢线路判错。
        rows.append(
            ReplayRow(
                record.case_id,
                record.group,
                label.value,
                score(model, item),
                score(model, item, baseline=True),
                label.occurred,
                record.reported.get("age"),
            )
        )
    return rows


def backcheck(signals, intake, bounds, model):
    calibration = paired(
        signals,
        intake,
        bounds.train_before,
        bounds.calibrate_before,
        bounds.calibrate_before - 1,
        model,
    )
    holdout = paired(
        signals,
        intake,
        bounds.calibrate_before,
        bounds.validate_before,
        bounds.snapshot - 1,
        model,
    )
    steps = calibrate(calibration, model.incumbent)
    evidence = [
        replace(row, predicted=apply_calibration(row.predicted, steps))
        for row in holdout
    ]
    radius = (
        None
        if TARGET in {"binary", "anomaly"} or len(calibration) < 16
        else percentile(
            [abs(row.actual - row.predicted) for row in calibration if row.occurred],
            0.80,
        )
    )
    overall = evaluate(evidence, radius)
    loss, benchmark = overall["loss"], overall["reference_loss"]
    if TARGET == "anomaly":
        rank = overall["auc"]
        passed = rank is not None and rank >= 0.48
    else:
        passed = (
            loss is not None
            and benchmark is not None
            and loss <= 1.25 * benchmark + 0.05
        )
    grouped = defaultdict(list)
    for row in evidence:
        grouped[row.group].append(row)
    # 逐线路裁决当班派车版本；在途托盘的可证误差与最坏情况都在内部处理。
    champions = select_champions(evidence)
    lane_cards = {
        lane.group: {
            "source": lane.source,
            "proven_loss_trained": lane.proven_loss_trained,
            "proven_loss_incumbent": lane.proven_loss_incumbent,
            "open_cases": lane.open_cases,
            "mature_censored": lane.mature_censored,
            "decisive": lane.decided,
            "reason": lane.reason,
        }
        for lane in champions.lanes
    }
    report = {
        "metric": METRIC_LABEL,
        "overall": overall,
        "groups": {k: evaluate(rows, radius) for k, rows in sorted(grouped.items())},
        "lane_versions": lane_cards,
        "calibration_cases": len(calibration),
        "holdout_cases": len(holdout),
        "holdout_days": [bounds.calibrate_before, bounds.validate_before - 1],
        "label_cutoffs": [
            bounds.train_before - 1,
            bounds.calibrate_before - 1,
            bounds.snapshot - 1,
        ],
        "fold_start": [
            bounds.train_before,
            bounds.calibrate_before,
            bounds.validate_before,
        ],
        "calibration_points": len(steps),
        "interval_radius": radius,
    }
    gate = (
        passed
        and model.state is not None
        and len(calibration) >= 16
        and overall["observed_support"] >= 16
    )
    return Assessment(steps, radius, gate, report, champions)


def score_card(model, assessment, signal, source="trained"):
    trained = apply_calibration(score(model, signal), assessment.calibration)
    prior = score(model, signal, baseline=True)
    operative = trained if source == "trained" else prior
    lower = (
        max(0.0, operative - assessment.radius)
        if assessment.radius is not None
        else None
    )
    upper = operative + assessment.radius if assessment.radius is not None else None
    return ScoreCard(signal, operative, prior, lower, upper, source)
