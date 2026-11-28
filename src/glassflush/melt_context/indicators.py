from math import log1p, sqrt


def derive(values: tuple[float, ...]) -> tuple[float, ...]:
    """从换色炉次原始读数生成五个模型轴。"""
    mass, pull, color, cullet, gap, streak = values
    residence = mass / pull
    blend = cullet / 100.0
    chronic = log1p(gap) * (1 + blend)
    discoloration = log1p(color) * sqrt(residence)
    rebound = color * blend / max(2.0, pull)
    persistence = streak / sqrt(pull)
    return residence, discoloration, rebound, chronic, persistence
