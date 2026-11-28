"""取样单编排：复用现有炉况特征、生存模型与独立校准。"""
from dataclasses import asdict
from hashlib import sha256
from json import dumps, loads
from pathlib import Path

from .contracts import Receipt, Roster, RosterState, SampleOrder, SamplePoint
from .planner import RosterInput, build_roster
from .storage import RosterArchive


def plan_roster(model, dataset_hash: str, model_hash: str, scenario, roster_input: RosterInput,
                receipts: tuple[Receipt, ...] = (),
                handover_keys: frozenset[str] = frozenset()) -> Roster:
    return build_roster(model, dataset_hash, model_hash, scenario, roster_input,
                        receipts, handover_keys)


def roster_input_from_batch(batch) -> RosterInput:
    signals = tuple(candidate.draft.signal for candidate in batch.candidates)
    estimates, radii, requested = {}, {}, {}
    for candidate in batch.candidates:
        key = candidate.draft.signal.record.key
        if candidate.estimate is not None:
            estimates[key] = candidate.estimate
            radii[key] = batch.replay.adjustment.radius
            # 沿用现有按估时确定的取样次数（domain.interpret 的申报数量）
            requested[key] = max(candidate.draft.units, 1)
    return RosterInput(signals, estimates, radii, requested)


def point_wire(point: SamplePoint) -> dict:
    return {'seq': point.seq, 'at': point.at, 'end': point.end, 'layer': point.layer,
            'survival': point.survival, 'state': point.state.value, 'note': point.note}


def order_wire(order: SampleOrder) -> dict:
    return {'key': order.key, 'region': order.region, 'pool': order.pool, 'state': order.state.value,
            'requested': order.requested, 'planned': len(order.points),
            'signed': order.signed_count, 'held': order.held_count,
            'estimate': round(order.estimate, 5) if order.estimate is not None else None,
            'radius': round(order.radius, 5), 'service_window': [order.lower_minute, order.upper_minute],
            'reason': order.reason, 'points': [point_wire(p) for p in order.points]}


def roster_wire(roster: Roster) -> dict:
    served = [o for o in roster.orders if o.state == RosterState.SERVED]
    points_total = sum(o.planned_count for o in served)
    state_counts = {state.value: sum(o.state == state for o in roster.orders) for state in RosterState}
    by_bench: dict[str, int] = {}
    for order in served:
        by_bench[f'{order.region}/{order.pool}'] = by_bench.get(f'{order.region}/{order.pool}', 0) + order.planned_count
    return {
        'scenario': asdict(roster.scenario),
        'model_hash': roster.model_hash,
        'source_sha256': roster.source_sha256,
        'state_counts': state_counts,
        'served_orders': len(served),
        'sample_points': points_total,
        'signed_points': sum(o.signed_count for o in served),
        'held_points': sum(o.held_count for o in served),
        'rollover_keys': list(roster.rollover_keys),
        'held_keys': list(roster.held_keys),
        'by_bench': dict(sorted(by_bench.items())),
        'orders': [order_wire(order) for order in roster.orders],
    }


def canonical(payload: dict) -> str:
    return dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def freeze_roster(roster: Roster) -> tuple[str, dict]:
    payload = roster_wire(roster)
    identifier = sha256(canonical(payload).encode()).hexdigest()
    return identifier, payload


def publish_roster(directory: Path, roster: Roster, expected_revision: int) -> dict:
    identifier, payload = freeze_roster(roster)
    archive = RosterArchive(directory)
    before = archive.head_revision()
    revision = archive.write_roster(identifier, canonical(payload), roster.model_hash,
                                    roster.source_sha256, expected_revision)
    return {'revision': revision, 'id': identifier, 'replay': revision <= before}


def published_payload(directory: Path, revision: int) -> dict | None:
    archive = RosterArchive(directory)
    coded = archive.load(revision)
    if coded is None:
        return None
    payload = loads(coded)
    if archive.identifier(revision) != sha256(canonical(payload).encode()).hexdigest():
        raise RuntimeError('归档取样单摘要不符')
    return payload
