from datetime import date
from typing import Any

import pytest

from module_stock.dao.market_data_dao import MarketDataDao
from module_stock.entity.vo.stock_day_vo import StockDayQueryModel
from module_stock.service.stock_day_service import StockDayService


def test_normalize_daily_record_accepts_volume_and_optional_amount() -> None:
    record = {
        'code': '000001',
        'date': '2026-09-25',
        'open': 10.0,
        'high': 11.0,
        'low': 9.5,
        'close': 10.5,
        'volume': 1000.0,
        'amount': 10500.0,
    }

    normalized = StockDayService._normalize_daily_record(record)

    assert normalized['vol'] == 1000.0
    assert normalized['amount'] == 10500.0
    assert normalized['date_stamp'] is None


def test_normalize_daily_record_rejects_nan_required_value() -> None:
    record = {
        'code': '000001',
        'date': '2026-09-25',
        'open': float('nan'),
        'high': 11.0,
        'low': 9.5,
        'close': 10.5,
        'volume': 1000.0,
    }

    with pytest.raises(ValueError, match='日线数值字段不是有限数字'):
        StockDayService._normalize_daily_record(record)


def test_fetch_stock_day_list_pages_mysql_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    rows: list[dict[str, Any]] = [
        {
            'date': date(2026, 9, 1),
            'code': '000001',
            'open': 10.0,
            'high': 11.0,
            'low': 9.5,
            'close': 10.5,
            'volume': 1000.0,
            'amount': 10500.0,
        }
        for _ in range(7)
    ]
    calls: list[dict[str, str]] = []

    def fake_fetch_daily_kline(code: str, start: str, end: str) -> list[dict[str, Any]]:
        calls.append({'code': code, 'start': start, 'end': end})
        return rows

    monkeypatch.setattr(MarketDataDao, 'fetch_daily_kline', fake_fetch_daily_kline)
    page = StockDayService._fetch_stock_day_list(
        StockDayQueryModel(code='000001', start=date(2026, 9, 1), end=date(2026, 9, 10), page_num=2, page_size=3)
    )

    assert calls == [{'code': '000001', 'start': '2026-09-01', 'end': '2026-09-10'}]
    assert page.page_num == 2
    assert page.page_size == 3
    assert page.total == 7
    assert len(page.rows) == 3
    assert page.rows[0].volume == 1000.0
