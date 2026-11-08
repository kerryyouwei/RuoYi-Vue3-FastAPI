from datetime import datetime, timezone

from sqlalchemy import Select, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from common.vo import PageModel
from module_stock.entity.do.strategy_formula_do import (
    StrategyFormula,
    StrategyScreenBatch,
    StrategyScreenResult,
)
from module_stock.entity.vo.strategy_formula_vo import StrategyFormulaQueryModel
from module_stock.entity.vo.strategy_screen_vo import StrategyScreenResultQueryModel
from utils.page_util import PageUtil


class StrategyFormulaDao:
    """策略公式DAO。"""

    @staticmethod
    async def get_by_code(db: AsyncSession, formula_code: str) -> StrategyFormula | None:
        stmt = select(StrategyFormula).where(StrategyFormula.formula_code == formula_code)
        return (await db.execute(stmt)).scalars().first()

    @staticmethod
    async def get_by_id(db: AsyncSession, formula_id: int) -> StrategyFormula | None:
        return (await db.execute(select(StrategyFormula).where(StrategyFormula.id == formula_id))).scalars().first()

    @staticmethod
    async def list_page(db: AsyncSession, query: StrategyFormulaQueryModel) -> PageModel:
        stmt = select(StrategyFormula).order_by(StrategyFormula.id.desc())
        stmt = StrategyFormulaDao._filter(stmt, query)
        return await PageUtil.paginate(db, stmt, query.page_num, query.page_size, True)

    @staticmethod
    async def list_enabled(db: AsyncSession) -> list[StrategyFormula]:
        stmt = (
            select(StrategyFormula)
            .where(StrategyFormula.status == 1)
            .order_by(StrategyFormula.id)
        )
        return list((await db.execute(stmt)).scalars().all())

    @staticmethod
    async def code_exists(db: AsyncSession, formula_code: str, exclude_id: int | None = None) -> bool:
        stmt = select(StrategyFormula.id).where(StrategyFormula.formula_code == formula_code)
        if exclude_id is not None:
            stmt = stmt.where(StrategyFormula.id != exclude_id)
        return (await db.execute(stmt)).scalars().first() is not None

    @staticmethod
    async def create(db: AsyncSession, formula: StrategyFormula) -> StrategyFormula:
        db.add(formula)
        await db.flush()
        return formula

    @staticmethod
    async def delete(db: AsyncSession, formula: StrategyFormula) -> None:
        await db.delete(formula)
        await db.flush()

    @staticmethod
    async def count_batches(db: AsyncSession, formula_code: str) -> int:
        stmt = select(func.count(StrategyScreenBatch.id)).where(StrategyScreenBatch.formula_code == formula_code)
        return (await db.execute(stmt)).scalars().first() or 0

    @staticmethod
    def _filter(stmt: Select, query: StrategyFormulaQueryModel) -> Select:
        if query.keyword:
            keyword = f'%{query.keyword}%'
            stmt = stmt.where(
                StrategyFormula.formula_code.like(keyword) | StrategyFormula.formula_name.like(keyword)
            )
        if query.category:
            stmt = stmt.where(StrategyFormula.category == query.category)
        if query.status is not None:
            stmt = stmt.where(StrategyFormula.status == query.status)
        return stmt


class StrategyScreenDao:
    """策略选股DAO。"""

    @staticmethod
    async def create_batch(db: AsyncSession, batch: StrategyScreenBatch) -> StrategyScreenBatch:
        db.add(batch)
        await db.flush()
        return batch

    @staticmethod
    async def get_latest_batch(db: AsyncSession, formula_code: str) -> StrategyScreenBatch | None:
        stmt = (
            select(StrategyScreenBatch)
            .where(StrategyScreenBatch.formula_code == formula_code)
            .order_by(StrategyScreenBatch.create_time.desc(), StrategyScreenBatch.id.desc())
            .limit(1)
        )
        return (await db.execute(stmt)).scalars().first()

    @staticmethod
    async def get_batch_by_id(db: AsyncSession, batch_id: str) -> StrategyScreenBatch | None:
        return (await db.execute(select(StrategyScreenBatch).where(StrategyScreenBatch.batch_id == batch_id))).scalars().first()

    @staticmethod
    async def update_batch_status(
        db: AsyncSession,
        batch: StrategyScreenBatch,
        *,
        status: str,
        total_count: int = 0,
        selected_count: int = 0,
        message: str | None = None,
        elapsed_seconds: float | None = None,
    ) -> None:
        batch.status = status
        batch.total_count = total_count
        batch.selected_count = selected_count
        batch.message = message
        if elapsed_seconds is not None:
            batch.elapsed_seconds = round(elapsed_seconds, 1)
        await db.flush()

    @staticmethod
    async def fail_stale_running_batches(db: AsyncSession, formula_code: str | None, message: str) -> int:
        """将running状态的僵尸批次标记为失败(服务重启/任务取消/重新计算时清理)。"""
        stmt = update(StrategyScreenBatch).where(StrategyScreenBatch.status == 'running')
        if formula_code:
            stmt = stmt.where(StrategyScreenBatch.formula_code == formula_code)
        result = await db.execute(
            stmt.values(status='failed', message=message, update_time=datetime.now(timezone.utc))
        )
        return result.rowcount

    @staticmethod
    async def bulk_create_results(db: AsyncSession, results: list[StrategyScreenResult]) -> None:
        if not results:
            return
        # 分批写入，避免单批过大
        chunk_size = 2000
        for start in range(0, len(results), chunk_size):
            db.add_all(results[start:start + chunk_size])
            await db.flush()

    @staticmethod
    async def list_results_page(
        db: AsyncSession, query: StrategyScreenResultQueryModel, batch_id: str
    ) -> PageModel:
        stmt = select(StrategyScreenResult).where(StrategyScreenResult.batch_id == batch_id)
        stmt = StrategyScreenDao._filter(stmt, query)
        stmt = stmt.order_by(StrategyScreenResult.selected.desc(), StrategyScreenResult.code)
        return await PageUtil.paginate(db, stmt, query.page_num, query.page_size, True)

    @staticmethod
    async def get_selected_results(
        db: AsyncSession, batch_id: str, codes: list[str] | None = None
    ) -> list[StrategyScreenResult]:
        stmt = (
            select(StrategyScreenResult)
            .where(StrategyScreenResult.batch_id == batch_id, StrategyScreenResult.selected == 1)
            .order_by(StrategyScreenResult.code)
        )
        if codes is not None:
            stmt = stmt.where(StrategyScreenResult.code.in_(codes))
        return list((await db.execute(stmt)).scalars().all())

    @staticmethod
    async def delete_results_by_formula(db: AsyncSession, formula_code: str) -> None:
        await db.execute(delete(StrategyScreenResult).where(StrategyScreenResult.formula_code == formula_code))

    @staticmethod
    def _filter(stmt: Select, query: StrategyScreenResultQueryModel) -> Select:
        if query.selected_only:
            stmt = stmt.where(StrategyScreenResult.selected == 1)
        if query.keyword:
            keyword = f'%{query.keyword}%'
            stmt = stmt.where(StrategyScreenResult.code.like(keyword) | StrategyScreenResult.name.like(keyword))
        return stmt
