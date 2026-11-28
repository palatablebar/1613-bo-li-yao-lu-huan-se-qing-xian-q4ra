"""把生存模型翻译成具体取样时点。

炉次清线耗时以「小时」计，而现场单据的 arrival/window 是当日分钟，二者量纲不同。
这里用分层 KM 曲线的分位形态决定取样点的相对次序与疏密（稳定点附近更密、长尾留观察点），
再用独立校准的误差带把相对位置摊到该炉次自己的可服务窗内，保证每个时点都落在窗内。
"""
from dataclasses import dataclass

from ..flush_survival.contracts import Probe
from ..flush_survival.estimator import FlushTiming, group_name
from .contracts import FALLBACK_LEVELS, POINT_DURATION, STRATA_LEVELS

LAYER_NAMES = {
    0.85: '提前探点',
    0.80: '提前探点',
    0.65: '早段跟样',
    0.60: '早段跟样',
    0.45: '稳定点前',
    0.40: '稳定点前',
    0.36: '预测稳定点',
    0.25: '稳定点后',
    0.20: '稳定点后',
    0.10: '长尾观察',
    0.08: '长尾观察',
    0.04: '尾段留观',
}


def curve_for(model: FlushTiming, probe: Probe):
    return model.process_curves.get(group_name(probe, model.pivot), model.pooled)


def inverse_hours(curve, level: float) -> float:
    """返回剩余概率首次不高于 level 的观察小时；曲线未到底时沿用末端外推。"""
    for step in curve:
        if step.remaining <= level:
            return step.hours
    last = curve[-1]
    return last.hours * (1 + last.remaining * .22)


@dataclass(frozen=True, slots=True)
class PlannedTime:
    at: int
    layer: str
    survival: float


def select_levels(requested: int) -> tuple[float, ...]:
    """按取样次数选择分层落点：次数少时围预测稳定点，次数增加后向提前与长尾两端扩展。"""
    if requested <= 1:
        return (0.36,)
    if requested == 2:
        return (0.45, 0.25)
    if requested == 3:
        return (0.65, 0.45, 0.25)
    if requested == 4:
        return (0.65, 0.45, 0.25, 0.10)
    if requested == 5:
        return (0.85, 0.65, 0.45, 0.25, 0.10)
    chosen = list(STRATA_LEVELS[:requested])
    return tuple(chosen)


def place_times(model: FlushTiming, probe: Probe, requested: int, estimate: float,
                radius: float, lower: int, upper: int) -> tuple[PlannedTime, ...] | None:
    """生成落在半开服务窗 [lower, upper) 内的取样时点；窗不够返回 None。

    先用校准误差带 [estimate-radius, estimate+radius] 作为清线过程的合理跨度，把 KM
    分位小时线性归并到该跨度，得到保持生存曲线疏密形态的相对位置；再把相对位置映射到
    分钟服务窗。分位归并到同一分钟时按台位半开区间做单调化，避免相邻点重叠占台。
    """
    span_minutes = upper - lower
    if span_minutes <= 0:
        return None
    curve = curve_for(model, probe)
    levels = select_levels(requested)
    hours = [inverse_hours(curve, level) for level in levels]
    h_lo = max(0.1, estimate - max(0.0, radius))
    h_hi = max(h_lo + 0.1, estimate + max(0.0, radius))

    if max(hours) > min(hours):
        observed_lo, observed_hi = min(hours), max(hours)
        # 用观察到的分位小时跨度做归一化，保留曲线形态，再整体夹进校准跨度
        def normalize(hour: float) -> float:
            unit = (hour - observed_lo) / (observed_hi - observed_lo)
            target = h_lo + unit * (h_hi - h_lo)
            return (target - h_lo) / (h_hi - h_lo)
        fractions = [normalize(hour) for hour in hours]
    else:
        # 曲线退化时用兜底等距分层，避免所有点挤在同一分钟
        fractions = list(FALLBACK_LEVELS[:len(levels)]) if len(levels) > 1 else [0.5]

    # 服务窗连 n 个台位半开区间都放不下时，整单交下一班
    if requested * POINT_DURATION > span_minutes:
        return None

    nominal = [lower + round(fraction * (span_minutes - POINT_DURATION)) for fraction in fractions]
    planned: list[PlannedTime] = []
    previous_end = lower
    for level, at in zip(levels, nominal, strict=True):
        at = max(at, previous_end)
        if at + POINT_DURATION > upper:
            return None
        planned.append(PlannedTime(at, LAYER_NAMES.get(level, '分层取样'), level))
        previous_end = at + POINT_DURATION
    return tuple(planned)
