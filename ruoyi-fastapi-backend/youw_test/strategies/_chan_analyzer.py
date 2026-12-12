"""缠论信号分析器（供 ML 增强缠论策略使用）。

从原始日线 DataFrame 提取缠论结构：K线包含关系合并、顶底分型、笔、中枢，
并输出确认过的三买/三卖信号。

每个信号带 confirm_index / confirm_date，表示该信号在当前数据下首次可确认
的位置（回抽笔端点确认后首次收盘突破确认阈值的那根 bar），只使用截至该 bar
的数据，保证回测与实时使用时不引入未来数据。

说明：需求附件 chan_analyzer.py 不可得，本模块按标准缠论定义实现核心结构：
- K线合并：处理包含关系，方向继承前一根合并K线的趋势（向上取高高、向下取低低）。
- 分型：合并后连续三根K线的顶分型/底分型。
- 笔：相邻异类分型连线，顶底之间至少间隔 MIN_BI_SPAN 根合并K线（即一笔
  至少 5 根合并K线），同类分型连续出现时保留更极端的一个。
- 中枢：连续三笔的重叠区间 ZG=min(笔高), ZD=max(笔低)，之后整体落在
  [ZD, ZG] 内的笔延伸中枢。
- 三买：向上离开中枢后，回抽笔低点不跌破 ZG（可通过 buy_tolerance 放宽为
  不跌破 ZG×(1-容忍度)，即"类三买"）；三卖：向下离开中枢后，
  回抽笔高点不升破 ZD。
"""

from dataclasses import dataclass

import pandas as pd

# 顶底分型之间至少间隔的合并K线数（一笔含两端至少 5 根合并K线）
MIN_BI_SPAN = 4

BUY_SIGNAL = "b3_buy"
SELL_SIGNAL = "b3_sell"


@dataclass
class _MergedBar:
    high: float
    low: float
    start_idx: int
    end_idx: int


@dataclass
class Fractal:
    kind: str  # 'top' / 'bottom'
    price: float
    merged_idx: int
    raw_start: int
    raw_end: int


@dataclass
class Bi:
    start: Fractal
    end: Fractal
    direction: str  # 'up' / 'down'

    @property
    def low(self) -> float:
        return min(self.start.price, self.end.price)

    @property
    def high(self) -> float:
        return max(self.start.price, self.end.price)

    @property
    def raw_bars(self) -> int:
        return self.end.raw_end - self.start.raw_start + 1


@dataclass
class ChanSignal:
    kind: str  # BUY_SIGNAL / SELL_SIGNAL
    confirm_index: int
    confirm_date: pd.Timestamp
    zg: float
    zd: float
    bi_count: int
    pivot_raw_start: int  # 中枢覆盖的原始起始 bar（含第一笔起点）
    pivot_raw_end: int  # 中枢覆盖的原始结束 bar（含最后一笔终点）
    leave: Bi
    pullback: Bi


def merge_klines(frame: pd.DataFrame) -> list[_MergedBar]:
    """按包含关系合并K线，返回合并后的K线序列。"""
    bars: list[_MergedBar] = []
    direction = 1
    highs = frame["high"].tolist()
    lows = frame["low"].tolist()
    for i in range(len(frame)):
        h, l = float(highs[i]), float(lows[i])
        if bars:
            last = bars[-1]
            included = (h >= last.high and l <= last.low) or (
                h <= last.high and l >= last.low
            )
            if included:
                if direction == 1:  # 向上合并取高高
                    last.high = max(last.high, h)
                    last.low = max(last.low, l)
                else:  # 向下合并取低低
                    last.high = min(last.high, h)
                    last.low = min(last.low, l)
                last.end_idx = i
                continue
            direction = 1 if h > last.high else -1
        bars.append(_MergedBar(h, l, i, i))
    return bars


