"""ML增强海龟策略插件测试。"""

from pathlib import Path

import backtrader as bt
import numpy as np
import pandas as pd
import pytest

import youw_test.strategies.ml_turtle as ml_turtle
from module_stock.service.stock_strategy_service import StockStrategyService
from youw_test.strategies import load_strategy
from youw_test.strategies.ml_turtle import (
    FEATURE_COLUMNS,
    Strategy,
    breakout_probability,
    build_training_samples,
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


def _uptrend_closes(n_up: int, n_down: int = 0, down_step: float = 15.0) -> list[float]:
    closes = [100.0 + i for i in range(n_up)]
    for _ in range(n_down):
        closes.append(closes[-1] - down_step)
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
    cerebro.addstrategy(Strategy, all_in=False, **params)
    if prob is not None and monkeypatch is not None:
        monkeypatch.setattr(
            ml_turtle, 'train_model', lambda features, labels, min_train_samples=10: StubModel(prob)
        )
        monkeypatch.setattr(Strategy, '_fetch_external_frame', lambda self, code, start, end: None)
    return cerebro.run()[0]


def test_load_strategy_returns_base_strategy_subclass() -> None:
    from youw_test.strategies.base import BaseStrategy

    loaded = load_strategy('ml_turtle')
    assert loaded is Strategy
    assert issubclass(loaded, BaseStrategy)


def test_ml_turtle_is_discovered_with_expected_parameters() -> None:
    path = Path(Strategy.__module__.replace('.', '/')).with_suffix('.py')
    metadata = StockStrategyService._metadata(path)

    assert metadata['name'] == 'ml_turtle'
    assert metadata['display_name'] == 'ML增强海龟策略'
    assert metadata['category'] == 'code'
    assert metadata['is_portfolio'] is False
    parameters = {name: value for name, value in Strategy.params._getitems()}
    for name, default in {
        'entry_period': 20,
        'exit_period': 10,
        'atr_period': 20,
        'risk_pct': 0.01,
        'max_units': 4,
        'add_n': 0.5,
        'stop_n': 2.0,
        'ml_threshold': 0.5,
        'train_codes': '600519,300750,510300,688981,601318,159941',
        'train_history_days': 750,
        'retrain_interval_bars': 20,
        'min_train_samples': 10,
        'label_horizon': 5,
        'label_gain': 0.02,
    }.items():
        assert parameters[name] == default, name


def test_build_training_samples_columns_and_no_future_leak() -> None:
    frame = _frame_from_closes(_uptrend_closes(200))
    features, labels = build_training_samples(frame)

    assert list(features.columns) == FEATURE_COLUMNS
    assert len(features) == len(labels) > 0
    assert set(labels.tolist()).issubset({0, 1})
    # 最后一个样本必须满足 突破日 + label_horizon 仍在数据范围内，否则标签未完成
    last_position = frame.index.get_loc(features.index[-1])
    assert last_position <= len(frame) - 1 - 5
    # 强趋势中大部分完成的突破标签应为真突破（后期涨幅摊薄后可能低于阈值）
    assert labels.mean() > 0.5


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
        rows.append([0.05 + 0.001 * i, 15.0, 0.8, 40.0, 0.2, 0.0, 2, 0.0])
        labels.append(0)
        rows.append([0.02 + 0.001 * i, 40.0, 1.6, 70.0, 1.5, 0.06, 10, 0.05])
        labels.append(1)
    features = pd.DataFrame(rows, columns=FEATURE_COLUMNS)

    model = train_model(features, labels, min_train_samples=10)

    assert model is not None
    prob_positive = breakout_probability(model, dict(features.iloc[1]))
    prob_negative = breakout_probability(model, dict(features.iloc[0]))
    assert 0.0 <= prob_positive <= 1.0
    assert 0.0 <= prob_negative <= 1.0
    assert prob_positive > prob_negative


def test_untrained_model_stays_flat() -> None:
    # 数据过短无法产生完整标签样本 → 模型不可用 → 全程空仓并记录原因
    strategy = _run(_uptrend_closes(45))

    buy_records = [r for r in strategy.execution_records if r['side'] == '买入']
    assert buy_records == []
    assert strategy.ml_model is None
    assert strategy.ml_skipped_reason != ''


def test_high_probability_entry_and_exit_on_channel_break(monkeypatch) -> None:
    strategy = _run(_uptrend_closes(200, n_down=10), monkeypatch=monkeypatch, prob=0.9)

    sides = [r['side'] for r in strategy.execution_records]
    assert '买入' in sides
    assert '卖出' in sides
    assert sides.index('买入') < sides.index('卖出')
    assert strategy.ml_passed >= 1


def test_low_probability_blocks_entry(monkeypatch) -> None:
    strategy = _run(_uptrend_closes(200), monkeypatch=monkeypatch, prob=0.1)

    buy_records = [r for r in strategy.execution_records if r['side'] == '买入']
    assert buy_records == []
    assert strategy.ml_filtered >= 1


def test_pyramiding_capped_by_max_units(monkeypatch) -> None:
    # 调小 risk_pct 使 4 个 ATR 仓位都能被资金容纳，验证加仓到上限后不再加仓
    strategy = _run(
        _uptrend_closes(250), monkeypatch=monkeypatch, prob=0.9, risk_pct=0.001
    )

    buy_records = [r for r in strategy.execution_records if r['side'] == '买入']
    max_units = {name: value for name, value in Strategy.params._getitems()}['max_units']
    assert 2 <= len(buy_records) <= max_units
    assert all(r['size'] > 0 for r in buy_records)


def test_default_train_codes_missing_data_falls_back(monkeypatch) -> None:
    # 默认 train_codes 在数据库中无数据 → 自动回退当前标的内存历史，仍可交易
    strategy = _run(
        _uptrend_closes(200),
        monkeypatch=monkeypatch,
        prob=0.9,
        train_codes='600519,300750,510300,688981,601318,159941',
    )

    buy_records = [r for r in strategy.execution_records if r['side'] == '买入']
    assert len(buy_records) >= 1
