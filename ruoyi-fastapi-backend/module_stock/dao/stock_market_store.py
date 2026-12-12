"""股票行情MySQL存储层（原MongoDB/QUANTAXIS数据访问的MySQL替代）。

供回测、模拟盘、实时行情采集等运行在线程池中的同步逻辑使用，
统一通过 DataSourceRegistry.get_sync_engine() 获取同步引擎读写：

- multi_factor_kline_cache  股票日线缓存（与策略选股/数据获取共用）
- index_day_cache           指数日线缓存
- stock_realtime_snapshot   实时行情快照
- stock_list_cache          A股股票列表缓存
"""

import threading
from contextlib import contextmanager
from datetime import date
from typing import Any

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from config.database import DataSourceRegistry
from module_stock.entity.do.multi_factor_do import MultiFactorKlineCache
from module_stock.entity.do.stock_market_do import IndexDayCache, StockListCache, StockRealtimeSnapshot

# Baostock同步登录状态（与异步服务独立，回测线程池内直接调用）
_BS_LOCK = threading.Lock()
_BS_LOGGED_IN = False


def _resolve_bs_code(code: str, index: bool = False) -> str:
    """将6位代码转为Baostock代码格式；指数按中证(00)/国证(39)前缀区分沪深。"""
    if index:
        prefix = 'sz' if code.startswith('39') else 'sh'
        return f'{prefix}.{code}'
    return f'sh.{code}' if code.startswith(('6', '9')) else f'sz.{code}'


def _ensure_bs_login() -> None:
    global _BS_LOGGED_IN
    with _BS_LOCK:
        if _BS_LOGGED_IN:
            return
        import baostock as bs  # noqa: PLC0415

        result = bs.login()
        if result.error_code != '0':
            raise RuntimeError(f'Baostock登录失败: {result.error_msg}')
        _BS_LOGGED_IN = True


@contextmanager
def _session():
    """创建同步Session（线程池内使用）。"""
    factory = sessionmaker(bind=DataSourceRegistry.get_sync_engine(), autocommit=False, autoflush=False, expire_on_commit=False)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _to_float(value: Any) -> float | None:
    if value is None or value == '':
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and number not in (float('inf'), float('-inf')) else None


# ============ 日线读取（股票/指数） ============


def load_kline_frame(code: str, start: str, end: str, index: bool = False) -> pd.DataFrame | None:
    """从MySQL日线缓存加载行情，返回datetime索引的 open/high/low/close/volume DataFrame。"""
    model = IndexDayCache if index else MultiFactorKlineCache
    start_date = date.fromisoformat(str(start)[:10])
    end_date = date.fromisoformat(str(end)[:10])
    with _session() as session:
        stmt = (
            select(model.trade_date, model.open, model.high, model.low, model.close, model.volume)
            .where(
                model.pure_code == str(code)[:6],
                model.trade_date >= start_date,
                model.trade_date <= end_date,
            )
            .order_by(model.trade_date)
        )
        rows = session.execute(stmt).all()

    if not rows:
        return None
    frame = pd.DataFrame(rows, columns=['trade_date', 'open', 'high', 'low', 'close', 'volume'])
    frame['datetime'] = pd.to_datetime(frame['trade_date'])
    frame = frame.set_index('datetime')
    columns = ['open', 'high', 'low', 'close', 'volume']
    frame[columns] = frame[columns].apply(pd.to_numeric, errors='coerce')
    frame = frame.dropna(subset=columns)
    return frame[columns].sort_index() if not frame.empty else None


def latest_close(code: str, end_date: str, index: bool = False) -> float | None:
    """读取某日(含)之前最新一根日线的收盘价。"""
    model = IndexDayCache if index else MultiFactorKlineCache
    limit_date = date.fromisoformat(str(end_date)[:10])
    with _session() as session:
        stmt = (
            select(model.close)
            .where(model.pure_code == str(code)[:6], model.trade_date <= limit_date)
            .order_by(model.trade_date.desc())
            .limit(1)
        )
        value = session.execute(stmt).scalars().first()
    return _to_float(value)


def load_closes_before(code: str, before_date: str, limit: int, index: bool = False) -> list[tuple[str, float]]:
    """读取指定日期(不含)之前最近的N个交易日收盘价。"""
    model = IndexDayCache if index else MultiFactorKlineCache
    limit_date = date.fromisoformat(str(before_date)[:10])
    with _session() as session:
        stmt = (
            select(model.trade_date, model.close)
            .where(model.pure_code == str(code)[:6], model.trade_date < limit_date, model.close.is_not(None))
            .order_by(model.trade_date.desc())
            .limit(limit)
        )
        rows = session.execute(stmt).all()
    result = []
    for trade_date, close in rows:
        close_value = _to_float(close)
        if close_value is not None:
            result.append((trade_date.isoformat(), close_value))
    result.reverse()
    return result


# ============ 日线写入 ============


def _upsert_kline_rows(session: Session, model: Any, records: list[dict[str, Any]]) -> int:
    """按(code, trade_date)upsert日线记录，已存在时仅更新非空字段。"""
    if not records:
        return 0
    codes = list({record['code'] for record in records})
    trade_dates = list({record['trade_date'] for record in records})
    existing_rows = session.execute(
        select(model).where(model.code.in_(codes), model.trade_date.in_(trade_dates))
    ).scalars().all()
    existing_map = {(row.code, row.trade_date): row for row in existing_rows}

    update_fields = ('open', 'high', 'low', 'close', 'volume', 'amount')
    written = 0
    for record in records:
        row = existing_map.get((record['code'], record['trade_date']))
        if row is None:
            session.add(model(**record))
        else:
            for field in update_fields:
                value = record.get(field)
                if value is not None:
                    setattr(row, field, value)
        written += 1
    session.flush()
    return written


