"""ADX趋势过滤海龟策略插件测试。"""

from pathlib import Path

import backtrader as bt
import pandas as pd
import pytest

from module_stock.service.stock_strategy_service import StockStrategyService
from youw_test.strategies import load_strategy
from youw_test.strategies.adx_turtle import Strategy


def _frame_from_closes(closes: list[float]) -> pd.DataFrame:
    """由收盘价序列构造合成日线 OHLCV DataFrame。"""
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
            'volume': 10000,
        },
        index=dates,
    )


def _uptrend_closes(n_up: int, n_down: int = 0) -> list[float]:
    closes = [100.0 + i for i in range(n_up)]
    for _ in range(n_down):
        closes.append(closes[-1] - 8.0)
    return closes


def _ranging_closes(n: int = 60) -> list[float]:
    # 105/95 交替震荡：收盘价永远不会超过前 20 日最高价
    return [105.0 if i % 2 == 0 else 95.0 for i in range(n)]


def _run(closes: list[float], **params) -> bt.Strategy:
    cerebro = bt.Cerebro()
    cerebro.adddata(bt.feeds.PandasData(dataname=_frame_from_closes(closes)))
    cerebro.broker.setcash(1_000_000)
    cerebro.addstrategy(Strategy, all_in=False, trade_size=1000, **params)
    return cerebro.run()[0]


def test_load_strategy_returns_base_strategy_subclass() -> None:
    loaded = load_strategy('adx_turtle')

    from youw_test.strategies.base import BaseStrategy

    assert loaded is Strategy
    assert issubclass(loaded, BaseStrategy)


def test_adx_turtle_is_discovered_with_expected_parameters() -> None:
    path = Path(Strategy.__module__.replace('.', '/')).with_suffix('.py')
    metadata = StockStrategyService._metadata(path)

    assert metadata['name'] == 'adx_turtle'
    assert metadata['display_name'] == 'ADX趋势过滤海龟策略'
    assert metadata['category'] == 'code'
    assert metadata['is_portfolio'] is False
    parameters = {name: value for name, value in Strategy.params._getitems()}
    assert parameters['entry_period'] == 20
    assert parameters['exit_period'] == 10
    assert parameters['adx_period'] == 14
    assert parameters['adx_threshold'] == 15


def test_adx_below_threshold_blocks_entry() -> None:
    # 强趋势上涨数据本会触发突破买入（见 test_breakout_with_adx_confirm_buys），
    # 但阈值设为不可能达到的 1000 时应始终拒绝入场
    strategy = _run(_uptrend_closes(80), adx_threshold=1000)

    buy_records = [r for r in strategy.execution_records if r['side'] == '买入']
    assert buy_records == []


def test_breakout_with_adx_confirm_buys() -> None:
    strategy = _run(_uptrend_closes(80))

    buy_records = [r for r in strategy.execution_records if r['side'] == '买入']
    sell_records = [r for r in strategy.execution_records if r['side'] == '卖出']

    assert len(buy_records) >= 1
    assert buy_records[0]['size'] == 1000
    assert sell_records == []


def test_exit_channel_closes_position() -> None:
    strategy = _run(_uptrend_closes(70, n_down=10))

    sides = [r['side'] for r in strategy.execution_records]
    assert '买入' in sides
    assert '卖出' in sides
    assert sides.index('买入') < sides.index('卖出')


def test_ranging_market_does_not_buy() -> None:
    strategy = _run(_ranging_closes())

    buy_records = [r for r in strategy.execution_records if r['side'] == '买入']
    assert buy_records == []
