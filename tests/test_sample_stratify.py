from glassflush.flush_survival.contracts import Probe
from glassflush.sample_roster.contracts import POINT_DURATION
from glassflush.sample_roster.stratify import (curve_for, inverse_hours, place_times,
                                               select_levels)


def test_select_levels_grows_toward_early_and_tail():
    assert select_levels(1) == (0.36,)
    assert select_levels(2) == (0.45, 0.25)
    three = select_levels(3)
    assert three[0] > 0.5 > three[-1]              # 既提前探点又留尾段
    five = select_levels(5)
    assert five[0] >= 0.85 and five[-1] <= 0.10   # 次数多了向提前与长尾两端扩展
    assert len(select_levels(6)) == 6


def test_inverse_hours_uses_first_crossing(prepared):
    model = prepared.fitted.estimator
    probe = Probe.from_prepared(prepared.candidates[0].draft.signal)
    curve = curve_for(model, probe)
    hour = inverse_hours(curve, 0.36)
    crossing = next(step.hours for step in curve if step.remaining <= 0.36)
    assert hour == crossing


def test_placed_times_stay_inside_window_and_ordered(prepared):
    model = prepared.fitted.estimator
    signal = next(c.draft.signal for c in prepared.candidates if c.estimate is not None)
    times = place_times(model, Probe.from_prepared(signal), 4, 12.0, 5.0, 400, 520)
    assert times is not None
    ats = [t.at for t in times]
    assert ats == sorted(ats) and len(set(ats)) == len(ats)
    assert all(400 <= t.at and t.at + POINT_DURATION <= 520 for t in times)


def test_window_too_small_rolls_the_whole_order(prepared):
    model = prepared.fitted.estimator
    signal = next(c.draft.signal for c in prepared.candidates if c.estimate is not None)
    # 4 个台位区间需要 20 分钟，窗只有 12 分钟
    assert place_times(model, Probe.from_prepared(signal), 4, 12.0, 5.0, 400, 412) is None


def test_degenerate_curve_uses_fallback_levels():
    class FlatStep:
        def __init__(self, remaining):
            self.hours = 10.0
            self.remaining = remaining
    flat = (FlatStep(0.7), FlatStep(0.4))   # 观察小时相同，分位跨度退化为零
    times = place_times(_StubModel(flat), _StubProbe(), 3, 12.0, 0.0, 400, 500)
    assert times is not None and len(times) == 3
    # 退化曲线仍要给出互异、有序且落在窗内的取样时点，而不是挤在同一分钟
    ats = [t.at for t in times]
    assert ats == sorted(ats) and len(set(ats)) == 3
    assert all(400 <= t.at and t.at + POINT_DURATION <= 500 for t in times)


class _StubModel:
    def __init__(self, curve):
        self.pivot = 0.0
        self.pooled = curve
        self.process_curves = {}


class _StubProbe:
    standard = (0.0, 0.0, 0.0, 0.0, 0.0)
    raw = (0.0, 0.0, 0.0, 0.0, 0.0)
