import math
from datetime import date as date_type
from typing import Any

import anyio

from common.vo import PageModel
from exceptions.exception import ServiceException
from module_stock.dao.market_data_dao import MarketDataDao
from module_stock.entity.vo.stock_day_vo import (
    StockDayImportModel,
    StockDayImportResultModel,
    StockDayModel,
    StockDayQueryModel,
)
from utils.page_util import PageUtil


class StockDayService:
    """股票日线数据服务层，MySQL为唯一持久化存储。"""

    @classmethod
    async def get_stock_day_list(cls, query: StockDayQueryModel) -> PageModel[StockDayModel]:
        return await anyio.to_thread.run_sync(cls._fetch_stock_day_list, query)

    @classmethod
    async def import_stock_day_data(cls, query: StockDayImportModel) -> StockDayImportResultModel:
        return await anyio.to_thread.run_sync(cls._import_stock_day_data, query)

    @staticmethod
    def _fetch_stock_day_list(query: StockDayQueryModel) -> PageModel[StockDayModel]:
        start = query.start.isoformat()
        end = query.end.isoformat()

        try:
            records = MarketDataDao.fetch_daily_kline(query.code, start, end)
        except Exception as exc:
            raise ServiceException(message='MySQL股票日线数据查询失败') from exc

        if not records:
            raise ServiceException(message=f'未查询到股票{query.code}在{start}至{end}的日线数据')

        stock_day_list = [StockDayService._build_stock_day_model(record) for record in records]
        return PageUtil.get_page_obj(stock_day_list, query.page_num, query.page_size)

    @staticmethod
    def _import_stock_day_data(query: StockDayImportModel) -> StockDayImportResultModel:
        try:
            from QUANTAXIS.QAFetch.QABaostock import QA_fetch_get_stock_day  # noqa: PLC0415
        except ImportError as exc:
            raise ServiceException(message='缺少QUANTAXIS，无法导入股票日线数据') from exc

        start = query.start.isoformat()
        end = query.end.isoformat()

        try:
            data_frame = QA_fetch_get_stock_day(query.code, start, end, if_fq='01')
        except Exception as exc:
            raise ServiceException(message=f'从Baostock获取股票{query.code}日线数据失败') from exc

        if data_frame is None or data_frame.empty:
            raise ServiceException(message=f'未从Baostock获取到股票{query.code}在{start}至{end}的数据')

        if 'code' not in data_frame.columns or 'date' not in data_frame.columns:
            raise ServiceException(message='Baostock返回数据缺少code或date字段')

        try:
            raw_records = data_frame.reset_index(drop=True).to_dict(orient='records')
            records = [StockDayService._normalize_daily_record(record) for record in raw_records]
            inserted_count, updated_count = MarketDataDao.upsert_daily_kline(records, index=False)
        except Exception as exc:
            raise ServiceException(message='股票日线数据写入MySQL失败') from exc

        fetched_count = len(records)
        message = (
            f'股票{query.code}从{start}至{end}的数据导入MySQL完成，'
            f'共获取{fetched_count}条，新增{inserted_count}条，更新{updated_count}条'
        )
        return StockDayImportResultModel(
            code=query.code,
            start=query.start,
            end=query.end,
            fetched_count=fetched_count,
            inserted_count=inserted_count,
            updated_count=updated_count,
            message=message,
        )

    @staticmethod
    def _clean_float(value: Any, *, required: bool = False) -> float | None:
        if value is None:
            if required:
                raise ValueError('日线数据缺少数值字段')
            return None
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            if required:
                raise ValueError('日线数值字段无法转换') from exc
            return None
        if not math.isfinite(number):
            if required:
                raise ValueError('日线数值字段不是有限数字')
            return None
        return number

    @staticmethod
    def _normalize_daily_record(record: dict[str, Any]) -> dict[str, Any]:
        """把Baostock/QUANTAXIS日线行转换为MySQL存储行。"""
        volume_key = 'vol' if 'vol' in record else 'volume'
        if volume_key not in record:
            raise ValueError('日线数据缺少成交量字段')

        values = {
            name: StockDayService._clean_float(record.get(name), required=True)
            for name in ('open', 'high', 'low', 'close', volume_key)
        }
        return {
            'code': str(record['code']).strip(),
            'date': str(record['date'])[:10],
            'open': values['open'],
            'high': values['high'],
            'low': values['low'],
            'close': values['close'],
            'vol': values[volume_key],
            'amount': StockDayService._clean_float(record.get('amount')),
            'date_stamp': StockDayService._clean_float(record.get('date_stamp')),
            'time_stamp': StockDayService._clean_float(record.get('time_stamp')),
        }

    @staticmethod
    def _build_stock_day_model(record: dict[str, Any]) -> StockDayModel:
        record_date = record['date']
        if hasattr(record_date, 'date'):
            record_date = record_date.date()
        record_date = record_date.isoformat() if isinstance(record_date, date_type) else str(record_date)[:10]

        return StockDayModel(
            date=record_date,
            code=str(record['code']),
            open=float(record['open']),
            high=float(record['high']),
            low=float(record['low']),
            close=float(record['close']),
            volume=float(record['volume']),
            amount=float(record.get('amount') or 0),
        )
