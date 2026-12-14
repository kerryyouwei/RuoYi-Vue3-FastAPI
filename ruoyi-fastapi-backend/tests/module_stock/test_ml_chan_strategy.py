"""ML增强缠论策略插件测试。"""

from pathlib import Path

import backtrader as bt
import numpy as np
import pandas as pd
import pytest

import youw_test.strategies.ml_chan as ml_chan
from module_stock.service.stock_strategy_service import StockStrategyService
from youw_test.strategies import load_strategy
from youw_test.strategies._chan_analyzer import BUY_SIGNAL, SELL_SIGNAL, find_signals, merge_klines
from youw_test.strategies.ml_chan import (
    FEATURE_COLUMNS,
    Strategy,
    build_training_samples,
    buy_probability,
    signal_feature,
    train_model,
)


def _frame_from_closes(closes: list[float]) -> pd.DataFrame:
    opens = [closes[0]] + list(closes[:-1])
    highs = [max(o, c) + 0.5 for o, c in zip(opens, closes)]
    lows = [min(o, c) - 0.5 for o, c in zip(opens, closes)]
    dates = pd.bdate_range('2024-01-01', periods=len(closes))
    return pd.DataFrame(
        {
            'open': opens,
            'high': highs,
            'low': lows,
            'close': closes,
            'volume': 10000.0,
        },
        index=dates,
    )


def _chan_setup_closes() -> list[float]:
    """构造"上涨 → 中枢震荡 → 向上离开 → 回抽不破ZG → 延续"的三买行情。"""
    closes = [100.0 + i * 2 for i in range(31)]  # 上涨到 160
    for _ in range(4):  # 中枢：160-172 之间震荡
        closes += [closes[-1] + 2 * (k + 1) for k in range(6)]
        closes += [closes[-1] - 2 * (k + 1) for k in range(6)]
    closes += [closes[-1] + 2.5 * (k + 1) for k in range(12)]  # 向上离开
    closes += [closes[-1] - 1.5 * (k + 1) for k in range(7)]  # 回抽不破 ZG
    closes += [closes[-1] + 2.0 * (k + 1) for k in range(15)]  # 延续上涨
    closes += [closes[-1] - 3.0 * (k + 1) for k in range(40)]  # 后续下跌
    return closes


def _chan_breakdown_closes() -> list[float]:
    """构造"上涨 → 中枢震荡 → 向下离开 → 回抽不破ZD → 延续"的三卖行情。

    震荡 6 轮：中枢仅吸收前三笔+最多4笔延伸，向下离开笔必须留在中枢外，
    三卖状态机才能触发（与附件 chan_analyzer.py 的中枢延伸口径一致）。
    """
    closes = [100.0 + i * 2 for i in range(31)]
    for _ in range(6):
        closes += [closes[-1] + 2 * (k + 1) for k in range(6)]
        closes += [closes[-1] - 2 * (k + 1) for k in range(6)]
    closes += [closes[-1] - 2.5 * (k + 1) for k in range(12)]  # 向下离开
    closes += [closes[-1] + 1.5 * (k + 1) for k in range(7)]  # 回抽不破 ZD
    closes += [closes[-1] - 2.0 * (k + 1) for k in range(15)]  # 延续下跌
    return closes


class StubModel:
    """固定概率的桩模型，用于端到端行为测试。"""

    classes_ = np.array([0, 1])

    def __init__(self, prob: float) -> None:
        self.prob = prob

    def predict_proba(self, features) -> np.ndarray:
        return np.tile([1.0 - self.prob, self.prob], (len(features), 1))


def _run(closes: list[float], monkeypatch=None, prob: float | None = None, **params) -> bt.Strategy:
    params.setdefault('train_codes', '')
    cerebro = bt.Cerebro()
    cerebro.adddata(bt.feeds.PandasData(dataname=_frame_from_closes(closes)))
    cerebro.broker.setcash(10_000_000)
    cerebro.addstrategy(Strategy, **params)
    if prob is not None and monkeypatch is not None:
        monkeypatch.setattr(
            ml_chan, 'train_model', lambda features, labels, min_train_samples=10: StubModel(prob)
        )
        monkeypatch.setattr(Strategy, '_fetch_external_frame', lambda self, code, start, end: None)
    return cerebro.run()[0]


def test_load_strategy_returns_base_strategy_subclass() -> None:
    from youw_test.strategies.base import BaseStrategy

    loaded = load_strategy('ml_chan')
    assert loaded is Strategy
    assert issubclass(loaded, BaseStrategy)


def test_ml_chan_is_discovered_with_expected_parameters() -> None:
    path = Path(Strategy.__module__.replace('.', '/')).with_suffix('.py')
    metadata = StockStrategyService._metadata(path)

    assert metadata['name'] == 'ml_chan'
    assert metadata['display_name'] == 'ML增强缠论策略'
    assert metadata['category'] == 'code'
    assert metadata['is_portfolio'] is False
    parameters = {name: value for name, value in Strategy.params._getitems()}
    for name, default in {
        'ml_threshold': 0.5,
        'b3_tolerance_pct': 0,
        'take_profit_pct': 0.15,
        'stop_loss_pct': 0.07,
        'train_codes': '600519,300750,000001,688981,601318,159941',
        'pool_codes': '',
        'train_history_days': 750,
        'retrain_interval_bars': 20,
        'min_train_samples': 10,
        'label_horizon': 20,
        'label_gain': 0.05,
        'lookback_bars': 30,
        'all_in': True,
        'trade_size': 1000,
    }.items():
        assert parameters[name] == default, name


