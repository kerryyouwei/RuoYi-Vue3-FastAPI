"""谐波交易量化策略。

算法来自《熊猫交易学社-谐波交易法》配套扫描器：先按课程口径识别 XABCD 形态与 PRZ，
再要求 PRZ 内出现吞没/锤子反转 K 线后才入场。为适配股票回测，这里只做多；
看跌谐波信号仅作为已有持仓的离场提示。所有枢轴都在确认窗口结束后才参与识别，
避免整段数据预计算带来的未来函数。
"""

from __future__ import annotations

import itertools
import math
import random
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import backtrader as bt

from .base import BaseStrategy

if TYPE_CHECKING:
    from collections.abc import Iterable

DISPLAY_NAME = '谐波交易量化'
CATEGORY = 'pattern'
DESCRIPTION = 'XABCD谐波形态 + PRZ反转K确认，A股仅做多并按谐波风控离场。'
IS_PORTFOLIO = False


@dataclass(frozen=True)
class HarmonicBar:
    t: str
    o: float
    h: float
    low: float
    c: float


@dataclass(frozen=True)
class HarmonicPivot:
    i: int
    price: float
    typ: str


@dataclass(frozen=True)
class HarmonicSetup:
    """通过比率筛选的形态实例，全部归一化为看涨方向。"""

    name: str
    prz_top: float
    prz_bottom: float
    bottom_line: float
    stop_x: float
    stop_harmonic: float
    anchor: float
    t1_ratio: float
    t2_ratio: float
    p0_index: int

    def targets(self, d: float) -> tuple[float, float]:
        return (
            d + self.t1_ratio * (self.anchor - d),
            d + self.t2_ratio * (self.anchor - d),
        )


def mirror_bars(bars: list[HarmonicBar]) -> list[HarmonicBar]:
    """价格镜像后复用看涨逻辑识别看跌形态。"""
    return [HarmonicBar(bar.t, -bar.o, -bar.low, -bar.h, -bar.c) for bar in bars]


def make_demo() -> list[HarmonicBar]:
    """附件扫描器内置的看涨加特利合成数据，用于回归测试。"""

    rng = random.Random(42)
    keys = [
        (0, 100.0),
        (8, 100.0),
        (20, 120.0),
        (30, 107.64),
        (38, 113.82),
        (55, 104.0),
        (75, 118.0),
    ]
    bars: list[HarmonicBar] = []
    for (i0, p0), (i1, p1) in itertools.pairwise(keys):
        n = i1 - i0
        for j in range(n):
            price = p0 + (p1 - p0) * j / max(n - 1, 1)
            noise = rng.uniform(-0.25, 0.25)
            o = price + noise * 0.3
            c = price - noise * 0.3
            h = max(o, c) + abs(noise) + 0.05
            low = min(o, c) - abs(noise) - 0.05
            bars.append(HarmonicBar(str(i0 + j), o, h, low, c))

    bars[55] = HarmonicBar('55', 105.5, 106.0, 103.5, 105.9)
    return bars


def raw_pivots(bars: list[HarmonicBar], k: int) -> list[HarmonicPivot]:
    """返回未去重的分形枢轴；第 i 个枢轴在 i+k 根后确认。"""
    pivots: list[HarmonicPivot] = []
    for i in range(k, len(bars) - k):
        window = range(i - k, i + k + 1)
        if all(bars[j].h <= bars[i].h for j in window if j != i):
            pivots.append(HarmonicPivot(i, bars[i].h, 'H'))
        if all(bars[j].low >= bars[i].low for j in window if j != i):
            pivots.append(HarmonicPivot(i, bars[i].low, 'L'))
    pivots.sort(key=lambda pivot: pivot.i)
    return pivots


