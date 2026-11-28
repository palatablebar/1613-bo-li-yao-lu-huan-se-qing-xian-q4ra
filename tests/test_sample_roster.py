from dataclasses import replace

from glassflush.assay_bridge.contracts import Scenario
from glassflush.furnace_orders.contracts import Hold
from glassflush.sample_roster.contracts import PointState, Receipt, RosterState
from glassflush.sample_roster.planner import RosterInput, build_roster
from glassflush.sample_roster.service import roster_input_from_batch


def _scorable_signals(batch, count):
    out = []
    for candidate in batch.candidates:
        signal = candidate.draft.signal
        if signal.can_score() and candidate.estimate is not None:
            out.append((signal, candidate.estimate))
        if len(out) == count:
            break
    return out


def _move(signal, *, region='北一窑', pool='MELT-T', arrival=400, window=300, hold=None,
          key=None):
    record = replace(signal.record, region=region, pool=pool, arrival=arrival, window=window)
    if hold is not None:
        record = replace(record, hold=hold)
    if key is not None:
        record = replace(record, key=key)
    return replace(signal, record=record)


def _input(signals, estimates, radii, requested):
    return RosterInput(tuple(signals), estimates, radii, requested)


def test_default_roster_serves_scoreable_and_marks_manual_locked(prepared):
    roster = build_roster(prepared.fitted.estimator, 'src', 'model', Scenario(26, 1),
                          roster_input_from_batch(prepared))
    states = {order.state for order in roster.orders}
    assert RosterState.SERVED in states
    # 不可评分炉次转人工，锁定炉次保持锁定，均不占台
    for order in roster.orders:
        if order.state in (RosterState.MANUAL, RosterState.LOCKED, RosterState.CHAIN):
            assert order.points == ()
    # 每个当班炉次的取样点都落在自己的服务窗内
    for order in roster.orders:
        if order.state == RosterState.SERVED:
            assert order.points
            for point in order.points:
                assert order.lower_minute <= point.at < point.end <= order.upper_minute


def test_window_truncation_rolls_over_whole_orders(prepared):
    roster = build_roster(prepared.fitted.estimator, 'src', 'model',
                          Scenario(26, 1, start=360, stop=560),
                          roster_input_from_batch(prepared))
    assert roster.rollover_keys
    for order in roster.orders:
        if order.state == RosterState.ROLLOVER:
            assert order.points == ()                 # 整单交下一班，不做部分排班
        if order.state == RosterState.SERVED:
            assert all(p.end <= 560 for p in order.points)


def test_tiny_window_rolls_over_even_single_point(prepared):
    signal, estimate = _scorable_signals(prepared, 1)[0]
    one = _move(signal, arrival=500, window=3)         # 窗比一个台位区间还短
    ri = _input((one,), {one.record.key: estimate}, {one.record.key: 0.0},
                {one.record.key: 1})
    roster = build_roster(prepared.fitted.estimator, 'src', 'model',
                          Scenario(10, start=360, stop=1005), ri)
    order = roster.orders[0]
    assert order.state == RosterState.ROLLOVER and order.points == ()
    assert roster.rollover_keys == (one.record.key,)


def test_same_bench_collision_shifts_without_overlap(prepared):
    (s1, e1), (s2, e2) = _scorable_signals(prepared, 2)
    a = _move(s1, pool='MELT-C')
    b = _move(s2, pool='MELT-C')
    ri = _input((a, b), {a.record.key: e1, b.record.key: e2},
                {a.record.key: 5.0, b.record.key: 5.0},
                {a.record.key: 2, b.record.key: 2})
    roster = build_roster(prepared.fitted.estimator, 'src', 'model',
                          Scenario(10, start=360, stop=1005), ri)
    assert all(o.state == RosterState.SERVED for o in roster.orders)
    intervals = sorted((p.at, p.end) for o in roster.orders for p in o.points)
    for (_, right), (left, _) in zip(intervals, intervals[1:]):
        assert right <= left                            # 半开区间相邻不重叠


def test_same_timestamp_rerun_does_not_double_occupy(prepared):
    signal, estimate = _scorable_signals(prepared, 1)[0]
    one = _move(signal, pool='MELT-R', arrival=500, window=120)
    ri = _input((one,), {one.record.key: estimate}, {one.record.key: 0.0},
                {one.record.key: 2})
    scenario = Scenario(10, start=360, stop=1005)
    first = build_roster(prepared.fitted.estimator, 'src', 'model', scenario, ri)
    target = first.orders[0].points[0]
    receipts = (Receipt(one.record.key, target.seq, target.at, 126),)
    rerun = build_roster(prepared.fitted.estimator, 'src', 'model', scenario, ri,
                         receipts=receipts)
    order = next(o for o in rerun.orders if o.key == one.record.key)
    signed = [p for p in order.points if p.state == PointState.SIGNED]
    assert len(signed) == 1 and signed[0].at == target.at
    # 台位占用区间互不重叠，签样点没有产生第二条占用
    intervals = sorted((p.at, p.end) for p in order.points)
    for (_, right), (left, _) in zip(intervals, intervals[1:]):
        assert right <= left


