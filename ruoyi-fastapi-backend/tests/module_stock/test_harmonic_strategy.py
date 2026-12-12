from pathlib import Path

import backtrader as bt
import pandas as pd
import pytest

from module_stock.service.stock_strategy_service import StockStrategyService
from youw_test.strategies.harmonic_quant import (
    Strategy,
    _partial_exit_size,
    generate_signals,
    make_demo,
    mirror_bars,
)


def test_demo_signal_matches_attachment_scanner() -> None:
    long_signals, short_signals = generate_signals(make_demo(), adx_limit=100.0)

    assert short_signals == []
    assert len(long_signals) == 1
    signal = long_signals[0]
    assert signal['time'] == '55'
    assert signal['pattern'] == 'Gartley'
    assert signal['side'] == 'long'
    assert signal['signal'] == 'hammer'
    assert signal['entry'] == pytest.approx(105.9)
    assert signal['stop'] == pytest.approx(99.68151)
    assert signal['t1'] == pytest.approx(109.944636)
    assert signal['t2'] == pytest.approx(113.926139)


def test_confirmed_signal_does_not_require_future_bars() -> None:
    full_bars = make_demo()
    prefix_bars = full_bars[:56]
    long_signals, short_signals = generate_signals(prefix_bars, adx_limit=100.0)

    assert short_signals == []
    assert len(long_signals) == 1
    assert long_signals[0]['time'] == prefix_bars[-1].t


def test_mirror_bars_swaps_high_and_low_for_bearish_detection() -> None:
    mirrored = mirror_bars([make_demo()[0]])

    assert mirrored[0].h == -make_demo()[0].low
    assert mirrored[0].low == -make_demo()[0].h


@pytest.mark.parametrize(
    ('position_size', 'fraction', 'expected'),
    [
        (1000, 0.5, 500),
        (1500, 0.5, 700),
        (100, 0.5, 100),
        (150, 0.5, 150),
        (1000, 0.0, 0),
        (1000, 1.0, 1000),
    ],
)
def test_partial_exit_size_respects_a_share_lot_rules(position_size: int, fraction: float, expected: int) -> None:
    assert _partial_exit_size(position_size, fraction) == expected


def test_harmonic_strategy_is_discovered_with_expected_parameters() -> None:
    path = Path(Strategy.__module__.replace('.', '/')).with_suffix('.py')
    metadata = StockStrategyService._metadata(path)

    assert metadata['name'] == 'harmonic_quant'
    assert metadata['display_name'] == '谐波交易量化'
    assert metadata['category'] == 'pattern'
    assert metadata['is_portfolio'] is False
    parameter_names = {name for name, _value in Strategy.params._getitems()}
    assert {
        'k',
        'tol',
        'adx_period',
        'adx_limit',
        'confirm_bars',
        'stop_mode',
        'abcd_stop',
        'max_entries_per_setup',
        't1_fraction',
        'use_short_exit',
    }.issubset(parameter_names)


def test_backtrader_strategy_fills_next_open_and_uses_harmonic_target() -> None:
    bars = make_demo()
    dates = pd.bdate_range('2024-01-01', periods=len(bars))
    frame = pd.DataFrame(
        [
            {
                'open': bar.o,
                'high': bar.h,
                'low': bar.low,
                'close': bar.c,
                'volume': 1000,
            }
            for bar in bars
        ],
        index=dates,
    )
    cerebro = bt.Cerebro()
    cerebro.adddata(bt.feeds.PandasData(dataname=frame))
    cerebro.broker.setcash(1_000_000)
    cerebro.addstrategy(
        Strategy,
        all_in=False,
        trade_size=1000,
        adx_limit=100.0,
        t1_fraction=1.0,
    )

    strategy = cerebro.run()[0]
    signal_date = dates[55].date().isoformat()
    buy_records = [record for record in strategy.execution_records if record['side'] == '买入']

    assert len(strategy.long_signals) == 1
    assert strategy.long_signals[0]['time'] == signal_date
    assert len(buy_records) == 1
    assert buy_records[0]['date'] > signal_date
    assert buy_records[0]['price'] == pytest.approx(frame.iloc[56]['open'], abs=1e-4)
    assert any(record['side'] == '卖出' for record in strategy.execution_records)