def adx_series(bars: list[HarmonicBar], period: int = 14) -> list[float | None]:
    """Wilder ADX，前 period*2-1 根无效值返回 None。"""
    n = len(bars)
    tr = [0.0]
    pdm = [0.0]
    ndm = [0.0]
    for i in range(1, n):
        high, low, prev_close = bars[i].h, bars[i].low, bars[i - 1].c
        tr.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
        up = high - bars[i - 1].h
        down = bars[i - 1].low - low
        pdm.append(up if up > down and up > 0 else 0.0)
        ndm.append(down if down > up and down > 0 else 0.0)

    if n <= period:
        return [None] * n
    smooth_tr = sum(tr[1 : period + 1])
    smooth_pdm = sum(pdm[1 : period + 1])
    smooth_ndm = sum(ndm[1 : period + 1])
    dx: list[float | None] = [None] * n
    for i in range(period, n):
        if i > period:
            smooth_tr = smooth_tr - smooth_tr / period + tr[i]
            smooth_pdm = smooth_pdm - smooth_pdm / period + pdm[i]
            smooth_ndm = smooth_ndm - smooth_ndm / period + ndm[i]
        if smooth_tr == 0:
            continue
        pdi = 100.0 * smooth_pdm / smooth_tr
        ndi = 100.0 * smooth_ndm / smooth_tr
        denominator = pdi + ndi
        dx[i] = 100.0 * abs(pdi - ndi) / denominator if denominator else 0.0

    adx: list[float | None] = [None] * n
    start = min(period * 2 - 1, n - 1)
    values = [value for value in dx[period : start + 1] if value is not None]
    if not values:
        return adx
    adx[start] = sum(values) / len(values)
    for i in range(start + 1, n):
        prev = adx[i - 1]
        if prev is None or dx[i] is None:
            continue
        adx[i] = (prev * (period - 1) + float(dx[i])) / period
    return adx


def bull_signal(prev: HarmonicBar, cur: HarmonicBar) -> str | None:
    """PRZ 内的反转确认 K：阳包阴或锤子线。"""
    body = cur.c - cur.o
    bar_range = cur.h - cur.low
    if bar_range <= 0:
        return None
    if body > 0 and prev.c < prev.o and cur.c >= prev.o and cur.o <= prev.c:
        return 'bull_engulf'
    lower = min(cur.o, cur.c) - cur.low
    upper = cur.h - max(cur.o, cur.c)
    if (
        lower >= 2 * max(body, bar_range * 0.05)
        and upper <= max(body, bar_range * 0.1)
        and cur.c >= cur.low + 0.6 * bar_range
    ):
        return 'hammer'
    return None


_MIN_PATTERN_PIVOTS = 3
_MIN_FIVE_POINT_PIVOTS = 4
_MIN_OTHER_FIVE_PIVOTS = 5
_FIVE_ZERO_DEPTH_SPLIT = 0.5
_LOT_SIZE = 100
_FIBS = [1.13, 1.272, 1.414, 1.618, 1.902, 2.0, 2.24, 2.618]


def nearest_bc_ext(c: float, b: float, base: float) -> float:
    """取距基准线最近的 BC 扩展位。"""
    best = None
    best_distance = None
    for ratio in _FIBS:
        level = c - (ratio - 1.0) * (c - b)
        distance = abs(level - base)
        if best_distance is None or distance < best_distance:
            best, best_distance = level, distance
    return float(best)


def in_range(value: float, low: float, high: float, tol: float = 0.0) -> bool:
    return low - tol <= value <= high + tol


def check_gartley(pivots: list[HarmonicPivot], d: float, tol: float = 0.0) -> HarmonicSetup | None:
    x, a, b, c = [pivot.price for pivot in pivots]
    xa = a - x
    if xa <= 0:
        return None
    if not in_range((a - b) / xa, 0.5, 0.786, tol):
        return None
    if not in_range((c - b) / (a - b), 0.382, 0.886, tol) or c >= a:
        return None
    if d < x:
        return None
    base786 = a - 0.786 * xa
    base886 = a - 0.886 * xa
    leg2 = c - (a - b)
    if leg2 > base786:
        top, bottom = leg2, base786
    else:
        top, bottom = base786, base886
    return HarmonicSetup('Gartley', top, bottom, base886, x, a - 1.13 * xa, a, 0.382, 0.618, pivots[0].i)


