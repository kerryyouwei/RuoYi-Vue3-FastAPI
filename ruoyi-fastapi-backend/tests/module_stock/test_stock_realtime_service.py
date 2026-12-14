import math

import pandas as pd

from module_stock.service.stock_realtime_service import StockRealtimeService


def _snapshot_loader(docs):
    """构造实时快照历史加载器：返回(日期, 价格)列表。"""

    def _load(code, before_date, limit):
        return [(doc['date'], doc['price']) for doc in docs if doc['date'] < before_date][-limit:]

    return _load


def _kline_loader(frame):
    """构造日线历史加载器：返回(日期, 收盘价)列表。"""

    def _load(code, start, end):
        if frame is None:
            return []
        result = []
        for _, row in frame.iterrows():
            close = float(row['close'])
            if math.isfinite(close):
                result.append((str(row['date'])[:10], close))
        return result

    return _load


def test_extract_record_normalizes_vol_and_date():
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

    signal = StockRealtimeService._analyze_signal(
        record, 5, 1.01, snapshot_loader=_snapshot_loader([]), kline_loader=_kline_loader(frame)
    )

    assert signal is not None
    assert signal['signal'] == '买入'
    assert signal['ma'] == 10.04  # (10.0 * 4 + 10.2) / 5


def test_analyze_signal_skips_without_enough_history(patch_history) -> None:
    _, daily_rows = patch_history
    daily_rows.append({'date': '2026-09-24', 'close': 10.0})
    record = {'code': '000001', 'date': '2026-09-25', 'price': 10.2}

    signal = StockRealtimeService._analyze_signal(
        record, 5, 1.01, snapshot_loader=_snapshot_loader([]), kline_loader=_kline_loader(frame)
    )

    assert signal is None


def test_history_uses_realtime_snapshots_as_fallback(patch_history) -> None:
    realtime_rows, _ = patch_history
    realtime_rows.extend([
        ('2026-09-24', 10.0),
        ('2026-09-23', 10.0),
        ('2026-09-22', 10.0),
        ('2026-09-21', 10.0),
    ])

    history = StockRealtimeService._load_history_closes(
        '000001',
        before_date='2026-09-25',
        limit=4,
        snapshot_loader=_snapshot_loader(docs),
        kline_loader=_kline_loader(None),
    )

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

    history = StockRealtimeService._load_history_closes(
        '000001',
        before_date='2026-09-25',
        limit=4,
        snapshot_loader=_snapshot_loader(docs),
        kline_loader=_kline_loader(frame),
    )

    assert history == [('2026-09-24', 10.0)]


def test_history_ignores_invalid_prices():
    docs = [{'date': '2026-09-24', 'price': None}]
    frame = pd.DataFrame({'date': ['2026-09-23'], 'close': [float('nan')]})

    history = StockRealtimeService._load_history_closes(
        '000001',
        before_date='2026-09-25',
        limit=4,
        snapshot_loader=_snapshot_loader(docs),
        kline_loader=_kline_loader(frame),
    )

    assert history == []
