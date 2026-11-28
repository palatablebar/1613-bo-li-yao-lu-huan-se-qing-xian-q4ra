"""化验台位排程、整单交下一班与交班保留。

台位按 (片区, pool) 分 lane，同一时点重跑不重复占台（占用区间相同即视为同一台位事件）；
同一炉次只要有一个取样点无法在服务窗内落位，就整单交下一班，不做部分排班。
已签样点是冻结锚点，重排时保留且不能被新点覆盖；交班时未签样的当班炉次保留最晚一次取样。
"""
from dataclasses import dataclass, field

from ..assay_bridge.contracts import Scenario
from ..furnace_orders.contracts import Hold
from ..flush_survival.contracts import Probe
from ..flush_survival.estimator import FlushTiming
from ..melt_context.contracts import Prepared
from .contracts import (POINT_DURATION, PointState, Receipt, Roster, RosterState,
                        SampleOrder, SamplePoint)
from .stratify import PlannedTime, place_times


@dataclass
class _Lane:
    busy: list[tuple[int, int]] = field(default_factory=list)

    def conflict(self, start: int, end: int) -> bool:
        return any(left < end and start < right for left, right in self.busy)

    def occupy(self, start: int, end: int) -> None:
        self.busy.append((start, end))
        self.busy.sort()


@dataclass(frozen=True, slots=True)
class RosterInput:
    candidates: tuple[Prepared, ...]
    estimates: dict[str, float]      # key -> 校准后清线耗时（小时）
    radii: dict[str, float]          # key -> 独立校准误差带
    requested: dict[str, int]        # key -> 按估时确定的取样次数


def service_bounds(record, scenario: Scenario) -> tuple[int, int]:
    return max(scenario.start, record.arrival), min(scenario.stop, record.arrival + record.window)


def build_roster(model: FlushTiming, source_sha256: str, model_hash: str, scenario: Scenario,
                 roster_input: RosterInput, receipts: tuple[Receipt, ...] = (),
                 handover_keys: frozenset[str] = frozenset()) -> Roster:
    # 已签样点按炉次归组，作为重排时的冻结锚点
    frozen: dict[str, list[Receipt]] = {}
    for receipt in receipts:
        frozen.setdefault(receipt.key, []).append(receipt)

    lanes: dict[tuple[str, str], _Lane] = {}
    orders: list[SampleOrder] = []
    rollover_keys: list[str] = []
    held_keys: list[str] = []

    # 截止越紧的炉次先占台，保证长尾炉次空档优先让给窗口最短的单据
    ranking = sorted(roster_input.candidates,
                     key=lambda s: (s.record.arrival + s.record.window, s.record.key))

    for signal in ranking:
        record = signal.record
        lower, upper = service_bounds(record, scenario)
        estimate = roster_input.estimates.get(record.key)
        radius = roster_input.radii.get(record.key, 0.0)
        requested = roster_input.requested.get(record.key, 0)

        if record.hold == Hold.RESERVED:
            orders.append(SampleOrder(record.key, record.region, record.pool, RosterState.LOCKED, (),
                                      0, estimate, radius, lower, upper, '上游已锁定原流程'))
            continue
        if record.hold == Hold.CHAIN:
            orders.append(SampleOrder(record.key, record.region, record.pool, RosterState.CHAIN, (),
                                      0, estimate, radius, lower, upper, '缺少上游签收或现场手续'))
            continue
        if estimate is None or not signal.can_score() or requested <= 0:
            orders.append(SampleOrder(record.key, record.region, record.pool, RosterState.MANUAL, (),
                                      0, estimate, radius, lower, upper, '模型无法覆盖当前输入'))
            continue

        anchors = tuple(sorted(frozen.get(record.key, ()), key=lambda r: r.seq))
        planned = place_times(model, Probe.from_prepared(signal), requested, estimate,
                              radius, lower, upper)
        if planned is None:
            rollover_keys.append(record.key)
            orders.append(SampleOrder(record.key, record.region, record.pool, RosterState.ROLLOVER, (),
                                      requested, estimate, radius, lower, upper,
                                      '服务窗放不下全部取样点，整单交下一班'))
            continue

        lane = lanes.setdefault((record.region, record.pool), _Lane())
        points = _pack_points(planned, lane, anchors, lower, upper)
        if points is None:
            rollover_keys.append(record.key)
            orders.append(SampleOrder(record.key, record.region, record.pool, RosterState.ROLLOVER, (),
                                      requested, estimate, radius, lower, upper,
                                      '化验台位无完整可服务窗口，整单交下一班'))
            continue

        # 交班前未签样的当班炉次：把最晚一次取样标为保留，供下一班执行
        if record.key in handover_keys and not any(p.state == PointState.SIGNED for p in points):
            last = points[-1]
            points[-1] = SamplePoint(last.seq, last.at, last.end, last.layer, last.survival,
                                     PointState.HELD, '交班保留最晚一次取样')
            held_keys.append(record.key)

        reason = '沿用已签样锚点重排' if anchors else '分层取样点已排定'
        orders.append(SampleOrder(record.key, record.region, record.pool, RosterState.SERVED,
                                  tuple(points), requested, estimate, radius, lower, upper, reason))

    roster = Roster(tuple(orders), scenario, model_hash, source_sha256, len(lanes),
                    tuple(rollover_keys), tuple(held_keys))
    roster.verify()
    return roster


def _pack_points(planned: tuple[PlannedTime, ...], lane: _Lane,
                 anchors: tuple[Receipt, ...], lower: int, upper: int) -> list[SamplePoint] | None:
    points: list[SamplePoint] = []

    # 先固化已签样锚点：时点不可改、不可被覆盖；窗外锚点不占当班台位
    anchor_seqs = set()
    for receipt in anchors:
        anchor_seqs.add(receipt.seq)
        if lower <= receipt.at < upper:
            interval = (receipt.at, receipt.at + POINT_DURATION)
            if interval[1] > upper or lane.conflict(*interval):
                return None
            lane.occupy(*interval)
            points.append(SamplePoint(receipt.seq, receipt.at, interval[1], '已签样', 0.0,
                                      PointState.SIGNED, '已签样点不可覆盖'))

    pending = [(index, item) for index, item in enumerate(planned, start=1)
               if index not in anchor_seqs]
    placements: list[SamplePoint] = []

    def backtrack(position: int) -> bool:
        if position == len(pending):
            return True
        index, item = pending[position]
        # 名义时点只记录分层含义；落位时在整段服务窗内寻找不冲突台位，按序处理保持先后次序
        for start in range(lower, upper - POINT_DURATION + 1):
            end = start + POINT_DURATION
            if lane.conflict(start, end):
                continue
            lane.occupy(start, end)
            placements.append(SamplePoint(index, start, end, item.layer, item.survival,
                                          PointState.PLANNED, ''))
            if backtrack(position + 1):
                return True
            rolled = placements.pop()
            lane.busy.remove((rolled.at, rolled.end))
        return False

    if not backtrack(0):
        # 回溯中本炉新占的台位都已在失败路径上回滚；锚点占用始终保留
        return None

    result = points + placements
    result.sort(key=lambda point: point.seq)
    seqs = [point.seq for point in result]
    if len(seqs) != len(set(seqs)) or any(not 1 <= seq <= len(planned) for seq in seqs):
        return None
    if any(not (lower <= point.at < point.end <= upper) for point in result):
        return None
    return result
