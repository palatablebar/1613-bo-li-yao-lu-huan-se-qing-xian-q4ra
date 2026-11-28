from math import ceil

from ..melt_context.contracts import Prepared
from .contracts import Disposition, Draft


def interpret(resolved: Prepared, value: float, uncertainty: float) -> Draft:
    probe = resolved.record

    def block(reason: str) -> Draft:
        return Draft(resolved,Disposition.MANUAL,0,0,1,0,0,reason,'')

    def normal(reason: str) -> Draft:
        return Draft(resolved,Disposition.NORMAL,0,0,1,0,0,reason,'')

    def proposal(qty: int, priority: float, minutes: int, reason: str, resource: str,
                 *, minimum: int | None = None, unit: int = 1) -> Draft:
        return Draft(resolved,Disposition.BOOKED,qty,qty if minimum is None else minimum,
                     unit,priority,minutes,reason,resource)

    mass, pull, gap, cullet, days, streak = resolved.raw
    residence = mass / pull
    if gap >= 36 and probe.window < 70:
        return block('明显换色批次缺稳定取样时段')
    clear_hours = max(value, min(20.0, residence * 0.22))
    if clear_hours < 6.5 and streak <= 4:
        return normal('沿用原清线窗口与过渡料仓')
    samples = max(1, ceil(clear_hours / 4.5))
    if cullet >= 38:
        samples += 1
    return proposal(min(6, samples), gap + streak * 1.7 + clear_hours * 2.8,
                    10 + 7 * min(samples, 6), '按签样确认时长留质检班组与独立过渡料位', '过渡料仓')
