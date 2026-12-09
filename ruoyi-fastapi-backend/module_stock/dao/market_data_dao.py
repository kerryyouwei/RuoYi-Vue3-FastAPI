"""股票、指数与实时行情 MySQL 数据访问层。"""

from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from datetime import date as date_type
from typing import TYPE_CHECKING, Any

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from config.database import DataSourceRegistry
from module_stock.entity.do.market_data_do import IndexDay, StockDay, StockList, StockRealtime

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine


def _parse_date(value: Any) -> date_type:
    """把 ISO 字符串、datetime 或 date 转换为数据库日期。"""
    if isinstance(value, date_type):
        return value
    text = str(value or '').strip()
    if not text:
        raise ValueError('行情日期不能为空')
    return date_type.fromisoformat(text[:10])


@contextmanager
def _market_session() -> Iterator[Session]:
    """创建同步 MySQL 会话，方法内部提交、异常时回滚。"""
    engine: Engine = DataSourceRegistry.get_sync_engine()
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


class MarketDataDao:
    """行情表读写入口，阻塞方法在线程池中调用。"""

    # ------------------------------------------------------------------ stock list
    @staticmethod
    def fetch_stock_list(
        code: str | None = None, name: str | None = None, sse: str | None = None
    ) -> list[dict[str, Any]]:
        with _market_session() as db:
            stmt = select(StockList).order_by(StockList.code)
            if code:
                stmt = stmt.where(StockList.code.contains(code))
            if name:
                stmt = stmt.where(StockList.name.contains(name))
            if sse:
                stmt = stmt.where(StockList.sse == sse.lower())
            rows = db.scalars(stmt).all()
            return [
                {
                    'code': row.code,
                    'name': row.name,
                    'sse': row.sse or '',
                    'ipoDate': row.ipo_date.isoformat() if row.ipo_date else None,
                    'outDate': row.out_date.isoformat() if row.out_date else None,
                    'status': row.status,
                }
                for row in rows
            ]

    @staticmethod
    def get_stock_names(codes: list[str]) -> dict[str, str]:
        """按代码批量查询股票名称，优先返回与代码市场前缀一致的记录。"""
        unique_codes = list(dict.fromkeys(code for code in codes if code))
        if not unique_codes:
            return {}

        def preferred_market(code: str) -> str:
            if code.startswith(('6', '5', '9')):
                return 'sh'
            if code.startswith(('0', '1', '2', '3')):
                return 'sz'
            if code.startswith(('4', '8')):
                return 'bj'
            return ''

        with _market_session() as db:
            rows = db.execute(
                select(StockList.code, StockList.name, StockList.sse).where(StockList.code.in_(unique_codes))
            ).all()
            result: dict[str, str] = {}
            for row in rows:
                if not row.name:
                    continue
                if row.sse == preferred_market(row.code):
                    result[row.code] = row.name
            for row in rows:
                if row.name and row.code not in result:
                    result[row.code] = row.name
            return result

    @staticmethod
    def upsert_stock_list(records: list[dict[str, Any]]) -> tuple[int, int]:
        """按 (code, sse) 保存股票列表，返回新增与更新数量。"""
        if not records:
            return 0, 0
        with _market_session() as db:
            codes = [str(record['code']) for record in records]
            existing_rows = db.scalars(
                select(StockList).where(StockList.code.in_(codes))
            ).all()
            existing = {
                (row.code, (row.sse or '').lower()): row
                for row in existing_rows
            }
            inserted = 0
            updated = 0
            for record in records:
                code = str(record['code'])
                sse = str(record.get('sse') or '').lower()
                values = {
                    'code': code,
                    'name': str(record.get('name') or ''),
                    'sse': sse or None,
                    'ipo_date': _parse_date(record['ipoDate']) if record.get('ipoDate') else (
                        _parse_date(record['ipo_date']) if record.get('ipo_date') else None
                    ),
                    'out_date': _parse_date(record['outDate']) if record.get('outDate') else (
                        _parse_date(record['out_date']) if record.get('out_date') else None
                    ),
                    'status': str(record.get('status') or '1'),
                }
                row = existing.get((code, sse))
                if row is None:
                    db.add(StockList(**values))
                    inserted += 1
                else:
                    for key, value in values.items():
                        setattr(row, key, value)
                    updated += 1
            db.flush()
            return inserted, updated

    # ------------------------------------------------------------------ daily kline
    @staticmethod
    def fetch_daily_kline(
        code: str, start: str | date_type, end: str | date_type, *, index: bool = False
    ) -> list[dict[str, Any]]:
        """按代码和日期范围读取日线。"""
        model = IndexDay if index else StockDay
        with _market_session() as db:
            rows = db.scalars(
                select(model)
                .where(model.code == code, model.date >= _parse_date(start), model.date <= _parse_date(end))
                .order_by(model.date)
            ).all()
            return [
                {
                    'date': row.date,
                    'code': row.code,
                    'open': float(row.open),
                    'high': float(row.high),
                    'low': float(row.low),
                    'close': float(row.close),
                    'volume': float(row.vol),
                    'amount': float(row.amount) if row.amount is not None else None,
                }
                for row in rows
            ]

    @staticmethod
    def fetch_daily_frame(code: str, start: str, end: str, *, index: bool = False) -> pd.DataFrame | None:
        """返回 Backtrader 策略使用的日线 DataFrame。"""

        rows = MarketDataDao.fetch_daily_kline(code, start, end, index=index)
        if not rows:
            return None
        frame = pd.DataFrame(rows)
        frame['datetime'] = pd.to_datetime(frame['date'])
        frame = frame.set_index('datetime')
        columns = ['open', 'high', 'low', 'close', 'volume']
        frame[columns] = frame[columns].apply(pd.to_numeric, errors='coerce')
        frame = frame.dropna(subset=columns)
        return frame[columns].sort_index() if not frame.empty else None

    @staticmethod
    def latest_daily_close(code: str, end: str | date_type) -> float | None:
        """读取指定日期前最新日线收盘价。"""
        with _market_session() as db:
            row = db.scalars(
                select(StockDay)
                .where(StockDay.code == code, StockDay.date <= _parse_date(end))
                .order_by(StockDay.date.desc())
                .limit(1)
            ).first()
            return float(row.close) if row else None

    @staticmethod
    def upsert_daily_kline(records: Iterable[Mapping[str, Any]], *, index: bool = False) -> tuple[int, int]:
        """按 (code, date) 保存日线，返回新增与更新数量。"""
        normalized = list(records)
        if not normalized:
            return 0, 0
        model = IndexDay if index else StockDay
        with _market_session() as db:
            codes = list({str(record['code']) for record in normalized})
            dates = [_parse_date(record['date']) for record in normalized]
            rows = db.scalars(
                select(model).where(model.code.in_(codes), model.date.in_(dates))
            ).all()
            existing = {(row.code, row.date): row for row in rows}
            inserted = 0
            updated = 0
            for raw in normalized:
                values = {
                    'code': str(raw['code']),
                    'date': _parse_date(raw['date']),
                    'open': raw['open'],
                    'high': raw['high'],
                    'low': raw['low'],
                    'close': raw['close'],
                    'vol': raw['vol'],
                    'amount': raw.get('amount'),
                    'date_stamp': raw.get('date_stamp'),
                    'time_stamp': raw.get('time_stamp'),
                }
                row = existing.get((values['code'], values['date']))
                if row is None:
                    db.add(model(**values))
                    inserted += 1
                else:
                    for key, value in values.items():
                        setattr(row, key, value)
                    updated += 1
            db.flush()
            return inserted, updated

    # ------------------------------------------------------------------ realtime
    @staticmethod
    def latest_realtime_price(code: str, on_date: str | date_type | None = None) -> float | None:
        """读取当日或最新实时快照价格。"""
        with _market_session() as db:
            stmt = select(StockRealtime).where(StockRealtime.code == code)
            if on_date is not None:
                stmt = stmt.where(StockRealtime.date == _parse_date(on_date))
            else:
                stmt = stmt.order_by(StockRealtime.date.desc())
            row = db.scalars(stmt.limit(1)).first()
            return float(row.price) if row else None

    @staticmethod
    def realtime_history_closes(
        code: str, before_date: str | date_type, limit: int
    ) -> list[tuple[str, float]]:
        """读取指定日期之前的实时快照价格，按日期倒序。"""
        with _market_session() as db:
            rows = db.execute(
                select(StockRealtime.date, StockRealtime.price)
                .where(StockRealtime.code == code, StockRealtime.date < _parse_date(before_date))
                .order_by(StockRealtime.date.desc())
                .limit(limit)
            ).all()
            return [(row.date.isoformat(), float(row.price)) for row in rows]

    @staticmethod
    def upsert_stock_realtime(records: list[dict[str, Any]]) -> int:
        """按 (code, date) 保存实时快照，返回保存数量。"""
        if not records:
            return 0
        with _market_session() as db:
            dates = [_parse_date(record['date']) for record in records]
            codes = list({str(record['code']) for record in records})
            rows = db.scalars(
                select(StockRealtime).where(StockRealtime.code.in_(codes), StockRealtime.date.in_(dates))
            ).all()
            existing = {(row.code, row.date): row for row in rows}
            for raw in records:
                values = {
                    'code': str(raw['code']),
                    'date': _parse_date(raw['date']),
                    'price': raw['price'],
                    'open': raw.get('open'),
                    'high': raw.get('high'),
                    'low': raw.get('low'),
                    'pre_close': raw.get('pre_close'),
                    'volume': raw.get('volume'),
                    'amount': raw.get('amount'),
                    'quote_time': raw.get('update_time'),
                }
                row = existing.get((values['code'], values['date']))
                if row is None:
                    db.add(StockRealtime(**values))
                else:
                    for key, value in values.items():
                        setattr(row, key, value)
            db.flush()
            return len(records)
