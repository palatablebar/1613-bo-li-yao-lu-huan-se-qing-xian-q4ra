from pathlib import Path

from fastapi.testclient import TestClient

from glassflush.api import application
from glassflush.cli import run
from glassflush.settings import SAMPLE_NAME


def feed():
    return Path(__file__).resolve().parent.parent / 'sample_data' / SAMPLE_NAME


def test_roster_preview_embedded_in_snapshot(tmp_path):
    with TestClient(application(feed(), tmp_path)) as web:
        snapshot = web.get('/api/snapshot').json()['result']
        roster = snapshot['sample_roster']
        assert roster['served_orders'] > 0
        assert roster['sample_points'] == sum(len(o['points']) for o in roster['orders']
                                              if o['state'] == 'served')
        # 每个取样点都在所属炉次服务窗内
        for order in roster['orders']:
            lo, hi = order['service_window']
            assert all(lo <= p['at'] < p['end'] <= hi for p in order['points'])


def test_roster_publish_sign_and_immutable_replay(tmp_path):
    with TestClient(application(feed(), tmp_path)) as web:
        preview = web.get('/api/roster').json()
        assert preview['revision'] == 0
        published = web.post('/api/roster', json={
            'expected_revision': 0, 'scenario': {'budget': 26, 'reserve': 1}}).json()
        revision = published['revision']
        # 陈旧版号被拒
        stale = web.post('/api/roster', json={
            'expected_revision': 0, 'scenario': {'budget': 26, 'reserve': 1}})
        assert stale.status_code == 409
        # 同内容重发返回原版
        replay = web.post('/api/roster', json={
            'expected_revision': revision, 'scenario': {'budget': 26, 'reserve': 1}}).json()
        assert replay['revision'] == revision and replay['replay'] is True

        detail = web.get(f'/api/roster/ledger/{revision}').json()
        order = next(o for o in detail['result']['orders'] if o['state'] == 'served')
        key, seq, at = order['key'], order['points'][0]['seq'], order['points'][0]['at']
        signed = web.post(f'/api/roster/ledger/{revision}/sign',
                          json={'key': key, 'seq': seq, 'received_day': 126})
        assert signed.status_code == 201 and signed.json()['at'] == at
        # 重复签样被拒，已发布单不改写
        assert web.post(f'/api/roster/ledger/{revision}/sign',
                        json={'key': key, 'seq': seq, 'received_day': 127}).status_code == 409
        assert web.get(f'/api/roster/ledger/{revision}').json()['result'] == detail['result']
        # 不存在的炉次与序号
        assert web.post(f'/api/roster/ledger/{revision}/sign',
                        json={'key': 'NOPE', 'seq': 1, 'received_day': 126}).status_code == 404
        assert web.post(f'/api/roster/ledger/{revision}/sign',
                        json={'key': key, 'seq': 999, 'received_day': 126}).status_code == 422
        assert web.get('/api/roster/ledger/999').status_code == 404


def test_roster_tight_window_forces_rollover(tmp_path):
    with TestClient(application(feed(), tmp_path)) as web:
        body = web.post('/api/roster', json={
            'expected_revision': 0,
            'scenario': {'budget': 26, 'reserve': 1, 'start': 360, 'stop': 560}}).json()
        revision = body['revision']
        payload = web.get(f'/api/roster/ledger/{revision}').json()['result']
        assert payload['rollover_keys']
        for order in payload['orders']:
            if order['state'] == 'rollover':
                assert order['points'] == []
            if order['state'] == 'served':
                assert all(p['end'] <= 560 for p in order['points'])


def test_roster_handover_holds_latest_sample(tmp_path):
    with TestClient(application(feed(), tmp_path)) as web:
        preview = web.get('/api/roster').json()['result']
        held_key = next(o['key'] for o in preview['orders'] if o['state'] == 'served')
        body = web.post('/api/roster', json={
            'expected_revision': 0, 'scenario': {'budget': 26, 'reserve': 1},
            'handover_keys': [held_key]}).json()
        payload = web.get(f"/api/roster/ledger/{body['revision']}").json()['result']
        order = next(o for o in payload['orders'] if o['key'] == held_key)
        assert order['points'][-1]['state'] == 'held'
        assert payload['held_keys'] == [held_key]


def test_cli_roster_publish_and_sign(tmp_path, capsys):
    import json
    source, store = feed(), tmp_path / 'cli'
    assert run(['--source', str(source), '--store', str(store), 'roster',
                '--budget', '26', '--reserve', '1']) == 0
    capsys.readouterr()
    assert run(['--source', str(source), '--store', str(store), 'roster-publish',
                '--budget', '26', '--reserve', '1', '--expected-revision', '0']) == 0
    capsys.readouterr()
    assert run(['--source', str(source), '--store', str(store),
                'roster-ledger', '--revision', '1']) == 0
    payload = json.loads(capsys.readouterr().out)
    order = next(o for o in payload['result']['orders'] if o['state'] == 'served')
    code = run(['--source', str(source), '--store', str(store), 'roster-sign',
                '--revision', '1', '--key', order['key'], '--seq',
                str(order['points'][0]['seq']), '--received-day', '126'])
    assert code == 0
    # 重复签样失败
    bad = run(['--source', str(source), '--store', str(store), 'roster-sign',
               '--revision', '1', '--key', order['key'], '--seq',
               str(order['points'][0]['seq']), '--received-day', '127'])
    assert bad == 2