def check_bat(pivots: list[HarmonicPivot], d: float, tol: float = 0.0) -> HarmonicSetup | None:
    x, a, b, c = [pivot.price for pivot in pivots]
    xa = a - x
    if xa <= 0:
        return None
    if not in_range((a - b) / xa, 0.382, 0.618, tol):
        return None
    if not in_range((c - b) / (a - b), 0.382, 0.886, tol) or c >= a:
        return None
    base886 = a - 0.886 * xa
    base113 = a - 1.13 * xa
    bc_level = c - 0.618 * (c - b)
    tops: list[float] = []
    if bc_level >= base886:
        tops.append(max(base886, nearest_bc_ext(c, b, base886)))
    tops.append(max(base113, nearest_bc_ext(c, b, base113)))
    return HarmonicSetup('Bat', max(tops), base113, base113, x, a - 1.272 * xa, a, 0.382, 0.618, pivots[0].i)


def check_butterfly(pivots: list[HarmonicPivot], d: float, tol: float = 0.0) -> HarmonicSetup | None:
    x, a, b, c = [pivot.price for pivot in pivots]
    xa = a - x
    if xa <= 0:
        return None
    if not in_range((a - b) / xa, 0.786, 0.886, tol):
        return None
    if not in_range((c - b) / (a - b), 0.382, 0.886, tol) or c >= a:
        return None
    base1272 = a - 1.272 * xa
    base1414 = a - 1.414 * xa
    bc_level = c - 0.618 * (c - b)
    tops: list[float] = []
    if bc_level >= base1272:
        tops.extend([max(base1272, nearest_bc_ext(c, b, base1272)), base1414])
    elif bc_level >= base1414:
        tops.append(base1414)
    else:
        return None
    return HarmonicSetup(
        'Butterfly',
        max(tops),
        base1272,
        a - 1.618 * xa,
        x,
        a - 1.618 * xa,
        a,
        0.382,
        0.618,
        pivots[0].i,
    )


def check_crab(pivots: list[HarmonicPivot], d: float, tol: float = 0.0) -> HarmonicSetup | None:
    x, a, b, c = [pivot.price for pivot in pivots]
    xa = a - x
    if xa <= 0:
        return None
    b_ratio = (a - b) / xa
    name = 'DeepCrab' if b_ratio >= 0.886 - tol else 'Crab'
    if b_ratio < 0.382 - tol or not in_range(b_ratio, 0.382, 1.0 - 1e-9, tol):
        return None
    if not in_range((c - b) / (a - b), 0.382, 0.886, tol) or c >= a:
        return None
    base1618 = a - 1.618 * xa
    base1902 = a - 1.902 * xa
    bc_level = c - 1.24 * (c - b)
    tops: list[float] = []
    if bc_level >= base1618:
        tops.extend([max(base1618, nearest_bc_ext(c, b, base1618)), base1902])
    elif bc_level >= base1902:
        tops.append(base1902)
    else:
        return None
    return HarmonicSetup(name, max(tops), base1902, base1902, x, a - 2.24 * xa, a, 0.382, 0.618, pivots[0].i)


def check_shark(pivots: list[HarmonicPivot], d: float, tol: float = 0.0) -> HarmonicSetup | None:
    x, a, b, c = [pivot.price for pivot in pivots]
    xa = a - x
    if xa <= 0:
        return None
    if not 0.0 < (a - b) / xa < 1.0:
        return None
    k = (c - a) / (a - b) if a > b else None
    if k is None or not in_range(k, 1.13, 1.618, tol):
        return None
    if d >= x:
        return None
    xc = c - x
    bottom_line = c - 1.272 * xc
    if d < bottom_line:
        return None
    d_extension = (c - d) / (c - b) if c > b else None
    if d_extension is None or not in_range(d_extension, 1.618, 2.24, tol):
        return None
    bottom = c - 1.13 * xc
    return HarmonicSetup('Shark', x, bottom, bottom_line, x, bottom_line, c, 0.5, 0.886, pivots[0].i)


