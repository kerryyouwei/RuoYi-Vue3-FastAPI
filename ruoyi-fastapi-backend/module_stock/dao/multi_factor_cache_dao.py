from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from module_stock.entity.do.multi_factor_do import (
    MultiFactorFinancialCache,
    MultiFactorIndustryCache,
    MultiFactorKlineCache,
)


class MultiFactorCacheDao:
    """多因子本地数据缓存DAO。"""

    _KLINE_UPDATE_FIELDS = ('open', 'high', 'low', 'close', 'pe_ttm', 'pb_mrq', 'turn', 'volume', 'amount')

    # ============ K线缓存 ============

    @staticmethod
    async def get_kline_last_date(db: AsyncSession, code: str) -> date | None:
        """获取某只股票K线缓存中最近的交易日期。"""
        stmt = select(func.max(MultiFactorKlineCache.trade_date)).where(MultiFactorKlineCache.code == code)
        return (await db.execute(stmt)).scalars().first()

    @staticmethod
    async def get_kline_count(db: AsyncSession) -> int:
        stmt = select(func.count(MultiFactorKlineCache.id))
        return (await db.execute(stmt)).scalars().first() or 0

    @staticmethod
    async def load_kline_cache(db: AsyncSession, pure_codes: list[str] | None = None) -> list[MultiFactorKlineCache]:
        """从DB读取K线缓存。"""
        stmt = select(MultiFactorKlineCache)
        if pure_codes:
            stmt = stmt.where(MultiFactorKlineCache.pure_code.in_(pure_codes))
        stmt = stmt.order_by(MultiFactorKlineCache.pure_code, MultiFactorKlineCache.trade_date)
        return list((await db.execute(stmt)).scalars().all())

    @staticmethod
    async def upsert_kline(db: AsyncSession, records: list[MultiFactorKlineCache]) -> int:
        """批量写入K线缓存（同(code, trade_date)已存在时更新非空字段，支持open回补）。"""
        if not records:
            return 0
        # 按(code, trade_date)去重，保留最后一条
        dedup: dict[tuple[str, date], MultiFactorKlineCache] = {}
        for rec in records:
            dedup[(rec.code, rec.trade_date)] = rec
        unique_records = list(dedup.values())

        try:
            codes = list({rec.code for rec in unique_records})
            trade_dates = list({rec.trade_date for rec in unique_records})
            existing_rows = await db.execute(
                select(MultiFactorKlineCache).where(
                    MultiFactorKlineCache.code.in_(codes),
                    MultiFactorKlineCache.trade_date.in_(trade_dates),
                )
            )
            existing_map = {
                (row.code, row.trade_date): row for row in existing_rows.scalars().all()
            }
            written = 0
            new_records: list[MultiFactorKlineCache] = []
            for rec in unique_records:
                row = existing_map.get((rec.code, rec.trade_date))
                if row is None:
                    new_records.append(rec)
                    written += 1
                else:
                    for field in MultiFactorCacheDao._KLINE_UPDATE_FIELDS:
                        value = getattr(rec, field)
                        if value is not None:
                            setattr(row, field, value)
                    written += 1
            if new_records:
                db.add_all(new_records)
            await db.flush()
            return written
        except Exception:
            await db.rollback()
            # 兜底：逐条写入，跳过冲突
            written = 0
            for rec in unique_records:
                try:
                    db.add(rec)
                    await db.flush()
                    written += 1
                except Exception:
                    await db.rollback()
            return written

    @staticmethod
    async def clear_kline_cache(db: AsyncSession) -> None:
        await db.execute(delete(MultiFactorKlineCache))

    # ============ 财务数据缓存 ============

    @staticmethod
    async def load_financial_cache(db: AsyncSession) -> list[MultiFactorFinancialCache]:
        stmt = select(MultiFactorFinancialCache).order_by(MultiFactorFinancialCache.pure_code)
        return list((await db.execute(stmt)).scalars().all())

    @staticmethod
    async def upsert_financial(db: AsyncSession, records: list[MultiFactorFinancialCache]) -> int:
        if not records:
            return 0
        try:
            db.add_all(records)
            await db.flush()
            return len(records)
        except Exception:
            await db.rollback()
            written = 0
            for rec in records:
                try:
                    db.add(rec)
                    await db.flush()
                    written += 1
                except Exception:
                    await db.rollback()
            return written

    # ============ 行业分类缓存 ============

    @staticmethod
    async def load_industry_cache(db: AsyncSession) -> list[MultiFactorIndustryCache]:
        stmt = select(MultiFactorIndustryCache)
        return list((await db.execute(stmt)).scalars().all())

    @staticmethod
    async def get_industry_last_update(db: AsyncSession) -> date | None:
        stmt = select(func.max(MultiFactorIndustryCache.update_date))
        return (await db.execute(stmt)).scalars().first()

    @staticmethod
    async def upsert_industry(db: AsyncSession, records: list[MultiFactorIndustryCache]) -> int:
        if not records:
            return 0
        try:
            db.add_all(records)
            await db.flush()
            return len(records)
        except Exception:
            await db.rollback()
            written = 0
            for rec in records:
                try:
                    db.add(rec)
                    await db.flush()
                    written += 1
                except Exception:
                    await db.rollback()
            return written

    @staticmethod
    async def clear_industry_cache(db: AsyncSession) -> None:
        await db.execute(delete(MultiFactorIndustryCache))
