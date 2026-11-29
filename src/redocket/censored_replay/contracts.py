from dataclasses import dataclass

from ..route_age.contracts import Signal


@dataclass(frozen=True)
class Folds:
    train_before: int
    calibrate_before: int
    validate_before: int
    snapshot: int


@dataclass(frozen=True)
class Paired:
    case_id: str
    group: str
    actual: float
    predicted: float
    incumbent: float
    occurred: bool


@dataclass(frozen=True)
class ReplayRow:
    case_id: str
    group: str
    actual: float
    predicted: float
    incumbent: float
    occurred: bool
    elapsed: float | None


@dataclass(frozen=True)
class LaneVerdict:
    group: str
    source: str
    proven_loss_trained: float | None
    proven_loss_incumbent: float | None
    open_cases: int
    mature_censored: int
    decided: bool
    reason: str


@dataclass(frozen=True)
class Champions:
    sources: dict[str, str]
    lanes: tuple[LaneVerdict, ...]


@dataclass(frozen=True)
class Assessment:
    calibration: tuple[tuple[float, float], ...]
    radius: float | None
    test_passed: bool
    report: dict
    champions: Champions | None = None


@dataclass(frozen=True)
class ScoreCard:
    signal: Signal
    estimate: float
    prior: float
    lower: float | None
    upper: float | None
    source: str = "trained"