def check_cypher(pivots: list[HarmonicPivot], d: float, tol: float = 0.0) -> HarmonicSetup | None:
    x, a, b, c = [pivot.price for pivot in pivots]
    xa = a - x
    if xa <= 0:
        return None
    if not in_range((a - b) / xa, 0.382, 0.618, tol):
        return None
    if not in_range((c - x) / xa, 1.272, 1.414, tol):
        return None
    if d <= x:
        return None
    base786 = c - 0.786 * (c - x)
    top = max(base786, nearest_bc_ext(c, b, base786))
    return HarmonicSetup('Cypher', top, base786, x, x, x, c, 0.382, 0.618, pivots[0].i)


def check_abcd(
    pivots: list[HarmonicPivot],
    d: float,
    tol: float = 0.0,
    abcd_stop: float = 0.13,
) -> HarmonicSetup | None:
    a, b, c = [pivot.price for pivot in pivots]
    ab = a - b
    if ab <= 0:
        return None
    if not in_range((c - b) / ab, 0.382, 0.886, tol) or c >= a:
        return None
    leg2 = c - ab
    top = max(leg2, nearest_bc_ext(c, b, leg2))
    bottom_line = leg2 - abcd_stop * (a - leg2)
    if d < bottom_line:
        return None
    bottom = min(leg2, nearest_bc_ext(c, b, leg2))
    return HarmonicSetup(
        'ABCD',
        top,
        bottom,
        bottom_line,
        d - abcd_stop * (a - d),
        d - abcd_stop * (a - d),
        a,
        0.382,
        0.618,
        pivots[0].i,
    )


def check_5_0(pivots: list[HarmonicPivot], d: float, tol: float = 0.0) -> HarmonicSetup | None:
    o, x, a, b, c = [pivot.price for pivot in pivots]
    if not x < a < o:
        return None
    if not in_range((x - b) / (a - x), 1.13, 1.618, tol):
        return None
    if not in_range((c - b) / (a - b), 1.618, 2.24, tol):
        return None
    depth = (a - b) / (c - b)
    if not in_range(depth, 0.382, 0.618):
        return None
    projection = c - (a - b)
    level05 = c - 0.5 * (c - b)
    top, bottom = max(projection, level05), min(projection, level05)
    stop = c - (0.786 if depth > _FIVE_ZERO_DEPTH_SPLIT else 0.618) * (c - b)
    return HarmonicSetup('5-0', top, bottom, stop, stop, stop, c, 0.382, 0.618, pivots[0].i)


def check_three_drives(pivots: list[HarmonicPivot], d: float, tol: float = 0.0) -> HarmonicSetup | None:
    start, low1, rally1, low2, rally2 = [pivot.price for pivot in pivots]
    drive1 = start - low1
    if drive1 <= 0:
        return None
    retract1 = (rally1 - low1) / drive1
    extension1 = (low1 - low2) / drive1
    retract2 = (rally2 - low2) / (rally1 - low2)
    if not (
        in_range(retract1, 0.618, 0.786, tol)
        and in_range(extension1, 1.27, 1.618, tol)
        and rally1 > low2
        and in_range(retract2, 0.618, 0.786, tol)
    ):
        return None
    leg = rally1 - low2
    top, bottom = low2 - 1.27 * leg, low2 - 1.618 * leg
    if d > top or d < bottom:
        return None
    return HarmonicSetup('3Drives', top, bottom, bottom, bottom, bottom, start, 0.5, 1.0, pivots[0].i)


@dataclass
class _PatternContext:
    """一次候选形态评估所需的扫描上下文。"""

    bars: list[HarmonicBar]
    instances: dict[tuple[str, int, str], dict[str, Any]]
    signals: list[dict[str, Any]]
    d_index: int
    d_price: float
    current_index: int
    confirm_bars: int
    stop_mode: str
    max_entries: int
    side: str


_FIVE_POINT_CHECKS = [
    check_gartley,
    check_bat,
    check_butterfly,
    check_crab,
    check_shark,
    check_cypher,
]


