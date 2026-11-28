from argparse import ArgumentParser
from dataclasses import asdict
from json import dumps
from pathlib import Path
import sys

from .settings import DEFAULT_BUDGET, SAMPLE_NAME, TITLE
from .change_evidence.contracts import Windows
from .furnace_orders.service import inspect_path, isolation_counts
from .assay_bridge.contracts import Scenario
from .transition_bins.service import history, latest, manifest, publish
from .process import load_path, prepare_batch, preview
from .comparison import inspect_tradeoff
from .sample_roster.contracts import Receipt
from .sample_roster.service import (freeze_roster, plan_roster, publish_roster,
                                    published_payload, roster_input_from_batch)
from .sample_roster.storage import RosterArchive


def parser() -> ArgumentParser:
    cli = ArgumentParser(description=TITLE)
    cli.add_argument('--source',type=Path,default=Path(f'sample_data/{SAMPLE_NAME}'))
    cli.add_argument('--store',type=Path,default=Path('state'))
    commands = cli.add_subparsers(dest='command',required=True)
    commands.add_parser('validate',help='清点可导入和隔离数据')
    for name, help_text in [('preview','生成待办与半开排班窗'),('replay','输出拟合、校准和近窗回放'),
                            ('manifest','输出当前处置 CSV'),('publish','按预览摘要发布')]:
        params = commands.add_parser(name,help=help_text)
        params.add_argument('--budget',type=int,default=DEFAULT_BUDGET)
        params.add_argument('--reserve',type=int,default=0)
        params.add_argument('--region')
        params.add_argument('--start',type=int,default=360)
        params.add_argument('--stop',type=int,default=1005)
        params.add_argument('--asof',type=int,default=126)
        if name=='manifest':
            params.add_argument('--output',type=Path)
        if name=='publish':
            params.add_argument('--expected-revision',type=int,required=True)
            params.add_argument('--id',required=True)
    comparison = commands.add_parser('compare',help='复算两套预算并列明受影响的处置')
    comparison.add_argument('--from-budget',type=int,default=DEFAULT_BUDGET)
    comparison.add_argument('--to-budget',type=int,required=True)
    comparison.add_argument('--reserve',type=int,default=0)
    comparison.add_argument('--region')
    roster = commands.add_parser('roster',help='排当班分层取样单（含具体取样时点）')
    roster.add_argument('--budget',type=int,default=DEFAULT_BUDGET)
    roster.add_argument('--reserve',type=int,default=0)
    roster.add_argument('--region')
    roster.add_argument('--start',type=int,default=360)
    roster.add_argument('--stop',type=int,default=1005)
    roster.add_argument('--asof',type=int,default=126)
    roster.add_argument('--handover',nargs='*',default=[],help='交班时未签样、需保留最晚取样的炉次号')
    roster.add_argument('--publish',action='store_true',help='校验通过后冻结发布取样单')
    roster.add_argument('--expected-revision',type=int,default=0)
    roster_pub = commands.add_parser('roster-publish',help='发布已预览的分层取样单')
    roster_pub.add_argument('--budget',type=int,default=DEFAULT_BUDGET)
    roster_pub.add_argument('--reserve',type=int,default=0)
    roster_pub.add_argument('--region')
    roster_pub.add_argument('--start',type=int,default=360)
    roster_pub.add_argument('--stop',type=int,default=1005)
    roster_pub.add_argument('--asof',type=int,default=126)
    roster_pub.add_argument('--handover',nargs='*',default=[])
    roster_pub.add_argument('--expected-revision',type=int,required=True)
    sign = commands.add_parser('roster-sign',help='对已发布取样单的某个时点签样（只追加）')
    sign.add_argument('--revision',type=int,required=True)
    sign.add_argument('--key',required=True)
    sign.add_argument('--seq',type=int,required=True)
    sign.add_argument('--received-day',type=int,required=True)
    ledger = commands.add_parser('ledger',help='读取已发布版本')
    ledger.add_argument('--latest',action='store_true')
    roster_ledger = commands.add_parser('roster-ledger',help='读取已发布分层取样单')
    roster_ledger.add_argument('--revision',type=int)
    return cli


def as_json(value) -> str:
    return dumps(value,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)


def run(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command=='validate':
            source = inspect_path(args.source)
            print(as_json({**source.counts(),'reasons':isolation_counts(source),'sha256':source.dataset_hash}))
            return 0
        if args.command=='ledger':
            print(as_json(latest(args.store) if args.latest else history(args.store)))
            return 0
        if args.command=='roster-ledger':
            archive = RosterArchive(args.store)
            if args.revision is None:
                print(as_json({'items':archive.history()}))
            else:
                print(as_json({'revision':args.revision,'result':published_payload(args.store,args.revision),
                               'receipts':[asdict(r) for r in archive.receipts(args.revision)]}))
            return 0
        if args.command=='roster-sign':
            archive = RosterArchive(args.store)
            payload = published_payload(args.store,args.revision)
            if payload is None:
                raise ValueError('找不到已发布取样单')
            order = next((item for item in payload['orders'] if item['key']==args.key),None)
            if order is None:
                raise ValueError('该炉次不在已发布取样单内')
            point = next((p for p in order['points'] if p['seq']==args.seq),None)
            if point is None:
                raise ValueError('该序号取样点不在已发布时点内，禁止改点或补点')
            archive.sign(args.revision,Receipt(args.key,args.seq,point['at'],args.received_day))
            print(as_json({'revision':args.revision,'key':args.key,'seq':args.seq,
                           'at':point['at'],'received_day':args.received_day}))
            return 0
        if args.command in ('roster','roster-publish'):
            batch = prepare_batch(load_path(args.source),Windows(asof=args.asof))
            scenario = Scenario(args.budget,args.reserve,args.region,args.start,args.stop)
            roster = plan_roster(batch.fitted.estimator,batch.report.dataset_hash,batch.fitted.signature,
                                 scenario,roster_input_from_batch(batch),
                                 handover_keys=frozenset(args.handover))
            identifier,payload = freeze_roster(roster)
            if args.command=='roster' and not args.publish:
                print(as_json({'id':identifier,'plan':payload}))
                return 0
            result = publish_roster(args.store,roster,args.expected_revision)
            print(as_json(result))
            return 0
        if args.command=='compare':
            original = Scenario(args.from_budget,args.reserve,args.region)
            proposed = Scenario(args.to_budget,args.reserve,args.region)
            print(as_json(inspect_tradeoff(load_path(args.source),original,proposed)))
            return 0
        scenario = Scenario(args.budget,args.reserve,args.region,args.start,args.stop)
        result = preview(load_path(args.source),scenario,Windows(asof=args.asof))
        if args.command=='publish':
            if args.id!=result.identifier:
                raise ValueError('预览摘要与待发布参数不一致')
            print(as_json(publish(args.store,result,args.expected_revision)))
        elif args.command=='manifest':
            text = manifest(result.payload)
            if args.output is None:
                print(text,end='')
            else:
                args.output.write_text('\ufeff'+text,encoding='utf-8')
        elif args.command=='replay':
            body = result.payload
            print(as_json({key:body[key] for key in ('cohorts','model','replay','holdout_points','drift')}))
        else:
            print(as_json({'id':result.identifier,'plan':result.payload}))
    except (ValueError,OSError) as error:
        print(str(error),file=sys.stderr)
        return 2
    return 0


if __name__=='__main__':
    raise SystemExit(run())
