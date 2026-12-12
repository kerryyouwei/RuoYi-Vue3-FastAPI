import asyncio
from datetime import date as date_type
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.vo import PageModel
from config.database import DataSourceRegistry
from exceptions.exception import ServiceException
from module_stock.dao.multi_factor_cache_dao import MultiFactorCacheDao
from module_stock.entity.do.multi_factor_do import MultiFactorKlineCache
from module_stock.entity.vo.stock_day_vo import (
    StockDayImportModel,
    StockDayImportResultModel,
    StockDayModel,
    StockDayQueryModel,
)
from utils.log_util import logger
from utils.page_util import PageUtil

if TYPE_CHECKING:
    import pandas as pd

# Baostock调用超时(秒)
_BS_CALL_TIMEOUT_SECONDS = 120


def _resolve_bs_code(code: str) -> str:
    """将6位股票代码转为Baostock代码格式。"""
    return f'sh.{code}' if code.startswith(('6', '9')) else f'sz.{code}'


class StockDayService:
    """
    股票日线数据服务层（MySQL multi_factor_kline_cache 表）
    """

    @classmethod
    async def get_stock_day_list(cls, query: StockDayQueryModel) -> PageModel[StockDayModel]:
        async with DataSourceRegistry.session() as db:
            return await cls._fetch_stock_day_list(db, query)

    @classmethod
    async def import_stock_day_data(cls, query: StockDayImportModel) -> StockDayImportResultModel:
        async with DataSourceRegistry.session() as db:
            return await cls._import_stock_day_data(db, query)

    @staticmethod
    async def _fetch_stock_day_list(db: AsyncSession, query: StockDayQueryModel) -> PageModel[StockDayModel]:
        start = query.start.isoformat()
        end = query.end.isoformat()

        try:
            stmt = (
                select(MultiFactorKlineCache)
                .where(
                    MultiFactorKlineCache.pure_code == query.code,
                    MultiFactorKlineCache.trade_date >= query.start,
                    MultiFactorKlineCache.trade_date <= query.end,
                )
                .order_by(MultiFactorKlineCache.trade_date)
            )
            rows = list((await db.execute(stmt)).scalars().all())
        except Exception as exc:
            raise ServiceException(message='MySQL股票日线数据查询失败') from exc

        if not rows:
            raise ServiceException(
                message=f'未查询到股票{query.code}在{start}至{end}的日线数据，请先导入数据或运行策略选股回补K线缓存'
            )

        stock_day_list = [StockDayService._build_stock_day_model(row) for row in rows]
        return PageUtil.get_page_obj(stock_day_list, query.page_num, query.page_size)

    @staticmethod
    async def _import_stock_day_data(db: AsyncSession, query: StockDayImportModel) -> StockDayImportResultModel:
        # 复用策略选股的Baostock数据服务，避免重复实现登录/查询/数值清洗
        from module_stock.service.baostock_data_service import (  # noqa: PLC0415
            _bs_query_to_df,
            _ensure_login,
            _to_decimal,
        )

        start = query.start.isoformat()
        end = query.end.isoformat()
        bs_code = _resolve_bs_code(query.code)

        try:
            import baostock as bs  # noqa: PLC0415
        except ImportError as exc:
            raise ServiceException(message='baostock未安装，无法导入股票日线数据') from exc

        def _query() -> 'pd.DataFrame':
            rs = bs.query_history_k_data_plus(
                bs_code,
                'date,code,open,high,low,close,volume,amount',
                start_date=start,
                end_date=end,
                frequency='d',
                adjustflag='2',
            )
            return _bs_query_to_df(rs)

        try:
            await _ensure_login()
            data_frame = await asyncio.wait_for(asyncio.to_thread(_query), timeout=_BS_CALL_TIMEOUT_SECONDS)
        except asyncio.TimeoutError as exc:
            raise ServiceException(message=f'从Baostock获取股票{query.code}日线数据超时') from exc
        except Exception as exc:
            raise ServiceException(message=f'从Baostock获取股票{query.code}日线数据失败') from exc

        if data_frame is None or getattr(data_frame, 'empty', True):
            raise ServiceException(message=f'未从Baostock获取到股票{query.code}在{start}至{end}的数据')

        records: list[MultiFactorKlineCache] = []
        for _, row in data_frame.iterrows():
            if not row.get('date'):
                continue
            records.append(MultiFactorKlineCache(
                code=bs_code,
                pure_code=query.code,
                trade_date=date_type.fromisoformat(str(row['date'])[:10]),
                open=_to_decimal(row.get('open')),
                high=_to_decimal(row.get('high')),
                low=_to_decimal(row.get('low')),
                close=_to_decimal(row.get('close')),
                volume=_to_decimal(row.get('volume')),
                amount=_to_decimal(row.get('amount')),
            ))

        if not records:
            raise ServiceException(message=f'未从Baostock获取到股票{query.code}在{start}至{end}的有效数据')

        # 统计新增/更新数量：写入前先查已有日期
        try:
            existing_rows = await db.execute(
                select(MultiFactorKlineCache.trade_date).where(
                    MultiFactorKlineCache.code == bs_code,
                    MultiFactorKlineCache.trade_date >= query.start,
                    MultiFactorKlineCache.trade_date <= query.end,
                )
            )
            existing_dates = set(existing_rows.scalars().all())
            inserted_count = sum(1 for record in records if record.trade_date not in existing_dates)
            updated_count = len(records) - inserted_count
            await MultiFactorCacheDao.upsert_kline(db, records)
            await db.commit()
        except Exception as exc:
            await db.rollback()
            logger.exception('股票日线数据写入MySQL失败')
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
    def _build_stock_day_model(record: MultiFactorKlineCache) -> StockDayModel:
        return StockDayModel(
            date=record.trade_date,
            code=str(record.pure_code),
            open=float(record.open or 0),
            high=float(record.high or 0),
            low=float(record.low or 0),
            close=float(record.close or 0),
            volume=float(record.volume or 0),
            amount=float(record.amount or 0),
        )