def _try_pattern(setup: HarmonicSetup | None, context: _PatternContext, tol: float, abcd_stop: float) -> None:
    """评估单个候选形态，并将满足 PRZ 反转确认的信号加入结果。"""
    if setup is None:
        return
    key = (setup.name, setup.p0_index, context.side)
    state = context.instances.setdefault(key, {'entries': 0, 'best_d': math.inf, 'dead': False})
    if state['dead'] or context.d_price < setup.bottom_line:
        state['dead'] = True
        return
    if context.d_price > setup.prz_top:
        return
    if state['entries'] >= context.max_entries:
        return
    if state['entries'] == 1 and context.d_price >= state['best_d']:
        return
    bars = context.bars
    for bar_index in range(
        max(context.d_index, context.current_index - context.confirm_bars), context.current_index + 1
    ):
        if bars[bar_index].low > setup.prz_top or bar_index == 0:
            continue
        reversal = bull_signal(bars[bar_index - 1], bars[bar_index])
        if reversal is None:
            continue
        entry = bars[bar_index].c
        stop = setup.stop_x if context.stop_mode == 'x' else setup.stop_harmonic
        if entry <= stop:
            continue
        target1, target2 = setup.targets(context.d_price)
        if target1 <= entry:
            continue
        state['entries'] += 1
        state['best_d'] = min(state['best_d'], context.d_price)
        context.signals.append(
            {
                'time': bars[bar_index].t,
                'pattern': setup.name,
                'side': context.side,
                'signal': reversal,
                'entry': round(entry, 6),
                'stop': round(stop, 6),
                't1': round(target1, 6),
                't2': round(target2, 6),
                'prz_top': round(setup.prz_top, 6),
                'prz_bottom': round(setup.prz_bottom, 6),
                'd': round(context.d_price, 6),
                'bottom_line': round(setup.bottom_line, 6),
            }
        )
        break


def _evaluate_patterns(
    confirmed: list[HarmonicPivot],
    context: _PatternContext,
    tol: float,
    abcd_stop: float,
) -> None:
    """按附件扫描器的固定顺序评估当前可用枢轴。"""
    if len(confirmed) >= _MIN_OTHER_FIVE_PIVOTS:
        five_pivots = confirmed[-5:]
        _try_pattern(check_5_0(five_pivots, context.d_price, tol=tol), context, tol, abcd_stop)
        _try_pattern(check_three_drives(five_pivots, context.d_price, tol=tol), context, tol, abcd_stop)
    if len(confirmed) >= _MIN_FIVE_POINT_PIVOTS:
        four_pivots = confirmed[-4:]
        for check in _FIVE_POINT_CHECKS:
            _try_pattern(check(four_pivots, context.d_price, tol=tol), context, tol, abcd_stop)
    _try_pattern(
        check_abcd(confirmed[-3:], context.d_price, tol=tol, abcd_stop=abcd_stop),
        context,
        tol,
        abcd_stop,
    )


def scan_causal(
    bars: list[HarmonicBar],
    k: int = 3,
    tol: float = 0.0,
    adx_limit: float = 25.0,
    confirm_bars: int = 5,
    stop_mode: str = 'x',
    abcd_stop: float = 0.13,
    adx: Iterable[float | None] | None = None,
    side: str = 'long',
    max_entries_per_setup: int = 2,
) -> list[dict[str, Any]]:
    """按时间推进扫描，只在枢轴确认后参与识别。"""
    if side not in {'long', 'short'}:
        raise ValueError('side must be long or short')
    if max_entries_per_setup < 0:
        raise ValueError('max_entries_per_setup must be non-negative')
    adx_values = list(adx) if adx is not None else adx_series(bars, 14)
    candidate_pivots = raw_pivots(bars, k)
    confirmed: list[HarmonicPivot] = []
    instances: dict[tuple[str, int, str], dict[str, Any]] = {}
    signals: list[dict[str, Any]] = []
    pivot_cursor = 0

    for current_index in range(k, len(bars)):
        while pivot_cursor < len(candidate_pivots) and candidate_pivots[pivot_cursor].i + k <= current_index:
            pivot = candidate_pivots[pivot_cursor]
            if confirmed and confirmed[-1].typ == pivot.typ:
                is_more_extreme = (pivot.typ == 'H' and pivot.price >= confirmed[-1].price) or (
                    pivot.typ == 'L' and pivot.price <= confirmed[-1].price
                )
                if is_more_extreme:
                    confirmed[-1] = pivot
            else:
                confirmed.append(pivot)
            pivot_cursor += 1

        if len(confirmed) < _MIN_PATTERN_PIVOTS or confirmed[-1].typ != 'H':
            continue
        point_c = confirmed[-1]
        d_index, d_price = point_c.i, bars[point_c.i].low
        for bar_index in range(point_c.i, current_index + 1):
            if bars[bar_index].low < d_price:
                d_index, d_price = bar_index, bars[bar_index].low
        if d_index <= point_c.i:
            continue
        current_adx = adx_values[current_index] if current_index < len(adx_values) else None
        if current_adx is not None and current_adx > adx_limit:
            continue
        context = _PatternContext(
            bars=bars,
            instances=instances,
            signals=signals,
            d_index=d_index,
            d_price=d_price,
            current_index=current_index,
            confirm_bars=confirm_bars,
            stop_mode=stop_mode,
            max_entries=max_entries_per_setup,
            side=side,
        )
        _evaluate_patterns(confirmed, context, tol, abcd_stop)
    return signals


