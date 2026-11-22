"""组合策略模拟盘信号模式测试。"""

from typing import Any

import pandas as pd
import pytest

from exceptions.exception import ServiceException
from module_stock.service.stock_signal_service import StockSignalService
from module_stock.service.stock_strategy_service import StockStrategyService


def _frame(closes: list[float], start: str = '2026-09-01') -> pd.DataFrame:
    dates = pd.bdate_range(start=start, periods=len(closes))
    return pd.DataFrame(
        {
            'open': closes,
            'high': closes,
            'low': closes,
            'close': closes,
            'volume': [10_000.0] * len(closes),
        },
        index=dates,
    )


def _install_frames(monkeypatch: pytest.MonkeyPatch, frames: dict[str, pd.DataFrame]) -> None:
    monkeypatch.setattr(
        StockStrategyService,
        '_load_stock_data',
        staticmethod(lambda code, start, end: frames.get(code)),
    )


PARAMS: dict[str, Any] = {
    'regime_ma_period': 10,
    'mom_period': 5,
    'vol_ma_period': 3,
    'top_n': 1,
    'rotate_gain': 0.05,
    'cooldown_days': 1,
}


def test_compute_portfolio_signal_returns_target_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    benchmark = [10.0 + 0.02 * i for i in range(40)]
    strong = [10.0 + 0.2 * i for i in range(40)]
    weak = [10.0] * 40
    _install_frames(
        monkeypatch,
        {
            '000300': _frame(benchmark),
            'A': _frame(strong),
            'B': _frame(weak),
        },
    )

    result = StockSignalService.compute_portfolio_signal(
        'stock_pool_research',
        ['B', 'A'],
        PARAMS,
        '2026-10-26',
        close_prices={'A': strong[-1], 'B': weak[-1]},
        benchmark_close_price=benchmark[-1],
    )

    assert result['signal_date'] == '2026-10-26'
    assert result['target_codes'] == ['A']
    assert result['target_count'] == 1
    assert result['close_prices'] == {'A': pytest.approx(strong[-1]), 'B': pytest.approx(weak[-1])}
    assert 'A' not in result['skipped_codes']


def test_compute_portfolio_signal_requires_benchmark_on_target_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_frames(
        monkeypatch,
        {
            '000300': _frame([10.0, 10.1]),
            'A': _frame([10.0, 11.0]),
        },
    )

    with pytest.raises(ServiceException) as exc_info:
        StockSignalService.compute_portfolio_signal(
            'stock_pool_research',
            ['A'],
            {'regime_ma_period': 2, 'mom_period': 2, 'vol_ma_period': 2, 'top_n': 1},
            '2026-09-05',
        )
    assert '请先同步基准日线' in exc_info.value.message


def test_compute_portfolio_signal_skips_missing_universe_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    benchmark = [10.0 + 0.02 * i for i in range(40)]
    strong = [10.0 + 0.2 * i for i in range(40)]
    _install_frames(
        monkeypatch,
        {
            '000300': _frame(benchmark),
            'A': _frame(strong),
        },
    )

    result = StockSignalService.compute_portfolio_signal(
        'stock_pool_research',
        ['A', 'B'],
        PARAMS,
        '2026-10-26',
        close_prices={'A': strong[-1]},
        benchmark_close_price=benchmark[-1],
    )

    assert result['target_codes'] == ['A']
    assert result['skipped_codes']['B'] == '无历史行情数据'