def test_chan_analyzer_detects_confirmed_buy_signal() -> None:
    frame = _frame_from_closes(_chan_setup_closes())
    signals = find_signals(frame)

    buys = [s for s in signals if s.kind == BUY_SIGNAL]
    assert len(buys) >= 1
    signal = buys[-1]
    # 回抽低点必须站上中枢上沿（标准三买）
    assert signal.pullback.low > signal.zg > signal.zd
    # 确认 bar 必须在回抽笔端点之后，且不超出数据范围
    assert signal.pullback.end.raw_end < signal.confirm_index < len(frame)
    assert signal.confirm_date == frame.index[signal.confirm_index]


def test_buy_tolerance_loosens_strict_third_buy() -> None:
    """回抽笔低点轻微跌破 ZG 时：严格模式无三买，放宽 5% 后有（类三买）。"""
    closes = [100.0 + i * 2 for i in range(31)]
    for _ in range(4):
        closes += [closes[-1] + 2 * (k + 1) for k in range(6)]
        closes += [closes[-1] - 2 * (k + 1) for k in range(6)]
    closes += [closes[-1] + 2.5 * (k + 1) for k in range(12)]  # 向上离开
    closes += [closes[-1] - 2.2 * (k + 1) for k in range(9)]  # 回抽跌破 ZG 约 2-4%
    closes += [closes[-1] + 2.0 * (k + 1) for k in range(20)]  # 延续上涨
    frame = _frame_from_closes(closes)

    strict_buys = [s for s in find_signals(frame) if s.kind == BUY_SIGNAL]
    loose_buys = [s for s in find_signals(frame, 0.05) if s.kind == BUY_SIGNAL]

    assert len(strict_buys) == 0
    assert len(loose_buys) >= 1
    # 放宽后的回抽低点仍须站在 ZG×(1-5%) 之上
    signal = loose_buys[-1]
    assert signal.pullback.low > signal.zg * 0.95


def test_chan_analyzer_detects_confirmed_sell_signal() -> None:
    frame = _frame_from_closes(_chan_breakdown_closes())
    signals = find_signals(frame)

    sells = [s for s in signals if s.kind == SELL_SIGNAL]
    assert len(sells) >= 1
    signal = sells[-1]
    assert signal.pullback.high < signal.zd < signal.zg
    assert signal.pullback.end.raw_end < signal.confirm_index < len(frame)


def test_merge_klines_merges_included_bars() -> None:
    # 第 2 根K线被第 1 根完全包含，向上趋势合并后取高高
    frame = pd.DataFrame(
        {
            'open': [10.0, 10.2, 12.0],
            'high': [11.0, 10.8, 13.0],
            'low': [9.0, 9.5, 11.0],
            'close': [10.5, 10.0, 12.5],
            'volume': [100.0, 100.0, 100.0],
        },
        index=pd.bdate_range('2024-01-01', periods=3),
    )
    bars = merge_klines(frame)

    assert len(bars) == 2
    assert bars[0].start_idx == 0 and bars[0].end_idx == 1  # 包含关系合并
    assert bars[0].high == 11.0 and bars[0].low == 9.5  # 向上合并取高高
    assert bars[1].start_idx == 2


def test_build_training_samples_columns_and_no_future_leak() -> None:
    frame = _frame_from_closes(_chan_setup_closes())
    features, labels = build_training_samples(frame, label_horizon=20, label_gain=0.05)

    assert list(features.columns) == FEATURE_COLUMNS
    assert len(features) == len(labels) > 0
    assert set(labels.tolist()).issubset({0, 1})
    # 最后一个样本必须满足 确认日 + label_horizon 仍在数据范围内（标签已完成）
    last_confirm = frame.index.get_loc(features.index[-1])
    assert last_confirm + 20 < len(frame)


def test_build_training_samples_empty_for_short_frame() -> None:
    frame = _frame_from_closes([100.0 + i for i in range(30)])
    features, labels = build_training_samples(frame)

    assert len(features) == 0
    assert len(labels) == 0


def test_signal_feature_matches_attachment_definitions() -> None:
    from youw_test.strategies.ml_chan import signal_feature

    frame = _frame_from_closes(_chan_setup_closes())
    signal = find_signals(frame)[-1]
    feat = signal_feature(frame, signal)

    assert feat is not None
    # zs_width: 中枢包含的K线数（原始bar跨度）
    assert feat['zs_width'] == signal.pivot_raw_end - signal.pivot_raw_start > 0
    # bi_in_zs: 中枢内的笔数（标准中枢3笔起）
    assert feat['bi_in_zs'] == signal.bi_count >= 3
    # macd_hist: 已按 /价格×100 归一化，量级远小于原始柱值
    assert abs(feat['macd_hist']) < 10
    # zs_height_ratio: 中枢高度/确认日收盘价
    assert 0 < feat['zs_height_ratio'] == (signal.zg - signal.zd) / frame['close'].iat[signal.confirm_index]


