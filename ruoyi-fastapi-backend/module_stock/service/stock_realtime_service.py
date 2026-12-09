"""收盘后实时行情采集与 Jk MA5 突破信号分析服务。"""

import math
from datetime import date as date_type
from datetime import datetime, timedelta
from typing import Any

import anyio

from exceptions.exception import ServiceException
from module_stock.dao.market_data_dao import MarketDataDao
from utils.log_util import logger
from utils.time_util import TimezoneUtil

_DATE_COLUMN_CANDIDATES = ('date', 'datetime', 'trade_date')
_PRICE_COLUMN_CANDIDATES = ('price', 'close', 'last_price', 'now')
_PRE_CLOSE_COLUMN_CANDIDATES = ('pre_close', 'yesterday_close', 'preclose', 'last_close')

TDX_HOSTS = ('shtdx.gtjas.com', 'sztdx.gtjas.com', 'jstdx.gtjas.com')
TDX_PORT = 7709


class StockRealtimeService:
    """
    股票实时行情采集与 MA5 突破信号服务

    每个交易日收盘后调用 TDX 行情接口采集快照并写入 MySQL stock_realtime 表，
    再结合历史日线计算 MA 均线，按 Jk 突破规则生成交易信号并以日志方式打印。
    """

    @classmethod
    async def collect_and_signal(
        cls,
        codes: list[str],
        package: str = 'tdx',
        ma_period: int = 5,
        breakout_ratio: float = 1.01,
    ) -> dict[str, Any]:
        """采集实时行情、写入MySQL并分析MA突破信号（阻塞逻辑在线程池中执行）。"""
        return await anyio.to_thread.run_sync(
            cls._collect_and_signal, list(codes), package, ma_period, breakout_ratio
        )

    @classmethod
    async def fetch_realtime(cls, codes: list[str]) -> list[dict[str, Any]]:
        """直连 TDX 行情服务器批量获取标准化实时行情。"""
        return await anyio.to_thread.run_sync(cls._fetch_realtime_sync, list(codes))

    @staticmethod
    def _fetch_realtime_rows(codes: list[str]) -> dict[str, dict[str, Any]]:
        """按主备顺序获取原始实时行情，返回 code 到原始行的映射。"""
        if not codes:
            return {}
        try:
            from QUANTAXIS.QAFetch.QATdx import QA_fetch_get_stock_realtime  # noqa: PLC0415
        except ImportError as exc:
            logger.bind(codes=codes).warning(f'未安装 QUANTAXIS，无法获取实时行情：{exc}')
            return {}

        results: dict[str, dict[str, Any]] = {}
        remaining = [str(code).strip() for code in codes if str(code).strip()]
        for host in TDX_HOSTS:
            if not remaining:
                break
            try:
                frame = QA_fetch_get_stock_realtime(code=remaining, ip=host, port=TDX_PORT)
            except Exception as exc:
                logger.bind(host=host, port=TDX_PORT, remaining=remaining).warning(
                    f'行情源 {host}:{TDX_PORT} 获取实时行情失败：{exc}'
                )
                continue
            if frame is None or frame.empty:
                logger.bind(host=host, remaining=remaining).warning(f'行情源 {host}:{TDX_PORT} 返回空行情，切换下一源')
                continue

            for row in frame.reset_index().to_dict(orient='records'):
                code = str(row.get('code') or '').strip()
                if code not in remaining or code in results:
                    continue
                quote = StockRealtimeService._extract_realtime_quote(row)
                if quote is None or quote['price'] <= 0:
                    logger.bind(code=code, host=host).warning('实时价无效，尝试下一行情源')
                    continue
                results[code] = row
                remaining.remove(code)

        return results

    @staticmethod
    def _fetch_realtime_sync(codes: list[str]) -> list[dict[str, Any]]:
        """按主备顺序尝试 TDX 行情源，尽量补齐所有标的。"""
        rows_by_code = StockRealtimeService._fetch_realtime_rows(codes)
        results: dict[str, dict[str, Any]] = {}
        for code, row in rows_by_code.items():
            record = StockRealtimeService._extract_realtime_quote(row)
            if record is None or record['price'] <= 0:
                logger.bind(code=code).warning('实时价无效，视为无效行情')
                continue
            results[code] = record
        return list(results.values())

    @staticmethod
    def _extract_realtime_quote(row: dict[str, Any]) -> dict[str, Any] | None:
        """将 TDX 实时行情行标准化为 code/price/volume/snapshot_time。"""
        code = str(row.get('code') or '').strip()
        if not code:
            return None
        price = StockRealtimeService._clean_float(
            StockRealtimeService._first_present(row, _PRICE_COLUMN_CANDIDATES)
        )
        if price is None:
            return None
        volume = StockRealtimeService._clean_float(
            StockRealtimeService._first_present(row, ('volume', 'vol'))
        )
        snapshot_time = StockRealtimeService._first_present(row, ('datetime', 'servertime'))
        if snapshot_time is None:
            snapshot_time = datetime.now(TimezoneUtil.get_app_timezone()).isoformat(timespec='seconds')
        elif isinstance(snapshot_time, datetime):
            snapshot_time = snapshot_time.isoformat(timespec='seconds')
        elif isinstance(snapshot_time, date_type):
            snapshot_time = snapshot_time.isoformat()
        else:
            snapshot_time = str(snapshot_time).strip()

        return {
            'code': code,
            'price': price,
            'volume': volume if volume is not None else 0.0,
            'snapshot_time': snapshot_time,
        }

    @staticmethod
    def _collect_and_signal(
        codes: list[str], package: str, ma_period: int, breakout_ratio: float
    ) -> dict[str, Any]:
        if package != 'tdx':
            raise ServiceException(message='实时行情采集仅支持tdx数据源')

        if not codes:
            raise ServiceException(message='实时行情采集标的列表为空')

        rows_by_code = StockRealtimeService._fetch_realtime_rows(codes)
        if not rows_by_code:
            message = f'未获取到股票{codes}的实时行情，可能是非交易日或行情源不可用'
            logger.bind(codes=codes, package=package).warning(message)
            return {'fetched_count': 0, 'saved_count': 0, 'signals': [], 'message': message}

        rows = list(rows_by_code.values())
        fallback_date = datetime.now(TimezoneUtil.get_app_timezone()).date().isoformat()
        saved_records: list[dict[str, Any]] = []
        for row in rows:
            record = StockRealtimeService._extract_realtime_record(row, fallback_date=fallback_date)
            if record is None:
                logger.bind(package=package).warning(f'实时行情记录缺少代码或最新价字段，已跳过：{row}')
                continue
            saved_records.append(record)

        try:
            saved_count = MarketDataDao.upsert_stock_realtime(saved_records)
        except Exception as exc:
            raise ServiceException(message=f'股票实时行情写入MySQL失败：{exc}') from exc

        signals: list[dict[str, Any]] = []
        for record in saved_records:
            signal = StockRealtimeService._analyze_signal(record, ma_period, breakout_ratio)
            if signal is not None:
                signals.append(signal)

        message = f'实时行情采集完成，共获取{len(rows)}条，写入{saved_count}条，产出MA{ma_period}信号{len(signals)}条'
        logger.bind(codes=codes, package=package).info(message)
        return {
            'fetched_count': len(rows),
            'saved_count': saved_count,
            'signals': signals,
            'message': message,
        }

    @staticmethod
    def _extract_realtime_record(row: dict[str, Any], fallback_date: str) -> dict[str, Any] | None:
        """从实时行情行记录中提取标准化的快照字段。"""
        code = str(row.get('code') or '').strip()
        if not code:
            return None
        price = StockRealtimeService._clean_float(
            StockRealtimeService._first_present(row, _PRICE_COLUMN_CANDIDATES)
        )
        if price is None:
            return None

        record: dict[str, Any] = {
            'code': code,
            'date': StockRealtimeService._normalize_date(
                StockRealtimeService._first_present(row, _DATE_COLUMN_CANDIDATES), fallback_date=fallback_date
            ),
            'price': price,
            'update_time': datetime.now(TimezoneUtil.get_app_timezone()).isoformat(timespec='seconds'),
        }
        for field in ('open', 'high', 'low'):
            value = StockRealtimeService._clean_float(row.get(field))
            if value is not None:
                record[field] = value
        pre_close = StockRealtimeService._clean_float(
            StockRealtimeService._first_present(row, _PRE_CLOSE_COLUMN_CANDIDATES)
        )
        if pre_close is not None:
            record['pre_close'] = pre_close
        volume = StockRealtimeService._clean_float(StockRealtimeService._first_present(row, ('volume', 'vol')))
        if volume is not None:
            record['volume'] = volume
        amount = StockRealtimeService._clean_float(row.get('amount'))
        if amount is not None:
            record['amount'] = amount
        return record

    @staticmethod
    def _analyze_signal(
        record: dict[str, Any],
        ma_period: int,
        breakout_ratio: float,
    ) -> dict[str, Any] | None:
        """结合历史收盘价与实时收盘价计算均线并评估 Jk 突破规则。"""
        code = record['code']
        close = float(record['price'])
        history = StockRealtimeService._load_history_closes(
            code, before_date=record['date'], limit=ma_period - 1
        )
        if len(history) < ma_period - 1:
            logger.bind(code=code, date=record['date']).warning(
                f'股票{code}历史收盘价不足{ma_period - 1}个（当前{len(history)}个），跳过MA{ma_period}信号计算'
            )
            return None

        ma_value = round((sum(close for _, close in history) + close) / ma_period, 4)
        signal, reason = StockRealtimeService._evaluate_signal(close, ma_value, ma_period, breakout_ratio)
        payload = {
            'code': code,
            'date': record['date'],
            'signal': signal,
            'close': close,
            'ma_period': ma_period,
            'ma': ma_value,
            'reason': reason,
        }
        logger.bind(code=code, date=record['date'], signal=signal).info(
            f'📈 Jk策略交易信号: code={code}, date={record["date"]}, signal={signal}, '
            f'close={close:.2f}, MA{ma_period}={ma_value:.4f}, reason={reason}'
        )
        return payload

    @staticmethod
    def _evaluate_signal(close: float, ma_value: float, ma_period: int, breakout_ratio: float) -> tuple[str, str]:
        """按 Jk MA 突破规则评估信号。"""
        if close > breakout_ratio * ma_value:
            return '买入', f'收盘价{close:.2f}高于MA{ma_period}({ma_value:.4f})超过{(breakout_ratio - 1) * 100:.0f}%'
        if close < ma_value:
            return '卖出', f'收盘价{close:.2f}低于MA{ma_period}({ma_value:.4f})'
        return '持有', f'收盘价{close:.2f}未突破MA{ma_period}({ma_value:.4f})阈值'

    @staticmethod
    def _load_history_closes(code: str, *, before_date: str, limit: int) -> list[tuple[str, float]]:
        """stock_day 日线优先，stock_realtime 已采集快照作为日线缺失兜底。"""
        closes: dict[str, float] = {}

        try:
            realtime_closes = {
                document_date: price
                for document_date, price in MarketDataDao.realtime_history_closes(code, before_date, limit)
                if document_date and price is not None
            }
            closes.update(realtime_closes)
        except Exception as exc:
            logger.bind(code=code).warning(f'股票{code}读取stock_realtime历史快照失败：{exc}')

        try:
            snapshot_date = date_type.fromisoformat(before_date)
            start_date = (snapshot_date - timedelta(days=60)).isoformat()
            end_date = (snapshot_date - timedelta(days=1)).isoformat()
            for row in MarketDataDao.fetch_daily_kline(code, start_date, end_date):
                row_date = str(row['date'])[:10]
                row_close = StockRealtimeService._clean_float(row['close'])
                if row_date and row_close is not None:
                    closes[row_date] = row_close  # 日线数据优先，覆盖实时快照兜底值
        except Exception as exc:
            logger.bind(code=code).warning(f'股票{code}读取stock_day日线数据失败：{exc}')

        return sorted(closes.items())[-limit:]

    @staticmethod
    def _first_present(row: dict[str, Any], names: tuple[str, ...]) -> Any:
        """按候选字段名顺序取第一个存在的值。"""
        for name in names:
            if name in row:
                return row[name]
        return None

    @staticmethod
    def _clean_float(value: Any) -> float | None:
        """将任意值安全转换为有限浮点数。"""
        if value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) else None

    @staticmethod
    def _normalize_date(value: Any, fallback_date: str) -> str:
        """将行情源日期值标准化为 ISO 日期字符串。"""
        if value is None:
            return fallback_date
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date_type):
            return value.isoformat()
        text = str(value).strip()
        if not text or text.lower() in {'nan', 'none', 'nat'}:
            return fallback_date
        try:
            return date_type.fromisoformat(text[:10]).isoformat()
        except ValueError:
            return fallback_date
