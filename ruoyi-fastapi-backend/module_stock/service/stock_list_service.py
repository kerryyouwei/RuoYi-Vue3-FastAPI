import asyncio
from datetime import date as date_type

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from common.vo import PageModel
from config.database import DataSourceRegistry
from exceptions.exception import ServiceException
from module_stock.entity.do.stock_market_do import StockListCache
from module_stock.entity.vo.stock_list_vo import (
    StockListImportResultModel,
    StockListModel,
    StockListQueryModel,
)
from utils.log_util import logger
from utils.page_util import PageUtil


def _resolve_bs_code(code: str) -> str:
    """将6位股票代码转为Baostock代码格式。"""
    return f'sh.{code}' if code.startswith(('6', '9')) else f'sz.{code}'


class StockListService:
    """
    股票列表服务层（MySQL stock_list_cache 表）
    """

    @classmethod
    async def get_stock_list(cls, query: StockListQueryModel) -> PageModel[StockListModel]:
        async with DataSourceRegistry.session() as db:
            return await cls._fetch_stock_list(db, query)

    @classmethod
    async def import_stock_list(cls) -> StockListImportResultModel:
        async with DataSourceRegistry.session() as db:
            return await cls._import_stock_list(db)

    @staticmethod
    async def _fetch_stock_list(db: AsyncSession, query: StockListQueryModel) -> PageModel[StockListModel]:
        try:
            stmt = select(StockListCache)
            if query.code:
                stmt = stmt.where(or_(
                    StockListCache.pure_code.like(f'%{query.code}%'),
                    StockListCache.code.like(f'%{query.code}%'),
                ))
            if query.name:
                stmt = stmt.where(StockListCache.name.like(f'%{query.name}%'))
            if query.sse:
                stmt = stmt.where(func.lower(StockListCache.sse) == query.sse.lower())
            stmt = stmt.order_by(StockListCache.pure_code)
            rows = list((await db.execute(stmt)).scalars().all())
        except Exception as exc:
            raise ServiceException(message='MySQL股票列表查询失败') from exc

        if not rows:
            raise ServiceException(message='未查询到股票列表数据，请先获取数据')

        stock_list = [StockListService._build_stock_list_model(row) for row in rows]
        if not stock_list:
            raise ServiceException(message='未查询到符合条件的股票列表数据')

        return PageUtil.get_page_obj(stock_list, query.page_num, query.page_size)

    @staticmethod
    async def _import_stock_list(db: AsyncSession) -> StockListImportResultModel:
        try:
            import baostock as bs  # noqa: PLC0415
        except ImportError as exc:
            raise ServiceException(message='baostock未安装，无法导入股票列表') from exc

        from module_stock.service.baostock_data_service import _ensure_login  # noqa: PLC0415

        def _query():
            rs = bs.query_stock_basic()
            rows = []
            while rs.error_code == '0' and rs.next():
                rows.append(rs.get_row_data())
            return rows, list(rs.fields)

        try:
            await _ensure_login()
            rows, fields = await asyncio.to_thread(_query)
        except Exception as exc:
            raise ServiceException(message=f'从Baostock获取股票列表失败：{exc}') from exc

        if not rows:
            raise ServiceException(message='未从Baostock获取到股票列表数据')

        field_index = {field: idx for idx, field in enumerate(fields)}

        def _field(row: list[str], name: str) -> str:
            idx = field_index.get(name)
            return str(row[idx]).strip() if idx is not None and idx < len(row) else ''

        try:
            inserted_count = 0
            updated_count = 0
            for row in rows:
                bs_code = _field(row, 'code')
                pure_code = bs_code.split('.')[-1]
                if not pure_code or len(pure_code) != 6:
                    continue
                sse = bs_code.split('.')[0] if '.' in bs_code else _resolve_bs_code(pure_code).split('.')[0]
                ipo_text = _field(row, 'ipoDate')
                out_text = _field(row, 'outDate')
                status = _field(row, 'status') or '1'

                existing = await db.execute(
                    select(StockListCache).where(StockListCache.pure_code == pure_code)
                )
                cache_row = existing.scalars().first()
                if cache_row is None:
                    cache_row = StockListCache(
                        code=bs_code,
                        pure_code=pure_code,
                        name=_field(row, 'code_name') or None,
                        sse=sse or 'sz',
                        ipo_date=date_type.fromisoformat(ipo_text[:10]) if ipo_text else None,
                        out_date=date_type.fromisoformat(out_text[:10]) if out_text else None,
                        status='0' if status in {'0', '0.0'} else '1',
                    )
                    db.add(cache_row)
                    inserted_count += 1
                else:
                    cache_row.code = bs_code
                    cache_row.name = _field(row, 'code_name') or cache_row.name
                    cache_row.sse = sse or cache_row.sse
                    if ipo_text:
                        cache_row.ipo_date = date_type.fromisoformat(ipo_text[:10])
                    if out_text:
                        cache_row.out_date = date_type.fromisoformat(out_text[:10])
                    cache_row.status = '0' if status in {'0', '0.0'} else '1'
                    updated_count += 1
            await db.commit()
        except ServiceException:
            raise
        except Exception as exc:
            await db.rollback()
            logger.exception('股票列表写入MySQL失败')
            raise ServiceException(message='股票列表写入MySQL失败') from exc

        fetched_count = len(rows)
        message = (
            f'A股股票列表导入MySQL完成，共获取{fetched_count}条，'
            f'新增{inserted_count}条，更新{updated_count}条'
        )
        return StockListImportResultModel(
            fetched_count=fetched_count,
            inserted_count=inserted_count,
            updated_count=updated_count,
            message=message,
        )

    @staticmethod
    def _build_stock_list_model(record: StockListCache) -> StockListModel:
        return StockListModel(
            code=record.pure_code,
            name=record.name or '',
            sse=record.sse,
            ipo_date=record.ipo_date.isoformat() if record.ipo_date else None,
            out_date=record.out_date.isoformat() if record.out_date else None,
            status=record.status,
        )
