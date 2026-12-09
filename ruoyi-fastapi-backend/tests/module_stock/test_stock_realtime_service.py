from typing import Any

import pytest

from module_stock.service.stock_realtime_service import StockRealtimeService


@pytest.fixture()
def patch_history(monkeypatch: pytest.MonkeyPatch) -> tuple[list[tuple[str, float]], list[dict[str, Any]]]:
    """隔离MySQL数据访问，按 realtime/daily 两层返回历史收盘价。"""
    realtime_rows: list[tuple[str, float]] = []
    daily_rows: list[dict] = []

    def fake_realtime(code: str, before_date: str, limit: int) -> list[tuple[str, float]]:
        return [row for row in realtime_rows if row[0] < before_date][-limit:]

    def fake_daily(code: str, start: str, end: str) -> list[dict[str, Any]]:
        return [row for row in daily_rows if start <= str(row['date'])[:10] <= end]

    monkeypatch.setattr(
        'module_stock.service.stock_realtime_service.MarketDataDao.realtime_history_closes', fake_realtime
    )
    monkeypatch.setattr('module_stock.service.stock_realtime_service.MarketDataDao.fetch_daily_kline', fake_daily)
    return realtime_rows, daily_rows


def test_extract_record_normalizes_vol_and_date() -> None:
    row = {
        'code': '000001',
        'price': 10.5,
        'vol': 12345.0,
        'date': '2026-09-25 15:00:00',
        'open': 10.2,
        'amount': 999,
    }
    record = StockRealtimeService._extract_realtime_record(row, fallback_date='2026-09-27')

    assert record is not None
    assert record['code'] == '000001'
    assert record['date'] == '2026-09-25'
    assert record['price'] == 10.5
    assert record['volume'] == 12345.0
    assert record['amount'] == 999
    assert 'high' not in record  # 缺省字段不写入


def test_extract_record_falls_back_to_close_and_fallback_date() -> None:
    row = {'code': '000001', 'close': 9.9}
    record = StockRealtimeService._extract_realtime_record(row, fallback_date='2026-09-27')

    assert record is not None
    assert record['price'] == 9.9
    assert record['date'] == '2026-09-27'


def test_extract_record_returns_none_without_code_or_price() -> None:
    assert StockRealtimeService._extract_realtime_record({'price': 1.0}, fallback_date='2026-09-27') is None
    assert StockRealtimeService._extract_realtime_record({'code': '000001'}, fallback_date='2026-09-27') is None


def test_evaluate_signal_rules() -> None:
    # MA=10.0，突破阈值1.01：只有严格高于10.1才触发买入
    assert StockRealtimeService._evaluate_signal(10.2, 10.0, 5, 1.01)[0] == '买入'
    assert StockRealtimeService._evaluate_signal(10.1, 10.0, 5, 1.01)[0] == '持有'
    assert StockRealtimeService._evaluate_signal(10.05, 10.0, 5, 1.01)[0] == '持有'
    assert StockRealtimeService._evaluate_signal(9.9, 10.0, 5, 1.01)[0] == '卖出'


def test_analyze_signal_combines_daily_history_with_realtime_close(patch_history) -> None:
    _, daily_rows = patch_history
    daily_rows.extend(
        {'date': date_value, 'close': 10.0}
        for date_value in ('2026-09-21', '2026-09-22', '2026-09-23', '2026-09-24')
    )
    record = {'code': '000001', 'date': '2026-09-25', 'price': 10.2}

    signal = StockRealtimeService._analyze_signal(record, 5, 1.01)

    assert signal is not None
    assert signal['signal'] == '买入'
    assert signal['ma'] == 10.04  # (10.0 * 4 + 10.2) / 5


def test_analyze_signal_skips_without_enough_history(patch_history) -> None:
    _, daily_rows = patch_history
    daily_rows.append({'date': '2026-09-24', 'close': 10.0})
    record = {'code': '000001', 'date': '2026-09-25', 'price': 10.2}

    assert StockRealtimeService._analyze_signal(record, 5, 1.01) is None


def test_history_uses_realtime_snapshots_as_fallback(patch_history) -> None:
    realtime_rows, _ = patch_history
    realtime_rows.extend([
        ('2026-09-24', 10.0),
        ('2026-09-23', 10.0),
        ('2026-09-22', 10.0),
        ('2026-09-21', 10.0),
    ])

    history = StockRealtimeService._load_history_closes('000001', before_date='2026-09-25', limit=4)

    assert history == [
        ('2026-09-21', 10.0),
        ('2026-09-22', 10.0),
        ('2026-09-23', 10.0),
        ('2026-09-24', 10.0),
    ]


def test_history_prefers_stock_day_over_realtime_snapshot(patch_history) -> None:
    realtime_rows, daily_rows = patch_history
    realtime_rows.append(('2026-09-24', 9.0))
    daily_rows.append({'date': '2026-09-24', 'close': 10.0})

    history = StockRealtimeService._load_history_closes('000001', before_date='2026-09-25', limit=4)

    assert history == [('2026-09-24', 10.0)]


def test_history_ignores_invalid_prices(patch_history) -> None:
    realtime_rows, daily_rows = patch_history
    realtime_rows.append(('2026-09-24', None))
    daily_rows.append({'date': '2026-09-23', 'close': float('nan')})

    assert StockRealtimeService._load_history_closes('000001', before_date='2026-09-25', limit=4) == []
