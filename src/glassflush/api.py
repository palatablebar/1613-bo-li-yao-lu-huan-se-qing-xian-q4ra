from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from os import getenv

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field


from .settings import ALGORITHM, DEFAULT_BUDGET, SAMPLE_NAME, TITLE
from .furnace_orders.service import MAX_BYTES, inspect_feed, isolation_counts
from .assay_bridge.contracts import Disposition, Scenario
from .transition_bins.contracts import PublicationBlocked, StalePublication
from .transition_bins.service import from_archive, history, latest, manifest, publish
from .sample_roster.contracts import Receipt
from .sample_roster.service import (freeze_roster, plan_roster, publish_roster,
                                    published_payload, roster_input_from_batch)
from .sample_roster.storage import (RosterArchive, PointNotPlanned, ReceiptClosed,
                                    StaleRoster, UnknownOrder, UnknownRoster)
from .change_evidence.contracts import Windows
from .process import load_path, prepare_batch, preview
from .comparison import inspect_tradeoff


class WhatIf(BaseModel):
    model_config = ConfigDict(extra='forbid')
    budget: int = Field(DEFAULT_BUDGET,ge=0,le=10000,strict=True)
    reserve: int = Field(0,ge=0,le=10000,strict=True)
    region: str | None = Field(None,max_length=28)
    start: int = Field(360,ge=0,le=1439,strict=True)
    stop: int = Field(1005,gt=0,le=1440,strict=True)

    def scenario(self) -> Scenario:
        return Scenario(self.budget,self.reserve,self.region,self.start,self.stop)


class Comparison(BaseModel):
    model_config = ConfigDict(extra='forbid')
    baseline: WhatIf
    proposal: WhatIf