def persist_kline_frame(code: str, frame: pd.DataFrame, index: bool = False) -> int:
    """将日线DataFrame（datetime索引）写入MySQL缓存，返回写入条数。"""
    if frame is None or frame.empty:
        return 0
    bs_code = _resolve_bs_code(code, index=index)
    model = IndexDayCache if index else MultiFactorKlineCache
    records: list[dict[str, Any]] = []
    for row_date, row in frame.iterrows():
        trade_date = row_date.date() if hasattr(row_date, 'date') else date.fromisoformat(str(row_date)[:10])
        volume = _to_float(row.get('volume'))
        amount = _to_float(row.get('amount'))
        record: dict[str, Any] = {
            'code': bs_code,
            'pure_code': str(code)[:6],
            'trade_date': trade_date,
            'open': _to_float(row.get('open')),
            'high': _to_float(row.get('high')),
            'low': _to_float(row.get('low')),
            'close': _to_float(row.get('close')),
            'volume': volume,
            'amount': amount,
        }
        records.append(record)

    with _session() as session:
        return _upsert_kline_rows(session, model, records)


def backfill_from_baostock(code: str, start: str, end: str, index: bool = False) -> int:
    """从Baostock同步拉取日线并写入MySQL缓存，返回获取条数（失败抛出异常）。"""
    import baostock as bs  # noqa: PLC0415

    _ensure_bs_login()
    bs_code = _resolve_bs_code(code, index=index)
    fields = 'date,code,open,high,low,close,volume,amount'
    rs = bs.query_history_k_data_plus(
        bs_code,
        fields,
        start_date=str(start)[:10],
        end_date=str(end)[:10],
        frequency='d',
        adjustflag='2',
    )
    rows = []
    while rs.error_code == '0' and rs.next():
        rows.append(rs.get_row_data())
    if not rows:
        return 0

    model = IndexDayCache if index else MultiFactorKlineCache
    records: list[dict[str, Any]] = []
    for row in rows:
        row_date = str(row[0])[:10]
        if not row_date:
            continue
        record: dict[str, Any] = {
            'code': bs_code,
            'pure_code': str(code)[:6],
            'trade_date': date.fromisoformat(row_date),
            'open': _to_float(row[2]),
            'high': _to_float(row[3]),
            'low': _to_float(row[4]),
            'close': _to_float(row[5]),
            'volume': _to_float(row[6]),
            'amount': _to_float(row[7]),
        }
        records.append(record)

    with _session() as session:
        return _upsert_kline_rows(session, model, records)


# ============ 实时快照 ============


def load_realtime_prices_before(code: str, before_date: str, limit: int) -> list[tuple[str, float]]:
    """读取指定日期(不含)之前最近的N条实时快照价格（日线缺失时的兜底）。"""
    limit_date = date.fromisoformat(str(before_date)[:10])
    with _session() as session:
        stmt = (
            select(StockRealtimeSnapshot.snap_date, StockRealtimeSnapshot.price)
            .where(
                StockRealtimeSnapshot.code == str(code)[:6],
                StockRealtimeSnapshot.snap_date < limit_date,
                StockRealtimeSnapshot.price.is_not(None),
            )
            .order_by(StockRealtimeSnapshot.snap_date.desc())
            .limit(limit)
        )
        rows = session.execute(stmt).all()
    result = []
    for snap_date, price in rows:
        price_value = _to_float(price)
        if price_value is not None:
            result.append((snap_date.isoformat(), price_value))
    result.reverse()
    return result


def latest_realtime_price(code: str, on_date: str | None = None) -> float | None:
    """读取最新(或指定日期)实时快照价格。"""
    with _session() as session:
        stmt = select(StockRealtimeSnapshot.price).where(StockRealtimeSnapshot.code == str(code)[:6])
        if on_date:
            stmt = stmt.where(StockRealtimeSnapshot.snap_date == date.fromisoformat(str(on_date)[:10]))
        stmt = stmt.order_by(StockRealtimeSnapshot.snap_date.desc()).limit(1)
        value = session.execute(stmt).scalars().first()
    return _to_float(value)


def upsert_realtime_record(record: dict[str, Any]) -> None:
    """按(code, snap_date)upsert实时快照；record需含code/date/price，其余字段可选。"""
    snap_date = date.fromisoformat(str(record['date'])[:10])
    code = str(record['code'])[:6]
    with _session() as session:
        existing = session.execute(
            select(StockRealtimeSnapshot).where(
                StockRealtimeSnapshot.code == code,
                StockRealtimeSnapshot.snap_date == snap_date,
            )
        ).scalars().first()
        if existing is None:
            existing = StockRealtimeSnapshot(code=code, snap_date=snap_date)
            session.add(existing)
        for field in ('price', 'open', 'high', 'low', 'pre_close', 'volume', 'amount'):
            value = _to_float(record.get(field))
            if value is not None:
                setattr(existing, field, value)
        session.flush()


# ============ 股票列表 ============


def load_stock_names(codes: list[str]) -> dict[str, str]:
    """按6位代码批量查询股票名称映射。"""
    pure_codes = [str(code)[:6] for code in codes if code]
    if not pure_codes:
        return {}
    with _session() as session:
        stmt = select(StockListCache.pure_code, StockListCache.name).where(StockListCache.pure_code.in_(pure_codes))
        rows = session.execute(stmt).all()
    return {
        pure_code: str(name).strip()
        for pure_code, name in rows
        if name and str(name).strip().lower() not in {'nan', 'none', ''}
    }