def generate_signals(
    bars: list[HarmonicBar],
    k: int = 3,
    tol: float = 0.02,
    adx_limit: float = 25.0,
    adx_period: int = 14,
    confirm_bars: int = 5,
    stop_mode: str = 'x',
    abcd_stop: float = 0.13,
    max_entries_per_setup: int = 2,
    include_short: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """生成看涨入场信号与看跌离场信号；两组内部均保持扫描器顺序。"""
    adx = adx_series(bars, adx_period)
    common = {
        'k': k,
        'tol': tol,
        'adx_limit': adx_limit,
        'confirm_bars': confirm_bars,
        'stop_mode': stop_mode,
        'abcd_stop': abcd_stop,
        'max_entries_per_setup': max_entries_per_setup,
    }
    long_signals = scan_causal(bars, adx=adx, side='long', **common)
    short_signals = scan_causal(mirror_bars(bars), adx=adx, side='short', **common) if include_short else []
    return long_signals, short_signals


def _partial_exit_size(position_size: int, fraction: float) -> int:
    """按 A 股整手计算 T1 卖出数量；不足以拆分时一次卖出。"""
    if position_size <= 0:
        return 0
    if fraction <= 0:
        return 0
    if fraction >= 1:
        return position_size
    size = int(position_size * fraction // _LOT_SIZE * _LOT_SIZE)
    if size <= 0 or position_size - size < _LOT_SIZE:
        return position_size
    return size


class Strategy(BaseStrategy):
    params = (
        ('history_period', 120),
        ('k', 3),
        ('tol', 0.02),
        ('adx_period', 14),
        ('adx_limit', 25.0),
        ('confirm_bars', 5),
        ('stop_mode', 'x'),
        ('abcd_stop', 0.13),
        ('max_entries_per_setup', 2),
        ('t1_fraction', 0.5),
        ('use_short_exit', True),
        ('trade_size', 1000),
        ('all_in', True),
    )

    def __init__(self) -> None:
        super().__init__()
        dates = [bt.num2date(value).date().isoformat() for value in self.data.datetime.array]
        opens = [float(value) for value in self.data.open.array]
        highs = [float(value) for value in self.data.high.array]
        lows = [float(value) for value in self.data.low.array]
        closes = [float(value) for value in self.data.close.array]
        bars = [
            HarmonicBar(date, open_, high, low, close)
            for date, open_, high, low, close in zip(dates, opens, highs, lows, closes, strict=False)
        ]
        self.long_signals, self.short_signals = generate_signals(
            bars,
            k=int(self.p.k),
            tol=float(self.p.tol),
            adx_limit=float(self.p.adx_limit),
            adx_period=int(self.p.adx_period),
            confirm_bars=int(self.p.confirm_bars),
            stop_mode=str(self.p.stop_mode),
            abcd_stop=float(self.p.abcd_stop),
            max_entries_per_setup=int(self.p.max_entries_per_setup),
            include_short=bool(self.p.use_short_exit),
        )
        self.long_signals_by_date: dict[str, list[dict[str, Any]]] = {}
        self.short_signals_by_date: dict[str, list[dict[str, Any]]] = {}
        for signal in self.long_signals:
            self.long_signals_by_date.setdefault(signal['time'], []).append(signal)
        for signal in self.short_signals:
            self.short_signals_by_date.setdefault(signal['time'], []).append(signal)
        self.pending_signal: dict[str, Any] | None = None
        self.active_trade: dict[str, Any] | None = None

    def next(self) -> None:
        current_date = self.data.datetime.date(0).isoformat()
        short_signals = self.short_signals_by_date.get(current_date, [])
        if short_signals and self.position and self.pending_order is None:
            self.close_position(f'看跌谐波{short_signals[0]["pattern"]}离场')
            return

        long_signals = self.long_signals_by_date.get(current_date, [])
        if long_signals:
            signal = long_signals[0]
            self.log(
                f'谐波信号({signal["pattern"]}): signal={signal["signal"]}, '
                f'entry={signal["entry"]:.2f}, stop={signal["stop"]:.2f}, '
                f't1={signal["t1"]:.2f}, t2={signal["t2"]:.2f}, '
                f'prz=[{signal["prz_top"]:.2f}, {signal["prz_bottom"]:.2f}], d={signal["d"]:.2f}'
            )
            if self.pending_order is None and not self.position:
                self._submit_entry(signal)
        self._manage_trade()

    def _submit_entry(self, signal: dict[str, Any]) -> None:
        if self.p.all_in and self._max_buy_size() <= 0:
            self.log('谐波买入信号因可用资金不足跳过')
            return
        self.pending_signal = signal
        self.buy_position(f'谐波{signal["pattern"]}反转')
        if self.pending_order is None:
            self.pending_signal = None

    def notify_order(self, order) -> None:  # noqa: ANN001
        is_entry = self.pending_order is not None and order.ref == self.pending_order.ref
        pending_signal = self.pending_signal
        super().notify_order(order)
        if not is_entry:
            if order.status in [order.Completed, order.Canceled, order.Margin, order.Rejected] and not self.position:
                self.active_trade = None
            return
        if order.status in [order.Canceled, order.Margin, order.Rejected, order.Expired]:
            self.pending_signal = None
            return
        if order.status != order.Completed:
            return
        if not order.isbuy() or pending_signal is None:
            self.pending_signal = None
            return
        filled_size = int(abs(order.executed.size))
        self.active_trade = {
            **pending_signal,
            'filled_price': float(order.executed.price),
            'filled_size': filled_size,
            't1_size': _partial_exit_size(filled_size, float(self.p.t1_fraction)),
            't1_done': False,
        }
        self.pending_signal = None
        self.log(
            f'谐波风控生效: stop={self.active_trade["stop"]:.2f}, '
            f't1={self.active_trade["t1"]:.2f}, t2={self.active_trade["t2"]:.2f}'
        )

    def _manage_trade(self) -> None:
        trade = self.active_trade
        if trade is None or self.pending_order is not None or not self.position:
            return
        high = float(self.data.high[0])
        low = float(self.data.low[0])
        close = float(self.data.close[0])
        if low <= float(trade['stop']):
            self.close_position('谐波止损')
            return
        if close < float(trade['stop']):
            self.close_position('谐波收盘止损')
            return
        if close < float(trade['bottom_line']):
            self.close_position('谐波底线失效')
            return
        if high >= float(trade['t2']):
            self.close_position('谐波T2止盈')
            return
        if high >= float(trade['t1']) and not trade['t1_done'] and trade['t1_size'] > 0:
            self._sell_size(int(trade['t1_size']), '谐波T1止盈')
            trade['t1_done'] = True

    def _sell_size(self, size: int, reason: str) -> None:
        sell_size = min(size, int(self.position.size))
        if sell_size <= 0 or self.pending_order is not None:
            return
        self.signal = '卖出'
        self.signal_reason = reason
        self.log(f'卖出信号({reason}): close={self.data.close[0]:.2f}, 数量={sell_size}')
        self.pending_order = self.sell(size=sell_size)