def test_signed_point_cannot_be_overwritten_on_replan(prepared):
    (s1, e1), (s2, e2) = _scorable_signals(prepared, 2)
    a = _move(s1, pool='MELT-F')
    b = _move(s2, pool='MELT-F')
    ri = _input((a, b), {a.record.key: e1, b.record.key: e2},
                {a.record.key: 5.0, b.record.key: 5.0},
                {a.record.key: 2, b.record.key: 2})
    scenario = Scenario(10, start=360, stop=1005)
    first = build_roster(prepared.fitted.estimator, 'src', 'model', scenario, ri)
    anchor = first.orders[0].points[0]
    receipts = (Receipt(a.record.key, anchor.seq, anchor.at, 126),)
    rerun = build_roster(prepared.fitted.estimator, 'src', 'model', scenario, ri,
                         receipts=receipts)
    order = next(o for o in rerun.orders if o.key == a.record.key)
    kept = next(p for p in order.points if p.seq == anchor.seq)
    assert kept.state == PointState.SIGNED and kept.at == anchor.at
    # 全 lane 仍然无重叠
    intervals = sorted((p.at, p.end) for o in rerun.orders for p in o.points)
    for (_, right), (left, _) in zip(intervals, intervals[1:]):
        assert right <= left


def test_handover_keeps_latest_sample_for_unsigned_order(prepared):
    signal, estimate = _scorable_signals(prepared, 1)[0]
    one = _move(signal, pool='MELT-H')
    ri = _input((one,), {one.record.key: estimate}, {one.record.key: 0.0},
                {one.record.key: 3})
    roster = build_roster(prepared.fitted.estimator, 'src', 'model',
                          Scenario(10, start=360, stop=1005), ri,
                          handover_keys=frozenset({one.record.key}))
    order = roster.orders[0]
    assert order.points[-1].state == PointState.HELD
    assert roster.held_keys == (one.record.key,)
    assert not any(p.state == PointState.SIGNED for p in order.points)


def test_handover_skipped_when_order_already_signed(prepared):
    signal, estimate = _scorable_signals(prepared, 1)[0]
    one = _move(signal, pool='MELT-G')
    ri = _input((one,), {one.record.key: estimate}, {one.record.key: 0.0},
                {one.record.key: 3})
    scenario = Scenario(10, start=360, stop=1005)
    first = build_roster(prepared.fitted.estimator, 'src', 'model', scenario, ri)
    anchor = first.orders[0].points[0]
    receipts = (Receipt(one.record.key, anchor.seq, anchor.at, 126),)
    roster = build_roster(prepared.fitted.estimator, 'src', 'model', scenario, ri,
                          receipts=receipts, handover_keys=frozenset({one.record.key}))
    order = roster.orders[0]
    assert not any(p.state == PointState.HELD for p in order.points)
    assert roster.held_keys == ()


def test_locked_and_chain_orders_never_book_a_bench(prepared):
    signal, estimate = _scorable_signals(prepared, 1)[0]
    locked = _move(signal, pool='MELT-L', hold=Hold.RESERVED, key='KILN-LOCK-1')
    chained = _move(signal, pool='MELT-N', hold=Hold.CHAIN, key='KILN-CHAIN-1')
    ri = _input((locked, chained),
                {locked.record.key: estimate, chained.record.key: estimate},
                {locked.record.key: 0.0, chained.record.key: 0.0},
                {locked.record.key: 2, chained.record.key: 2})
    roster = build_roster(prepared.fitted.estimator, 'src', 'model',
                          Scenario(10, start=360, stop=1005), ri)
    by_key = {o.key: o.state for o in roster.orders}
    assert by_key[locked.record.key] == RosterState.LOCKED
    assert by_key[chained.record.key] == RosterState.CHAIN
    assert all(o.points == () for o in roster.orders)


def test_roster_is_deterministic(prepared):
    scenario = Scenario(26, 1)
    r1 = build_roster(prepared.fitted.estimator, 'src', 'model', scenario,
                      roster_input_from_batch(prepared))
    r2 = build_roster(prepared.fitted.estimator, 'src', 'model', scenario,
                      roster_input_from_batch(prepared))
    assert r1 == r2


def test_bench_exhaustion_rolls_over_whole_orders_without_overlap(prepared):
    base = [c.draft.signal for c in prepared.candidates
            if c.draft.signal.can_score() and c.estimate is not None][:12]
    signals = [replace(s, record=replace(s.record, key=f'KILN-X{i:02d}', region='北一窑',
                                         pool='LANE1', arrival=400, window=90))
               for i, s in enumerate(base)]
    ri = _input(tuple(signals), {s.record.key: 12.0 for s in signals},
                {s.record.key: 5.0 for s in signals},
                {s.record.key: 4 for s in signals})
    roster = build_roster(prepared.fitted.estimator, 'src', 'model',
                          Scenario(40, start=360, stop=1005), ri)
    intervals = sorted((p.at, p.end) for o in roster.orders for p in o.points)
    for (_, right), (left, _) in zip(intervals, intervals[1:]):
        assert right <= left
    # 90 分钟 lane 至多容纳 18 个 5 分钟区间，4 炉 × 4 点 = 16，其余整单交下一班
    served = [o for o in roster.orders if o.state == RosterState.SERVED]
    rolled = [o for o in roster.orders if o.state == RosterState.ROLLOVER]
    assert len(served) == 4 and len(rolled) == 8
    assert all(not o.points for o in rolled)