class Release(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: int = Field(ge=0,strict=True)
    id: str = Field(pattern=r'^[0-9a-f]{64}$')
    scenario: WhatIf


class RosterRelease(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: int = Field(ge=0,strict=True)
    scenario: WhatIf
    handover_keys: list[str] = Field(default_factory=list, max_length=500)


class SignSample(BaseModel):
    model_config = ConfigDict(extra='forbid')
    key: str = Field(min_length=1,max_length=48)
    seq: int = Field(ge=1,le=64,strict=True)
    received_day: int = Field(ge=1,le=50000,strict=True)


def application(feed: Path | None = None, directory: Path | None = None) -> FastAPI:
    source_file = feed or Path(getenv('SOURCE_FILE',f'sample_data/{SAMPLE_NAME}'))
    store = directory or Path(getenv('DISPATCH_STORE','state'))

    @asynccontextmanager
    async def onboard(app: FastAPI):
        content = load_path(source_file)
        app.state.content = content
        app.state.default = await run_in_threadpool(preview,content,Scenario(DEFAULT_BUDGET))
        yield

    app = FastAPI(title=TITLE,version='1.0.0',description='当班单据、近窗回放和可追溯派工。',lifespan=onboard)

    @app.get('/health',tags=['服务状态'])
    def health():
        record = app.state.default
        return {'service':TITLE,'status':'ok','readiness':record.state,'model':ALGORITHM,
                'dataset_sha256':record.source,'historical_train':record.payload['model']['train_rows'],
                'holdout_samples':record.payload['replay']['holdout']['count']}

    @app.get('/api/decisions',tags=['处置单'])
    def cases(limit: int = Query(20,ge=1,le=200),offset: int = Query(0,ge=0),
              region: str | None = Query(None,max_length=28), status: Disposition | None = None):
        plan = app.state.default
        rows = [case for case in plan.payload['decisions']
                if (region is None or case['region']==region) and (status is None or case['status']==status)]
        return {'id':plan.identifier,'total':len(rows),'offset':offset,'limit':limit,'items':rows[offset:offset+limit]}

    @app.get('/api/decisions/{key}',tags=['处置单'])
    def case_detail(key: str):
        for case in app.state.default.payload['decisions']:
            if case['key']==key:
                return case
        raise HTTPException(404,'未找到当班单据')

    @app.get('/api/snapshot',tags=['处置单'])
    def snapshot():
        state = latest(store)
        baseline = app.state.default
        return {'id':baseline.identifier,'revision':state['revision'] if state else 0,'result':baseline.payload}

    @app.post('/api/scenario',tags=['处置单'])
    def what_if(body: WhatIf):
        try:
            plan = preview(app.state.content,body.scenario())
        except ValueError as error:
            raise HTTPException(422,str(error)) from error
        head = latest(store)
        return {'id':plan.identifier,'revision':head['revision'] if head else 0,'result':plan.payload}

    @app.post('/api/compare',tags=['处置单'])
    def compare(body: Comparison):
        try:
            return inspect_tradeoff(app.state.content,body.baseline.scenario(),body.proposal.scenario())
        except ValueError as error:
            raise HTTPException(422,str(error)) from error

    @app.get('/api/briefing',tags=['处置单'])
    def briefing():
        current = app.state.default.payload
        return {'work':current['business'],'coverage':current['coverage'],'visibility':current['visibility']}

    @app.get('/api/replay',tags=['模型证据'])
    def replay():
        plan = app.state.default.payload
        return {'windows':plan['cohorts'],'summary':plan['replay'],'observed':plan['holdout_points']}

    @app.get('/api/model',tags=['模型证据'])
    def model():
        return {'fit':app.state.default.payload['model'],'signals':app.state.default.payload['features']}

    @app.get('/api/drift',tags=['模型证据'])
    def drift_report():
        return app.state.default.payload['drift']

    @app.post('/api/feed/validate',tags=['数据接收'])
    async def feed_check(request: Request):
        pieces = bytearray()
        async for piece in request.stream():
            if len(pieces)+len(piece)>MAX_BYTES:
                raise HTTPException(413,'CSV 超过 3.2 MB')
            pieces.extend(piece)
        try:
            report = await run_in_threadpool(inspect_feed,bytes(pieces))
        except ValueError as error:
            raise HTTPException(422,str(error)) from error
        return {**report.counts(),'reasons':isolation_counts(report),'sha256':report.dataset_hash}

    @app.post('/api/publish',tags=['归档'],status_code=201)
    def release(body: Release):
        try:
            plan = preview(app.state.content,body.scenario.scenario())
            if body.id!=plan.identifier:
                raise HTTPException(409,'预览摘要与待发布参数不一致')
            return publish(store,plan,body.expected_revision)
        except StalePublication as error:
            raise HTTPException(409,{'reason':str(error),'expected':error.expected,'current':error.actual}) from error
        except PublicationBlocked as error:
            raise HTTPException(409,str(error)) from error
        except ValueError as error:
            raise HTTPException(422,str(error)) from error

    @app.get('/api/ledger',tags=['归档'])
    def journal(limit: int = Query(30,ge=1,le=200)):
        return {'items':history(store,limit)}

    @app.get('/api/ledger/{identifier}',tags=['归档'])
    def archive(identifier: str):
        value = from_archive(store,identifier)
        if value is None:
            raise HTTPException(404,'找不到发布版本')
        return value

    @app.get('/api/manifest.csv',tags=['归档'])
    def current_manifest(identifier: str | None = None):
        if identifier is None:
            payload = app.state.default.payload
        else:
            fixed = from_archive(store,identifier)
            if fixed is None:
                raise HTTPException(404,'找不到发布版本')
            payload = fixed['result']
        return csv_response(payload)

    @app.post('/api/manifest.csv',tags=['归档'])
    def what_if_manifest(body: WhatIf):
        try:
            plan = preview(app.state.content,body.scenario())
        except ValueError as error:
            raise HTTPException(422,str(error)) from error
        return csv_response(plan.payload)

    @app.get('/api/roster',tags=['分层取样单'])
    def roster_preview(budget: int = Query(DEFAULT_BUDGET,ge=0,le=10000),
                       reserve: int = Query(0,ge=0,le=10000),
                       region: str | None = Query(None,max_length=28),
                       start: int = Query(360,ge=0,le=1439),
                       stop: int = Query(1005,gt=0,le=1440)):
        scenario = Scenario(budget, reserve, region, start, stop)
        batch = prepare_batch(app.state.content, Windows())
        roster = plan_roster(batch.fitted.estimator, batch.report.dataset_hash,
                             batch.fitted.signature, scenario,
                             roster_input_from_batch(batch))
        identifier, payload = freeze_roster(roster)
        head = RosterArchive(store).head_revision()
        return {'id': identifier, 'revision': head, 'result': payload}

    @app.post('/api/roster',tags=['分层取样单'])
    def roster_plan(body: RosterRelease):
        try:
            batch = prepare_batch(app.state.content, Windows())
            roster = plan_roster(batch.fitted.estimator, batch.report.dataset_hash,
                                 batch.fitted.signature, body.scenario.scenario(),
                                 roster_input_from_batch(batch),
                                 handover_keys=frozenset(body.handover_keys))
            return publish_roster(store, roster, body.expected_revision)
        except StaleRoster as error:
            raise HTTPException(409, {'reason': str(error), 'expected': error.expected,
                                      'current': error.actual}) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get('/api/roster/ledger',tags=['分层取样单'])
    def roster_ledger(limit: int = Query(30,ge=1,le=200)):
        return {'items': RosterArchive(store).history(limit)}

    @app.get('/api/roster/ledger/{revision}',tags=['分层取样单'])
    def roster_revision(revision: int):
        payload = published_payload(store, revision)
        if payload is None:
            raise HTTPException(404,'找不到已发布取样单')
        receipts = RosterArchive(store).receipts(revision)
        return {'revision': revision, 'result': payload,
                'receipts': [asdict(r) for r in receipts]}

    @app.post('/api/roster/ledger/{revision}/sign',tags=['分层取样单'],status_code=201)
    def roster_sign(revision: int, body: SignSample):
        archive = RosterArchive(store)
        payload = published_payload(store, revision)
        if payload is None:
            raise HTTPException(404,'找不到已发布取样单')
        order = next((item for item in payload['orders'] if item['key'] == body.key), None)
        if order is None:
            raise HTTPException(404,'该炉次不在已发布取样单内')
        point = next((p for p in order['points'] if p['seq'] == body.seq), None)
        if point is None:
            raise HTTPException(422,'该序号取样点不在已发布时点内，禁止改点或补点')
        receipt = Receipt(body.key, body.seq, point['at'], body.received_day)
        try:
            archive.sign(revision, receipt)
        except ReceiptClosed as error:
            raise HTTPException(409, str(error)) from error
        except PointNotPlanned as error:
            raise HTTPException(422, str(error)) from error
        except (UnknownRoster, UnknownOrder) as error:
            raise HTTPException(404,'找不到已发布取样单') from error
        return {'revision': revision, 'key': receipt.key, 'seq': receipt.seq,
                'at': receipt.at, 'received_day': receipt.received_day}

    return app


def csv_response(payload: dict) -> Response:
    return Response('\ufeff'+manifest(payload),media_type='text/csv',
                    headers={'Content-Disposition':'attachment; filename="dispatch-manifest.csv"'})


app = application()
