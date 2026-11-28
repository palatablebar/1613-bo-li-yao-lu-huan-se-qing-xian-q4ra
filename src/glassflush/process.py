from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

from .settings import FIELDS, MODE, RESOURCE, SIGNAL_NAMES, TITLE, TARGET, WORKFLOW
from .furnace_orders.service import MAX_BYTES, inspect_feed, isolation_counts
from .change_evidence.contracts import Windows
from .change_evidence.service import split, temporal_report
from .change_evidence.visibility import exposure
from .melt_context.service import fit, prepare_all, profile_evidence
from .melt_context.audit import compare_support
from .flush_survival.service import describe, estimate, explain, fit_model
from .color_confirm.service import backcheck
from .glass_cohorts.service import drift
from .glass_cohorts.coverage import confidence, missing_alignment
from .assay_bridge.contracts import Candidate, Scenario
from .assay_bridge.service import allocate, draft
from .transition_bins.service import decision_line, freeze
from .transition_bins.briefing import summarize, tally
from .sample_roster.service import plan_roster, roster_input_from_batch, roster_wire


@dataclass(frozen=True, slots=True)
class PreparedBatch:
    report: object
    vintage: object
    profile: object
    fitted: object
    replay: object
    shift: object
    candidates: tuple[Candidate,...]


@lru_cache(maxsize=3)
def prepare_batch(content: bytes, windows: Windows) -> PreparedBatch:
    feed = inspect_feed(content)
    vintage = split(feed.tickets,windows)
    profile = fit(vintage.train.evaluated)
    train = prepare_all(profile,vintage.train.evaluated)
    calibration = prepare_all(profile,vintage.calibration.evaluated)
    holdout = prepare_all(profile,vintage.holdout.evaluated)
    incoming = prepare_all(profile,vintage.live)
    fitted = fit_model(train,profile)
    replay = backcheck(fitted,calibration,holdout)
    shift = drift(train,incoming,replay)
    items = []
    adjustment = replay.adjustment
    for item in incoming:
        raw = estimate(fitted,item) if item.can_score() else None
        value = adjustment.apply(raw) if raw is not None else None
        sensitivity = explain(fitted,item,raw).contributions if raw is not None else ()
        interval = adjustment.interval(value) if value is not None and adjustment.native_scale else None
        plan = draft(item,value,adjustment.radius)
        items.append(Candidate(plan,value,interval,sensitivity))
    return PreparedBatch(feed,vintage,profile,fitted,replay,shift,tuple(items))


def load_path(path: Path) -> bytes:
    with path.open('rb') as document:
        return document.read(MAX_BYTES+1)


def scenario_view(scenario: Scenario) -> dict:
    return asdict(scenario)


def baseline_rows(batch: PreparedBatch) -> list[dict]:
    adjustment = batch.replay.adjustment
    return [{'id':row.key,'region':row.region,'day':row.day,
             'observed':row.observed,'estimate':round(adjustment.apply(row.estimate),5),
             'matured':row.confirmed} for row in batch.replay.points]


def preview(content: bytes, scenario: Scenario, windows: Windows = Windows()):
    batch = prepare_batch(content,windows)
    if scenario.region and scenario.region not in batch.shift.by_region:
        raise ValueError('所选片区在当班批次中没有单据')
    schedule = allocate(batch.candidates,scenario)
    roster = plan_roster(batch.fitted.estimator, batch.report.dataset_hash,
                         batch.fitted.signature, scenario,
                         roster_input_from_batch(batch))
    report = batch.report
    isolated = [asdict(row) for row in report.rejected]
    decisions = [decision_line(row) for row in schedule.rows]
    for line in decisions:
        line['business_evidence'] = summarize(line)
    counts = {status:sum(row['status']==status for row in decisions)
              for status in ('booked','wait','manual','normal','locked')}
    model = describe(batch.fitted)
    signal_support = compare_support((candidate.draft.signal for candidate in batch.candidates),batch.profile)
    shift = batch.shift.view()
    if missing_alignment(signal_support,shift):
        raise RuntimeError('单据缺测与漂移统计无法对账')
    payload = {'context':{'title':TITLE,'target':TARGET,'estimate_type':MODE,'resource':RESOURCE,'workflow':WORKFLOW,
                          'fields':[asdict(field) for field in FIELDS],'features':list(SIGNAL_NAMES)},
               'windows':windows.bounds(),'scenario':scenario_view(scenario),
               'ledger':{'booked_units':schedule.used,'free_units':schedule.left,'reserved_units':schedule.protected,
                         'by_region':schedule.by_region,'by_resource':schedule.by_resource,'status_counts':counts},
               'decisions':decisions, 'cohorts':temporal_report(batch.vintage), 'model':model,
               'sample_roster':roster_wire(roster),
               'replay':batch.replay.report(),'holdout_points':baseline_rows(batch), 'drift':shift,
               'intake':{**report.counts(),'isolation_reasons':isolation_counts(report),'rejected':isolated[:100]},
               'features':profile_evidence(batch.profile), 'signal_support':signal_support,
               'coverage':confidence(decisions,batch.replay.points), 'visibility':exposure(report.tickets,batch.vintage,windows),
               'business':tally(decisions)}
    return freeze(report.dataset_hash,batch.fitted.signature,batch.shift.readiness,payload)