def find_fractals(bars: list[_MergedBar]) -> list[Fractal]:
    """在合并K线上找顶/底分型。"""
    fractals: list[Fractal] = []
    for j in range(1, len(bars) - 1):
        prev, cur, nxt = bars[j - 1], bars[j], bars[j + 1]
        if cur.high > prev.high and cur.high > nxt.high:
            fractals.append(Fractal("top", cur.high, j, cur.start_idx, cur.end_idx))
        if cur.low < prev.low and cur.low < nxt.low:
            fractals.append(Fractal("bottom", cur.low, j, cur.start_idx, cur.end_idx))
    return fractals


def build_bis(fractals: list[Fractal]) -> list[Bi]:
    """将分型连成笔：异类分型间隔不足 MIN_BI_SPAN 时忽略，同类取更极端值。"""
    points: list[Fractal] = []
    for f in fractals:
        if not points:
            points.append(f)
            continue
        last = points[-1]
        if f.kind == last.kind:
            if (f.kind == "top" and f.price > last.price) or (
                f.kind == "bottom" and f.price < last.price
            ):
                points[-1] = f
        elif f.merged_idx - last.merged_idx >= MIN_BI_SPAN:
            points.append(f)
    return [
        Bi(points[k], points[k + 1], "up" if points[k + 1].kind == "top" else "down")
        for k in range(len(points) - 1)
    ]


def _confirm_index(frame: pd.DataFrame, bars: list[_MergedBar], pull: Bi, kind: str):
    """回抽笔端点确认后的首根有效 bar 索引；找不到返回 None。

    三买：收盘突破回抽底分型合并K线的最高价；三卖：收盘跌破回抽顶分型合并K线的最低价。
    """
    end_fractal = pull.end
    merged_bar = bars[end_fractal.merged_idx]
    threshold = merged_bar.high if kind == BUY_SIGNAL else merged_bar.low
    closes = frame["close"].tolist()
    for t in range(end_fractal.raw_end + 1, len(frame)):
        c = float(closes[t])
        if kind == BUY_SIGNAL and c > threshold:
            return t
        if kind == SELL_SIGNAL and c < threshold:
            return t
    return None


def find_signals(frame: pd.DataFrame, buy_tolerance: float = 0.0) -> list[ChanSignal]:
    """在日线 DataFrame 上检测已确认的三买/三卖信号。

    buy_tolerance: 三买回抽容忍度。严格缠论要求回抽笔低点不跌破中枢上沿 ZG，
    但该条件在真实行情中触发极少；设为 0.05 表示回抽低点只需站在 ZG 的 95%
    之上（允许跌破 ZG 至多 5%），即"类三买"。三卖不做放宽。
    """
    if frame is None or len(frame) < 20:
        return []
    bars = merge_klines(frame)
    bis = build_bis(find_fractals(bars))
    signals: list[ChanSignal] = []
    i = 0
    while i + 2 < len(bis):
        trio = bis[i : i + 3]
        zg = min(b.high for b in trio)
        zd = max(b.low for b in trio)
        if zd >= zg:
            i += 1
            continue
        end = i + 2
        # 整体落在 [zd, zg] 内的笔延伸中枢
        while end + 1 < len(bis) and bis[end + 1].low >= zd and bis[end + 1].high <= zg:
            end += 1
        leave_idx = end + 1
        pull_idx = end + 2
        if pull_idx < len(bis):
            leave, pull = bis[leave_idx], bis[pull_idx]
            kind = None
            if (
                leave.direction == "up"
                and pull.direction == "down"
                and pull.low > zg * (1 - buy_tolerance)
            ):
                kind = BUY_SIGNAL
            elif (
                leave.direction == "down"
                and pull.direction == "up"
                and pull.high < zd
            ):
                kind = SELL_SIGNAL
            if kind is not None:
                t = _confirm_index(frame, bars, pull, kind)
                if t is not None:
                    signals.append(
                        ChanSignal(
                            kind=kind,
                            confirm_index=t,
                            confirm_date=frame.index[t],
                            zg=zg,
                            zd=zd,
                            bi_count=end - i + 1,
                            pivot_raw_start=bis[i].start.raw_start,
                            pivot_raw_end=bis[end].end.raw_end,
                            leave=leave,
                            pullback=pull,
                        )
                    )
            i = pull_idx
            continue
        i = end + 1
    return signals
