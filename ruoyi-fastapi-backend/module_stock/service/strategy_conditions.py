"""策略条件评估器库：策略公式的执行引擎。

每个评估器接收单只股票的K线DataFrame(按日期升序，含 date/open/high/low/close/volume/turn 列，
high/low/turn 可选，缺失时相关条件返回 False 并在指标中标注)和参数字典，
返回 (是否通过, 指标值字典)。数据不足时返回 False 并在指标中标注。

any_of 组合器比较特殊：引用同公式内排在它之前的条件块结果取OR，
由 evaluate_stock 特判执行；被引用的条件块仅通过组合器参与判定，
不单独计入全局AND。其余评估器均为纯函数。

新增条件类型：在 _CONDITION_DEFS 中注册新的定义与评估函数即可，
策略公式管理页会自动渲染对应的参数表单。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pandas as pd


def _ma(series: pd.Series, window: int) -> pd.Series | None:
    if len(series) < window:
        return None
    return series.rolling(window=window, min_periods=window).mean()


def _required_len(window: int, extra: int = 0) -> int:
    return window + extra


# ============ 各条件评估函数 ============


def _eval_ma_alignment(df: pd.DataFrame, params: dict) -> tuple[bool, dict]:
    """均线多头排列：periods 从短到长，短期均线依次大于长期均线。"""
    periods = [int(p) for p in params.get('periods', [5, 10, 20, 60])]
    periods = sorted(periods)
    max_window = periods[-1]
    if len(df) < max_window:
        return False, {'note': f'数据不足(需{max_window}条)'}
    close = df['close'].astype(float)
    ma_values: dict = {}
    for window in periods:
        ma = _ma(close, window)
        ma_values[window] = float(ma.iloc[-1]) if ma is not None and pd.notna(ma.iloc[-1]) else None
    if any(value is None for value in ma_values.values()):
        return False, {'note': '均线计算失败'}
    passed = all(
        ma_values[periods[i]] > ma_values[periods[i + 1]]
        for i in range(len(periods) - 1)
    )
    metrics = {f'ma{window}': round(value, 4) for window, value in ma_values.items()}
    return passed, metrics


def _eval_ma_rising(df: pd.DataFrame, params: dict) -> tuple[bool, dict]:
    """均线向上：各周期均线最新值高于昨日值。"""
    periods = [int(p) for p in params.get('periods', [5, 10, 20])]
    if len(df) < max(periods) + 1:
        return False, {'note': f'数据不足(需{max(periods) + 1}条)'}
    close = df['close'].astype(float)
    metrics = {}
    passed = True
    for window in sorted(periods):
        ma = _ma(close, window)
        if ma is None or pd.isna(ma.iloc[-1]) or pd.isna(ma.iloc[-2]):
            passed = False
            metrics[f'ma{window}_delta'] = None
            continue
        delta = float(ma.iloc[-1]) - float(ma.iloc[-2])
        metrics[f'ma{window}_delta'] = round(delta, 4)
        if delta <= 0:
            passed = False
    return passed, metrics


def _eval_spread_cross(df: pd.DataFrame, params: dict) -> tuple[bool, dict]:
    """间距值上穿：快慢均线间距百分比昨日<=阈值且今日>阈值(刚发散)。"""
    fast = int(params.get('fast', 5))
    slow = int(params.get('slow', 20))
    threshold = float(params.get('threshold', 1.5))
    if len(df) < slow + 1:
        return False, {'note': f'数据不足(需{slow + 1}条)'}
    close = df['close'].astype(float)
    ma_fast = _ma(close, fast)
    ma_slow = _ma(close, slow)
    if ma_slow is None or pd.isna(ma_slow.iloc[-1]) or pd.isna(ma_slow.iloc[-2]):
        return False, {'note': '均线计算失败'}
    if pd.isna(ma_fast.iloc[-1]) or pd.isna(ma_fast.iloc[-2]):
        return False, {'note': '均线计算失败'}

    def _gap(index: int) -> float:
        slow_value = float(ma_slow.iloc[index])
        if slow_value == 0:
            return 0.0
        return (float(ma_fast.iloc[index]) - slow_value) / slow_value * 100

    gap_now = _gap(-1)
    gap_prev = _gap(-2)
    passed = gap_prev <= threshold < gap_now
    metrics = {
        'spread_value': round(gap_now, 4),
        'spread_prev': round(gap_prev, 4),
        'threshold': threshold,
    }
    return passed, metrics


def _eval_price_position(df: pd.DataFrame, params: dict) -> tuple[bool, dict]:
    """位置安全：收盘价相对指定均线的比值不超过上限。"""
    window = int(params.get('ma', 60))
    max_ratio = float(params.get('max_ratio', 1.10))
    if len(df) < window:
        return False, {'note': f'数据不足(需{window}条)'}
    close = df['close'].astype(float)
    ma = _ma(close, window)
    if ma is None or pd.isna(ma.iloc[-1]) or float(ma.iloc[-1]) == 0:
        return False, {'note': '均线计算失败'}
    ratio = float(close.iloc[-1]) / float(ma.iloc[-1])
    metrics = {f'close_ma{window}_ratio': round(ratio, 4)}
    return ratio < max_ratio, metrics


def _eval_drawdown_limit(df: pd.DataFrame, params: dict) -> tuple[bool, dict]:
    """回撤上限：收盘价相对近window日最高收盘的回撤不超过上限；>=100视为关闭。"""
    window = int(params.get('window', 60))
    max_drawdown_pct = float(params.get('max_drawdown_pct', 15))
    if max_drawdown_pct >= 100:
        return True, {'drawdown_value': 0.0, 'note': '回撤过滤已关闭'}
    if len(df) < window:
        return False, {'note': f'数据不足(需{window}条)'}
    close = df['close'].astype(float)
    highest = float(close.iloc[-window:].max())
    if highest <= 0:
        return False, {'note': '价格数据异常'}
    drawdown = (highest - float(close.iloc[-1])) / highest * 100
    metrics = {'drawdown_value': round(drawdown, 4)}
    return drawdown <= max_drawdown_pct, metrics


def _eval_volume_ratio_range(df: pd.DataFrame, params: dict) -> tuple[bool, dict]:
    """温和放量：当日量相对基准均量(可选排除当日)处于[下限,上限]区间。"""
    ma_window = int(params.get('ma_window', 5))
    low = float(params.get('low', 1.2))
    high = float(params.get('high', 2.5))
    exclude_today = bool(params.get('exclude_today', True))
    min_len = ma_window + 1 if exclude_today else ma_window
    if len(df) < min_len:
        return False, {'note': f'数据不足(需{min_len}条)'}
    volume = df['volume'].astype(float)
    today_volume = float(volume.iloc[-1])
    if pd.isna(today_volume):
        return False, {'note': '成交量数据缺失'}
    base = volume.iloc[-ma_window - 1:-1] if exclude_today else volume.iloc[-ma_window:]
    if base.isna().any():
        return False, {'note': '成交量数据缺失'}
    base_avg = float(base.mean())
    if base_avg <= 0:
        return False, {'note': '基准均量异常'}
    ratio = today_volume / base_avg
    metrics = {'vol_ratio': round(ratio, 4)}
    return low < ratio < high, metrics


def _eval_bullish_candle(df: pd.DataFrame, params: dict) -> tuple[bool, dict]:
    """收阳：收盘价高于开盘价；缺少open数据时视为不通过。"""
    if 'open' not in df.columns:
        return False, {'note': '开盘价数据缺失'}
    if len(df) < 1:
        return False, {'note': '数据不足'}
    close = df['close'].astype(float)
    open_series = df['open'].astype(float)
    today_open = open_series.iloc[-1]
    today_close = close.iloc[-1]
    metrics = {'open': round(float(today_open), 4), 'close': round(float(today_close), 4)}
    return float(today_close) > float(today_open), metrics


# 回踩共振所需最少K线数量(覆盖EMA13平滑预热)
_PULLBACK_MIN_ROWS = 30


def _ema(series: pd.Series, span: int) -> pd.Series:
    """EMA(与通达信EMA等价：alpha=2/(span+1) 的递推平滑)。"""
    return series.ewm(span=span, adjust=False).mean()


def _eval_momentum_flip(df: pd.DataFrame, params: dict) -> tuple[bool, dict]:
    """动量翻多：EMA(span)日变化率由负转正(动量线上穿0轴)。"""
    span = int(params.get('span', 14))
    if len(df) < span + 3:
        return False, {'note': f'数据不足(需{span + 3}条)'}
    close = df['close'].astype(float)
    ema = _ema(close, span)
    ema_prev2 = float(ema.iloc[-3])
    ema_prev = float(ema.iloc[-2])
    ema_now = float(ema.iloc[-1])
    if ema_prev2 <= 0 or ema_prev <= 0 or ema_now <= 0:
        return False, {'note': 'EMA数据异常'}
    roc_prev = (ema_prev - ema_prev2) / ema_prev2 * 100
    roc_now = (ema_now - ema_prev) / ema_prev * 100
    metrics = {'momentum': round(roc_now, 4), 'momentum_prev': round(roc_prev, 4), 'ema_span': span}
    return roc_prev < 0 and roc_now > 0, metrics


def _eval_surge_breakout(df: pd.DataFrame, params: dict) -> tuple[bool, dict]:
    """强势突破：当日涨幅达阈值且收盘价不低于前window日最高价(REF(HHV(H,window),1))。"""
    rise_pct = float(params.get('rise_pct', 9.5))
    window = int(params.get('window', 7))
    if len(df) < window + 1:
        return False, {'note': f'数据不足(需{window + 1}条)'}
    if 'high' not in df.columns:
        return False, {'note': '最高价数据缺失'}
    close = df['close'].astype(float)
    high = df['high'].astype(float)
    prev_close = float(close.iloc[-2])
    today_close = float(close.iloc[-1])
    prev_high = float(high.iloc[-window - 1:-1].max())
    if prev_close <= 0 or pd.isna(today_close) or pd.isna(prev_high) or prev_high <= 0:
        return False, {'note': '价格数据异常'}
    rise = (today_close - prev_close) / prev_close * 100
    metrics = {
        'rise_pct_value': round(rise, 4),
        'prev_high_window': round(prev_high, 4),
        'window': window,
    }
    return rise >= rise_pct and today_close >= prev_high, metrics


def _eval_pullback_resonance(df: pd.DataFrame, params: dict) -> tuple[bool, dict]:
    """回踩共振：换手率达标+长均线向上+最低价回踩短均线+短均线向上。

    短均线=EMA(EMA(EMA(C,2),2),5)；长均线=EMA(EMA(EMA(EMA(C,2),2),2),13)，与原指标一致。
    """
    turnover_min = float(params.get('turnover_min', 1))
    if 'turn' not in df.columns:
        return False, {'note': '换手率数据缺失'}
    if 'low' not in df.columns:
        return False, {'note': '最低价数据缺失'}
    if len(df) < _PULLBACK_MIN_ROWS:
        return False, {'note': f'数据不足(需{_PULLBACK_MIN_ROWS}条)'}
    close = df['close'].astype(float)
    low = df['low'].astype(float)
    turn = df['turn'].astype(float)
    today_low = float(low.iloc[-1])
    today_turn = float(turn.iloc[-1])
    short_ma_now = None
    if pd.isna(today_low) or pd.isna(today_turn):
        return False, {'note': '最低价或换手率数据缺失'}
    s1 = close.ewm(span=2, adjust=False).mean()
    s2 = s1.ewm(span=2, adjust=False).mean()
    s3 = s2.ewm(span=2, adjust=False).mean()
    short_ma = s2.ewm(span=5, adjust=False).mean()
    long_ma = s3.ewm(span=13, adjust=False).mean()
    short_ma_now = float(short_ma.iloc[-1])
    short_ma_prev = float(short_ma.iloc[-2])
    long_ma_now = float(long_ma.iloc[-1])
    long_ma_prev = float(long_ma.iloc[-2])
    short_rising = short_ma_now > short_ma_prev
    long_rising = long_ma_now > long_ma_prev
    metrics = {
        'turnover': round(today_turn, 4),
        'short_ma': round(short_ma_now, 4),
        'long_ma': round(long_ma_now, 4),
        'pullback': bool(today_low < short_ma_now),
    }
    passed = today_turn > turnover_min and long_rising and short_rising and today_low < short_ma_now
    return passed, metrics


def _eval_any_of(params: dict, prior_results: dict[str, bool]) -> tuple[bool, dict]:
    """OR组合：引用的条件块任一通过即通过，仅支持引用排在本块之前的条件块。"""
    blocks = list(params.get('blocks') or [])
    if not blocks:
        return False, {'note': 'OR组合未引用任何条件块'}
    passed_blocks = [b for b in blocks if prior_results.get(b) is True]
    failed_blocks = [b for b in blocks if prior_results.get(b) is not True]
    metrics = {'passed_blocks': passed_blocks, 'failed_blocks': failed_blocks}
    return bool(passed_blocks), metrics


def _eval_any_of_standalone(df: pd.DataFrame, params: dict) -> tuple[bool, dict]:
    """any_of 注册占位：真实评估依赖前序块结果，由 evaluate_stock 特判执行。"""
    return False, {'note': 'OR组合需依赖前序条件块结果，请通过evaluate_stock评估'}


def _eval_trend_filter(df: pd.DataFrame, params: dict) -> tuple[bool, dict]:
    """中期趋势向上：收盘价在MA(ma)上方且该均线不低于lookback日前水平。"""
    ma_window = int(params.get('ma', 60))
    lookback = int(params.get('lookback', 5))
    if len(df) < ma_window + lookback:
        return False, {'note': f'数据不足(需{ma_window + lookback}条)'}
    close = df['close'].astype(float)
    ma = _ma(close, ma_window)
    if ma is None:
        return False, {'note': '均线计算失败'}
    ma_now = float(ma.iloc[-1])
    ma_before = float(ma.iloc[-1 - lookback])
    if pd.isna(ma_now) or pd.isna(ma_before) or ma_now <= 0:
        return False, {'note': '均线计算失败'}
    close_now = float(close.iloc[-1])
    metrics = {
        'close_ma_ratio': round(close_now / ma_now, 4),
        'ma_now': round(ma_now, 4),
        'ma_lookback_delta_pct': round((ma_now - ma_before) / ma_before * 100, 4),
    }
    return ma_before <= ma_now < close_now, metrics


def _eval_bias_limit(df: pd.DataFrame, params: dict) -> tuple[bool, dict]:
    """乖离过滤：收盘价相对EMA(span)乖离不超过上限；上限>=100视为关闭。"""
    span = int(params.get('ema_span', 14))
    max_bias = float(params.get('max_bias_pct', 15))
    if max_bias >= 100:
        return True, {'bias_pct': 0.0, 'note': '乖离过滤已关闭'}
    if len(df) < span + 1:
        return False, {'note': f'数据不足(需{span + 1}条)'}
    close = df['close'].astype(float)
    ema = _ema(close, span)
    ema_now = float(ema.iloc[-1])
    close_now = float(close.iloc[-1])
    if ema_now <= 0 or pd.isna(close_now):
        return False, {'note': 'EMA数据异常'}
    bias = abs(close_now - ema_now) / ema_now * 100
    metrics = {'bias_pct': round(bias, 4), 'ema_span': span}
    return bias <= max_bias, metrics


def _eval_tradable_candle(df: pd.DataFrame, params: dict) -> tuple[bool, dict]:
    """可交易(非一字板)：当日最高价高于最低价。"""
    if 'high' not in df.columns or 'low' not in df.columns:
        return False, {'note': '最高/最低价数据缺失'}
    high = df['high'].astype(float)
    low = df['low'].astype(float)
    today_high = float(high.iloc[-1])
    today_low = float(low.iloc[-1])
    if pd.isna(today_high) or pd.isna(today_low):
        return False, {'note': '最高/最低价数据缺失'}
    metrics = {'high': round(today_high, 4), 'low': round(today_low, 4)}
    return today_high > today_low, metrics

# ============ 横截面综合评分条件(多因子，依赖screen服务预计算的因子得分上下文) ============


def _eval_factor_composite(df: pd.DataFrame, params: dict, context: dict | None) -> tuple[bool, dict]:
    """国盛多因子综合评分TopN：横截面条件，由策略选股服务预计算全市场得分。

    evaluate_stock按单股调用时通过context传入当前股票代码与全市场得分表，
    本函数只负责查表判定，不做因子计算。
    """
    context = context or {}
    scores = context.get('factor_scores') or {}
    code = context.get('code')
    if not code:
        return False, {'note': '缺少股票代码上下文'}
    info = scores.get(str(code))
    if not info:
        return False, {'note': '综合评分缺失(历史数据不足或不在候选池)'}
    top_n = int(params.get('top_n', 50))
    rank = info.get('composite_rank')
    passed = rank is not None and rank <= top_n
    metrics = {
        'rank': rank,
        'total_score': info.get('total_score'),
        'factor_score': info.get('factor_score'),
        'lasso_score': info.get('lasso_score'),
        'lasso_pred': info.get('lasso_pred'),
        'category_scores': info.get('category_scores') or {},
        'degraded_categories': info.get('degraded') or [],
        'valid_factor_count': info.get('valid_factor_count'),
        'top_n': top_n,
    }
    return passed, metrics

# ============ 条件类型定义(元数据驱动前端表单渲染) ============

ConditionEvaluator = Callable[[pd.DataFrame, dict], tuple[bool, dict]]


class ConditionDef:
    """条件类型定义。"""

    def __init__(
        self,
        cond_type: str,
        label: str,
        evaluator: ConditionEvaluator,
        params: list[dict],
    ) -> None:
        self.type = cond_type
        self.label = label
        self.evaluator = evaluator
        self.params = params

    def defaults(self) -> dict:
        return {item['key']: item['default'] for item in self.params}


_CONDITION_DEFS: list[ConditionDef] = [
    ConditionDef(
        'ma_alignment', '均线多头排列', _eval_ma_alignment,
        [
            {'key': 'periods', 'label': '均线周期(短到长)', 'type': 'periods', 'default': [5, 10, 20, 60]},
        ],
    ),
    ConditionDef(
        'ma_rising', '均线向上', _eval_ma_rising,
        [
            {'key': 'periods', 'label': '均线周期', 'type': 'periods', 'default': [5, 10, 20]},
        ],
    ),
    ConditionDef(
        'spread_cross', '间距上穿(刚发散)', _eval_spread_cross,
        [
            {'key': 'fast', 'label': '快线周期', 'type': 'int', 'default': 5, 'min': 2, 'max': 250},
            {'key': 'slow', 'label': '慢线周期', 'type': 'int', 'default': 20, 'min': 3, 'max': 250},
            {'key': 'threshold', 'label': '间距阈值(%)', 'type': 'number', 'default': 1.5, 'min': 0, 'max': 100, 'step': 0.1},
        ],
    ),
    ConditionDef(
        'price_position', '位置安全', _eval_price_position,
        [
            {'key': 'ma', 'label': '基准均线周期', 'type': 'int', 'default': 60, 'min': 5, 'max': 250},
            {'key': 'max_ratio', 'label': '收盘/均线上限', 'type': 'number', 'default': 1.1, 'min': 0.5, 'max': 10, 'step': 0.01},
        ],
    ),
    ConditionDef(
        'drawdown_limit', '回撤上限', _eval_drawdown_limit,
        [
            {'key': 'window', 'label': '回看窗口(日)', 'type': 'int', 'default': 60, 'min': 5, 'max': 250},
            {'key': 'max_drawdown_pct', 'label': '最大回撤(%,100为关闭)', 'type': 'number', 'default': 15, 'min': 0, 'max': 100, 'step': 0.5},
        ],
    ),
    ConditionDef(
        'volume_ratio_range', '温和放量', _eval_volume_ratio_range,
        [
            {'key': 'ma_window', 'label': '基准均量窗口', 'type': 'int', 'default': 5, 'min': 2, 'max': 60},
            {'key': 'low', 'label': '量比下限(倍)', 'type': 'number', 'default': 1.2, 'min': 0, 'max': 100, 'step': 0.1},
            {'key': 'high', 'label': '量比上限(倍)', 'type': 'number', 'default': 2.5, 'min': 0, 'max': 100, 'step': 0.1},
            {'key': 'exclude_today', 'label': '基准均量排除当日', 'type': 'boolean', 'default': True},
        ],
    ),
    ConditionDef(
        'bullish_candle', '收阳', _eval_bullish_candle,
        [],
    ),
    ConditionDef(
        'momentum_flip', '动量翻多', _eval_momentum_flip,
        [
            {'key': 'span', 'label': 'EMA周期', 'type': 'int', 'default': 14, 'min': 2, 'max': 250},
        ],
    ),
    ConditionDef(
        'surge_breakout', '强势突破', _eval_surge_breakout,
        [
            {'key': 'rise_pct', 'label': '当日涨幅下限(%)', 'type': 'number', 'default': 9.5, 'min': 1, 'max': 20, 'step': 0.1},
            {'key': 'window', 'label': '新高回看窗口(日)', 'type': 'int', 'default': 7, 'min': 2, 'max': 60},
        ],
    ),
    ConditionDef(
        'pullback_resonance', '回踩共振', _eval_pullback_resonance,
        [
            {'key': 'turnover_min', 'label': '换手率下限(%)', 'type': 'number', 'default': 1, 'min': 0, 'max': 100, 'step': 0.1},
        ],
    ),
    ConditionDef(
        'any_of', 'OR组合', _eval_any_of_standalone,
        [
            {'key': 'blocks', 'label': 'OR引用的条件块', 'type': 'blocks', 'default': []},
        ],
    ),
    ConditionDef(
        'trend_filter', '中期趋势向上', _eval_trend_filter,
        [
            {'key': 'ma', 'label': '基准均线周期', 'type': 'int', 'default': 60, 'min': 5, 'max': 250},
            {'key': 'lookback', 'label': '上行回看窗口(日)', 'type': 'int', 'default': 5, 'min': 1, 'max': 60},
        ],
    ),
    ConditionDef(
        'bias_limit', '乖离过滤', _eval_bias_limit,
        [
            {'key': 'ema_span', 'label': 'EMA周期', 'type': 'int', 'default': 14, 'min': 2, 'max': 250},
            {'key': 'max_bias_pct', 'label': '最大乖离(%,100为关闭)', 'type': 'number', 'default': 15, 'min': 0, 'max': 100, 'step': 0.5},
        ],
    ),
    ConditionDef(
        'tradable_candle', '可交易(非一字板)', _eval_tradable_candle,
        [],
    ),
    ConditionDef(
        'factor_composite', '多因子综合评分TopN(国盛9大类+IC加权+Lasso)', _eval_factor_composite,
        [
            {'key': 'top_n', 'label': '横截面入选数量(TopN)', 'type': 'int', 'default': 50, 'min': 1, 'max': 1000},
            {'key': 'kline_days', 'label': 'K线回看天数(需覆盖252日动量)', 'type': 'int', 'default': 420, 'min': 120, 'max': 1000},
            {'key': 'ic_window', 'label': 'IC回看截面数', 'type': 'int', 'default': 60, 'min': 10, 'max': 250},
            {'key': 'fwd_days', 'label': '前瞻收益天数(IC/Lasso目标)', 'type': 'int', 'default': 5, 'min': 1, 'max': 20},
            {'key': 'ic_min', 'label': '最小平均IC(低于置零权重)', 'type': 'number', 'default': 0, 'min': 0, 'max': 1, 'step': 0.01},
            {'key': 'lasso_weight', 'label': 'Lasso得分权重(0-1)', 'type': 'number', 'default': 0.5, 'min': 0, 'max': 1, 'step': 0.05},
            {'key': 'lasso_alpha', 'label': 'Lasso正则强度', 'type': 'number', 'default': 0.01, 'min': 0, 'max': 1, 'step': 0.001},
            {'key': 'use_ic_weight', 'label': '启用ICIR加权', 'type': 'boolean', 'default': True},
            {'key': 'use_lasso', 'label': '启用Lasso收益预测', 'type': 'boolean', 'default': True},
        ],
    ),
]

CONDITION_EVALUATORS: dict[str, ConditionEvaluator] = {d.type: d.evaluator for d in _CONDITION_DEFS}

# 多因子综合评分条件类型与默认K线回看天数
FACTOR_COMPOSITE_TYPE = 'factor_composite'
FACTOR_KLINE_DAYS_DEFAULT = 420


def required_kline_days(runtime_spec: list[dict]) -> int:
    """按条件块计算所需K线天数(多因子综合评分需要长窗口历史覆盖252日动量)。"""
    days = 150
    for block in runtime_spec:
        if block.get('type') == FACTOR_COMPOSITE_TYPE:
            days = max(days, int((block.get('params') or {}).get('kline_days') or FACTOR_KLINE_DAYS_DEFAULT))
    return days
CONDITION_LABELS: dict[str, str] = {d.type: d.label for d in _CONDITION_DEFS}


def get_condition_defs() -> list[ConditionDef]:
    """获取全部条件类型定义。"""
    return list(_CONDITION_DEFS)


def get_condition_metadata() -> list[dict]:
    """导出条件类型元数据(供前端渲染参数表单)。"""
    return [
        {
            'type': d.type,
            'label': d.label,
            'params': d.params,
        }
        for d in _CONDITION_DEFS
    ]


def validate_condition_params(cond_type: str, params: dict) -> str | None:
    """校验单个条件块参数合法性，返回错误信息(None表示通过)。"""
    definition = next((d for d in _CONDITION_DEFS if d.type == cond_type), None)
    if definition is None:
        return f'未知条件类型: {cond_type}'
    if params is None or not isinstance(params, dict):
        return f'条件 {definition.label} 参数必须是对象'
    defaults = definition.defaults()
    for key, value in params.items():
        known = next((item for item in definition.params if item['key'] == key), None)
        if known is None:
            return f'条件 {definition.label} 存在未知参数: {key}'
        param_type = known['type']
        if param_type == 'periods':
            if not isinstance(value, list) or not value or not all(
                isinstance(p, int) and not isinstance(p, bool) and 2 <= p <= 500 for p in value
            ):
                return f'条件 {definition.label} 的 {known["label"]} 必须是2~500的整数列表'
            if len(value) != len(set(value)):
                return f'条件 {definition.label} 的 {known["label"]} 不能有重复周期'
        elif param_type in ('number', 'int'):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return f'条件 {definition.label} 的 {known["label"]} 必须是数字'
            if param_type == 'int' and int(value) != value:
                return f'条件 {definition.label} 的 {known["label"]} 必须是整数'
            minimum = known.get('min')
            maximum = known.get('max')
            if minimum is not None and value < minimum:
                return f'条件 {definition.label} 的 {known["label"]} 不能小于{minimum}'
            if maximum is not None and value > maximum:
                return f'条件 {definition.label} 的 {known["label"]} 不能大于{maximum}'
        elif param_type == 'boolean':
            if not isinstance(value, bool):
                return f'条件 {definition.label} 的 {known["label"]} 必须是布尔值'
        elif param_type == 'blocks':
            if not isinstance(value, list) or not value or len(value) > 20 or not all(
                isinstance(item, str) and item for item in value
            ):
                return f'条件 {definition.label} 的 {known["label"]} 必须是1~20个条件块编号'
    # 合并默认值后做交叉校验
    merged = {**defaults, **params}
    if cond_type == 'volume_ratio_range' and float(merged['low']) >= float(merged['high']):
        return '条件 温和放量 的量比下限必须小于上限'
    if cond_type == 'spread_cross' and int(merged['fast']) >= int(merged['slow']):
        return '条件 间距上穿 的快线周期必须小于慢线周期'
    return None


def validate_condition_spec(condition_spec: list[dict]) -> str | None:
    """校验完整条件块数组，返回错误信息(None表示通过)。"""
    if not isinstance(condition_spec, list) or not condition_spec:
        return '条件块不能为空'
    seen_ids: set[str] = set()
    for index, block in enumerate(condition_spec):
        if not isinstance(block, dict):
            return f'第{index + 1}个条件块必须是对象'
        cond_type = block.get('type')
        if not cond_type:
            return f'第{index + 1}个条件块缺少type'
        # 与 normalize_condition_spec 一致的兜底编号，保证校验在编号生成前也能进行
        effective_id = block.get('id') or f'c{index + 1}'
        if cond_type == 'any_of':
            blocks = (block.get('params') or {}).get('blocks')
            if not isinstance(blocks, list) or not blocks:
                return f'第{index + 1}个条件块(OR组合)必须引用至少一个先前条件块'
            for ref in blocks:
                if not isinstance(ref, str) or ref not in seen_ids:
                    return f'第{index + 1}个条件块(OR组合)只能引用之前已定义的条件块: {ref}'
        error = validate_condition_params(cond_type, block.get('params') or {})
        if error:
            return error
        seen_ids.add(effective_id)
    return None


def normalize_condition_spec(condition_spec: list[dict]) -> list[dict]:
    """规范化条件块：自动编号 c1..cn，参数合并默认值。"""
    normalized = []
    for index, block in enumerate(condition_spec):
        definition = next((d for d in _CONDITION_DEFS if d.type == block['type']), None)
        params = {**definition.defaults(), **(block.get('params') or {})} if definition else {}
        normalized.append({
            'id': block.get('id') or f'c{index + 1}',
            'type': block['type'],
            'params': params,
        })
    return normalized


def evaluate_stock(
    kline_df: pd.DataFrame,
    condition_spec: list[dict],
    context: dict | None = None,
) -> tuple[bool, dict, dict, str]:
    """对单只股票按条件块顺序评估。

    :param context: 横截面上下文(如factor_composite所需的全市场得分表与当前股票代码)

    :returns: (是否全部通过, 各条件通过情况, 指标值, 未通过原因)
    """
    condition_results: dict[str, Any] = {}
    metrics: dict[str, Any] = {}
    failed: list[str] = []
    # 被any_of引用的条件块仅通过组合器参与判定，不单独计入全局AND
    or_referenced_ids: set[str] = set()
    for block in condition_spec:
        if block.get('type') == 'any_of':
            or_referenced_ids.update(block.get('params', {}).get('blocks') or [])
    for block in condition_spec:
        cond_id = block.get('id') or block.get('type')
        cond_type = block['type']
        if cond_type == 'factor_composite':
            # 横截面综合评分：由screen服务预计算的全市场得分查表判定
            try:
                passed, cond_metrics = _eval_factor_composite(kline_df, block.get('params') or {}, context)
            except Exception as exc:  # 评估异常不中断整体计算
                passed, cond_metrics = False, {'note': f'计算异常: {exc}'}
            condition_results[cond_id] = bool(passed)
            metrics[cond_id] = cond_metrics
            if not passed:
                failed.append(CONDITION_LABELS.get(cond_type, cond_type))
            continue
        if cond_type == 'any_of':
            # OR组合：读取排在本块之前的条件块结果，任一通过即通过
            try:
                passed, cond_metrics = _eval_any_of(block.get('params') or {}, condition_results)
            except Exception as exc:  # 评估异常不中断整体计算
                passed, cond_metrics = False, {'note': f'计算异常: {exc}'}
            condition_results[cond_id] = bool(passed)
            metrics[cond_id] = cond_metrics
            if not passed:
                failed.append(CONDITION_LABELS.get(cond_type, cond_type))
            continue
        evaluator = CONDITION_EVALUATORS.get(cond_type)
        if evaluator is None:
            condition_results[cond_id] = False
            metrics[cond_id] = {'note': f'未知条件类型: {cond_type}'}
            failed.append(CONDITION_LABELS.get(cond_type, cond_type))
            continue
        try:
            passed, cond_metrics = evaluator(kline_df, block.get('params') or {})
        except Exception as exc:  # 评估异常不中断整体计算
            passed, cond_metrics = False, {'note': f'计算异常: {exc}'}
        condition_results[cond_id] = bool(passed)
        metrics[cond_id] = cond_metrics
        if not passed and cond_id not in or_referenced_ids:
            failed.append(CONDITION_LABELS.get(cond_type, cond_type))
    selected = len(failed) == 0
    return selected, condition_results, metrics, '、'.join(failed) if failed else ''