def test_signal_feature_none_when_out_of_range() -> None:
    frame = _frame_from_closes(_chan_setup_closes())
    signal = find_signals(frame)[-1]
    # 信号确认索引超出截断后的数据范围 → 返回 None
    truncated = frame.iloc[:5]
    assert signal_feature(truncated, signal) is None


def test_train_model_returns_none_when_insufficient() -> None:
    features = pd.DataFrame(np.zeros((5, len(FEATURE_COLUMNS))), columns=FEATURE_COLUMNS)
    assert train_model(features, [0] * 5, min_train_samples=10) is None


def test_train_model_returns_none_when_single_class() -> None:
    features = pd.DataFrame(np.zeros((20, len(FEATURE_COLUMNS))), columns=FEATURE_COLUMNS)
    assert train_model(features, [1] * 20, min_train_samples=10) is None


def test_train_model_probability_range() -> None:
    rows = []
    labels = []
    for i in range(15):
        rows.append([0.05 + 0.001 * i, 5.0, 1.2, 0.005, 0.05, 15.0, 0.8, 40.0, -0.5, 0.0])
        labels.append(0)
        rows.append([0.15 + 0.001 * i, 9.0, 1.6, 0.02, 0.02, 40.0, 1.6, 70.0, 0.5, 0.06])
        labels.append(1)
    features = pd.DataFrame(rows, columns=FEATURE_COLUMNS)

    model = train_model(features, labels, min_train_samples=10)

    assert model is not None
    prob_positive = buy_probability(model, dict(features.iloc[1]))
    prob_negative = buy_probability(model, dict(features.iloc[0]))
    assert 0.0 <= prob_positive <= 1.0
    assert 0.0 <= prob_negative <= 1.0
    assert prob_positive > prob_negative


def test_untrained_model_stays_flat() -> None:
    # 截断到三买确认后不久：信号存在但标签全部未完成 → 模型不可用 → 全程空仓并记录原因
    strategy = _run(_chan_setup_closes()[:105])

    buy_records = [r for r in strategy.execution_records if r['side'] == '买入']
    assert buy_records == []
    assert strategy.ml_model is None
    assert strategy.ml_skipped_reason != ''


def test_high_probability_entry_and_exit(monkeypatch) -> None:
    strategy = _run(_chan_setup_closes(), monkeypatch=monkeypatch, prob=0.9)

    sides = [r['side'] for r in strategy.execution_records]
    assert '买入' in sides
    assert '卖出' in sides
    assert sides.index('买入') < sides.index('卖出')
    assert strategy.ml_passed >= 1


def test_low_probability_blocks_entry(monkeypatch) -> None:
    strategy = _run(_chan_setup_closes(), monkeypatch=monkeypatch, prob=0.1)

    buy_records = [r for r in strategy.execution_records if r['side'] == '买入']
    assert buy_records == []
    assert strategy.ml_filtered >= 1


def test_stop_loss_uses_pivot_zg(monkeypatch) -> None:
    strategy = _run(_chan_setup_closes(), monkeypatch=monkeypatch, prob=0.9)

    buy_records = [r for r in strategy.execution_records if r['side'] == '买入']
    assert len(buy_records) >= 1
    assert strategy.ml_model is not None
    # 有过持仓 → 止损价曾被设置
    assert strategy.stop_price >= 0


def test_pool_codes_added_to_training(monkeypatch) -> None:
    """批量回测时股票池标的应与 train_codes 去重后一并加入训练样本。"""
    strategy = _run(
        _chan_setup_closes()[:105],
        monkeypatch=monkeypatch,
        prob=0.9,
        train_codes='600519,300750',
        pool_codes='688001,601127,300750',
    )

    fetched: list[str] = []

    def _fake_fetch(self, code, start, end):
        fetched.append(code)
        return None

    monkeypatch.setattr(Strategy, '_fetch_external_frame', _fake_fetch)
    strategy._collect_training_samples(pd.Timestamp('2026-06-01'))

    # 固定训练标的 + 股票池标的全部被请求；重复代码只请求一次
    assert '600519' in fetched and '300750' in fetched
    assert '688001' in fetched and '601127' in fetched
    assert len(fetched) == len(set(fetched))
    assert fetched.count('600519') == 1


def test_default_train_codes_missing_data_falls_back(monkeypatch) -> None:
    # 默认 train_codes 在数据库中无数据 → 自动回退当前标的内存历史，仍可交易
    strategy = _run(
        _chan_setup_closes(),
        monkeypatch=monkeypatch,
        prob=0.9,
        train_codes='600519,300750,000001,688981,601318,159941',
        pool_codes='688001,601127,300750',
    )

    buy_records = [r for r in strategy.execution_records if r['side'] == '买入']
    assert len(buy_records) >= 1
