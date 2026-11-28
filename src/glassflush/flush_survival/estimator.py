from dataclasses import dataclass
from typing import Iterable
import numpy as np

from .contracts import LearningRow, Probe


@dataclass(frozen=True)
class Step:
    hours: float
    at_risk: int
    stable: int
    withdrew: int
    remaining: float


@dataclass(frozen=True)
class FlushTiming:
    pivot: float
    pooled: tuple[Step, ...]
    process_curves: dict[str, tuple[Step, ...]]

    def predict(self, probe: Probe) -> float:
        regime = group_name(probe, self.pivot)
        selected = self.process_curves.get(regime, self.pooled)
        threshold = .36
        for step in selected:
            if step.remaining <= threshold:
                return step.hours
        observed_hours = selected[-1].hours
        return observed_hours * (1 + selected[-1].remaining * .22)

    def describe(self) -> dict:
        def summarize(curve):
            return [{'hours': step.hours, 'remaining': step.remaining, 'at_risk': step.at_risk,
                     'confirmed': step.stable, 'censored': step.withdrew} for step in curve]
        return {'melt_boundary': self.pivot, 'pooled': summarize(self.pooled),
                'regime_curves': {key: summarize(value) for key, value in self.process_curves.items()}}


def group_name(probe: Probe, pivot: float) -> str:
    residence, gap, _, _, _ = probe.standard
    burden = .67 * residence + .33 * gap
    refractory = probe.raw[3] >= 29.0
    return f'{"high" if burden >= pivot else "low"}-{int(refractory)}'


def survival_table(records: Iterable[tuple[float, bool]]) -> tuple[Step, ...]:
    bins: dict[float, list[int]] = {}
    for hours, complete in records:
        stabilized, withdrew = bins.setdefault(hours, [0, 0])
        bins[hours] = [stabilized + int(complete), withdrew + int(not complete)]
    at_risk = sum(sum(values) for values in bins.values())
    current = 1.0
    timeline = []
    for hours, (stable, withdrew) in sorted(bins.items()):
        current *= (at_risk - stable) / at_risk
        timeline.append(Step(hours, at_risk, stable, withdrew, current))
        at_risk -= stable + withdrew
    return tuple(timeline)


def fit_estimator(rows: tuple[LearningRow, ...]) -> FlushTiming:
    pivot = float(np.median([.67*r.probe.standard[0]+.33*r.probe.standard[1] for r in rows]))
    pooled = survival_table((r.outcome, r.complete) for r in rows)
    strata: dict[str, list[tuple[float, bool]]] = {}
    for row in rows:
        strata.setdefault(group_name(row.probe, pivot), []).append((row.outcome, row.complete))
    regime = {name: survival_table(observations) for name, observations in strata.items()
              if len(observations) >= 7 and sum(complete for _, complete in observations) >= 3}
    return FlushTiming(pivot, pooled, regime)
