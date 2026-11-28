import pytest

from glassflush.assay_bridge.contracts import Scenario
from glassflush.sample_roster.contracts import Receipt, RosterState
from glassflush.sample_roster.service import (freeze_roster, plan_roster,
                                              publish_roster, published_payload,
                                              roster_input_from_batch)
from glassflush.sample_roster.storage import (RosterArchive, ReceiptClosed,
                                              StaleRoster, UnknownRoster)


def _roster(prepared, **scenario):
    return plan_roster(prepared.fitted.estimator, prepared.report.dataset_hash,
                       prepared.fitted.signature,
                       Scenario(scenario.pop('budget', 26), scenario.pop('reserve', 1),
                                **scenario),
                       roster_input_from_batch(prepared))


def test_publish_is_immutable_and_idempotent(tmp_path, prepared):
    roster = _roster(prepared)
    first = publish_roster(tmp_path, roster, 0)
    assert first['revision'] == 1 and first['replay'] is False
    again = publish_roster(tmp_path, roster, 1)
    assert again['revision'] == 1 and again['replay'] is True
    payload = published_payload(tmp_path, 1)
    assert payload['model_hash'] == prepared.fitted.signature


def test_stale_publish_keeps_head(tmp_path, prepared):
    publish_roster(tmp_path, _roster(prepared, budget=26), 0)
    with pytest.raises(StaleRoster):
        publish_roster(tmp_path, _roster(prepared, budget=20), 0)
    assert RosterArchive(tmp_path).head_revision() == 1


def test_sign_receipt_is_append_only_and_blocks_repeat(tmp_path, prepared):
    publish_roster(tmp_path, _roster(prepared), 0)
    payload = published_payload(tmp_path, 1)
    order = next(o for o in payload['orders'] if o['state'] == 'served')
    key, seq, at = order['key'], order['points'][0]['seq'], order['points'][0]['at']
    archive = RosterArchive(tmp_path)
    archive.sign(1, Receipt(key, seq, at, 126))
    with pytest.raises(ReceiptClosed):
        archive.sign(1, Receipt(key, seq, at, 127))
    receipts = archive.receipts(1)
    assert receipts == (Receipt(key, seq, at, 126),)
    # 签样回执不改写已发布取样单
    assert published_payload(tmp_path, 1) == payload


def test_sign_unknown_roster_and_point_are_rejected(tmp_path, prepared):
    publish_roster(tmp_path, _roster(prepared), 0)
    archive = RosterArchive(tmp_path)
    with pytest.raises(UnknownRoster):
        archive.sign(99, Receipt('x', 1, 400, 126))
    payload = published_payload(tmp_path, 1)
    order = next(o for o in payload['orders'] if o['state'] == 'served')
    with pytest.raises(Exception):
        archive.sign(1, Receipt(order['key'], 999, 400, 126))


def test_late_record_only_affects_future_revision(tmp_path, prepared):
    """已发布取样单不改写；迟到数据只在后续排班出现。"""
    first_roster = _roster(prepared)
    publish_roster(tmp_path, first_roster, 0)
    snapshot = published_payload(tmp_path, 1)

    # 用不同预算代表后续重算，发布为新版；旧版内容必须保持不变
    second = publish_roster(tmp_path, _roster(prepared, budget=8), 1)
    assert second['revision'] == 2
    assert published_payload(tmp_path, 1) == snapshot
    assert RosterArchive(tmp_path).history()[0]['revision'] == 2


def test_freeze_identifier_tracks_content(prepared):
    a = freeze_roster(_roster(prepared, budget=26))
    b = freeze_roster(_roster(prepared, budget=20))
    assert a[0] != b[0]
    assert freeze_roster(_roster(prepared, budget=26))[0] == a[0]


def test_handover_publish_records_held_points(tmp_path, prepared):
    roster = _roster(prepared)
    held_key = next(o.key for o in roster.orders if o.state == RosterState.SERVED)
    handover = plan_roster(prepared.fitted.estimator, prepared.report.dataset_hash,
                           prepared.fitted.signature, Scenario(26, 1),
                           roster_input_from_batch(prepared),
                           handover_keys=frozenset({held_key}))
    publish_roster(tmp_path, handover, 0)
    payload = published_payload(tmp_path, 1)
    assert payload['held_keys'] == [held_key]
    order = next(o for o in payload['orders'] if o['key'] == held_key)
    assert order['points'][-1]['state'] == 'held'
