from dataclasses import dataclass
from enum import StrEnum

from ..assay_bridge.contracts import Scenario


class PointState(StrEnum):
    PLANNED = 'planned'      # 已排程待签样
    SIGNED = 'signed'        # 已签样，时点不可再被覆盖
    HELD = 'held'            # 交班保留的最晚一次取样


class RosterState(StrEnum):
    SERVED = 'served'        # 本炉取样点全部落在当班服务窗内
    ROLLOVER = 'rollover'    # 窗不够，整单交下一班
    MANUAL = 'manual'        # 模型无法覆盖，转人工
    LOCKED = 'locked'        # 上游已锁定原流程
    CHAIN = 'chain'          # 缺少上游签收或现场手续


# 分层取样的生存概率落点：早段探前、中段包围预测稳定点、尾段盯长尾炉次
STRATA_LEVELS = (0.85, 0.65, 0.45, 0.25, 0.10, 0.04)
# 无校准误差带时的等距兜底分层
FALLBACK_LEVELS = (0.80, 0.60, 0.40, 0.20, 0.08)
POINT_DURATION = 5         # 单个取样点占用化验台位的半开区间长度（分钟）


@dataclass(frozen=True, slots=True)
class SamplePoint:
    seq: int
    at: int                 # 取样时点（当日分钟）
    end: int                # 台位占用结束（半开区间 [at, end)）
    layer: str              # 分层标签
    survival: float         # 该时点对应的剩余概率
    state: PointState = PointState.PLANNED
    note: str = ''


@dataclass(frozen=True, slots=True)
class SampleOrder:
    key: str
    region: str
    pool: str
    state: RosterState
    points: tuple[SamplePoint, ...]
    requested: int
    estimate: float | None
    radius: float
    lower_minute: int       # 可服务窗下界 max(scenario.start, arrival)
    upper_minute: int       # 可服务窗上界 min(scenario.stop, arrival+window)
    reason: str

    @property
    def planned_count(self) -> int:
        return len(self.points)

    @property
    def signed_count(self) -> int:
        return sum(point.state == PointState.SIGNED for point in self.points)

    @property
    def held_count(self) -> int:
        return sum(point.state == PointState.HELD for point in self.points)


@dataclass(frozen=True, slots=True)
class Roster:
    orders: tuple[SampleOrder, ...]
    scenario: Scenario
    model_hash: str
    source_sha256: str
    bench_count: int
    rollover_keys: tuple[str, ...]
    held_keys: tuple[str, ...]

    def verify(self) -> None:
        if len({order.key for order in self.orders}) != len(self.orders):
            raise RuntimeError('取样单出现重复炉次')
        busy: dict[tuple[str, str], list[tuple[int, int]]] = {}
        for order in self.orders:
            if order.state != RosterState.SERVED:
                if order.points:
                    raise RuntimeError('非当班服务炉次不得占台')
                continue
            if not order.points:
                raise RuntimeError('当班炉次必须至少有一个取样点')
            lane = (order.region, order.pool)
            for point in order.points:
                if not (order.lower_minute <= point.at < point.end <= order.upper_minute):
                    raise RuntimeError('取样点越出服务窗')
            timeline = busy.setdefault(lane, [])
            for left, right in timeline:
                for point in order.points:
                    if left < point.end and point.at < right:
                        raise RuntimeError('同一化验台位时段重叠')
            timeline.extend((point.at, point.end) for point in order.points)
            timeline.sort()
            for earlier, later in zip(timeline, timeline[1:]):
                if later[0] < earlier[1]:
                    raise RuntimeError('同一化验台位时段重叠')
        served = [o for o in self.orders if o.state == RosterState.SERVED]
        if set(self.rollover_keys) != {o.key for o in self.orders if o.state == RosterState.ROLLOVER}:
            raise RuntimeError('整单交下一班清单与炉次状态不一致')
        if set(self.held_keys) != {o.key for o in served if o.held_count}:
            raise RuntimeError('交班保留清单与取样点状态不一致')


@dataclass(frozen=True, slots=True)
class Receipt:
    key: str
    seq: int
    at: int
    received_day: int
