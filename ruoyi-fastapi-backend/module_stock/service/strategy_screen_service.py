"""通用策略选股服务：选择公式→全市场计算→诊断入库。"""

import asyncio
import math
import time
import uuid
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from config.database import DataSourceRegistry
from exceptions.exception import ServiceException
from module_stock.dao.stock_pool_dao import StockPoolDao
from module_stock.dao.strategy_formula_dao import StrategyFormulaDao, StrategyScreenDao
from module_stock.entity.do.stock_selector_do import StockPoolItem
from module_stock.entity.do.strategy_formula_do import (
    StrategyFormula,
    StrategyScreenBatch,
    StrategyScreenResult,
)
from module_stock.entity.vo.strategy_screen_vo import (
    StrategyScreenBatchInfoModel,
    StrategyScreenCalcRequestModel,
    StrategyScreenPoolAddRequestModel,
    StrategyScreenPoolAddResultModel,
    StrategyScreenResultModel,
    StrategyScreenResultQueryModel,
)
from module_stock.service import strategy_conditions
from module_stock.service.baostock_data_service import BaostockDataService
from module_stock.service.strategy_factor_engine import StrategyFactorEngine
from module_stock.service.strategy_conditions import (
    CONDITION_EVALUATORS,
    required_kline_days,
    validate_condition_params,
)
from module_stock.service.strategy_formula_service import StrategyFormulaService
from utils.log_util import logger

# K线拉取天数：需覆盖最大均线窗口(MA60)+均线抬升1日余量
_KLINE_DAYS = 150
# 多因子综合评分条件类型
_FACTOR_COMPOSITE_TYPE = 'factor_composite'


def _sanitize_json(value):
    """递归清理JSON值：pandas的NaN/Infinity不是合法JSON，统一转为null。"""
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, dict):
        return {key: _sanitize_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_json(item) for item in value]
    return value


def _stock_passes_risk_filters(code: str, name: str | None, risk_filters: dict) -> bool:
    """风控预过滤：排除名称关键词与代码前缀。"""
    if not risk_filters:
        return True
    keywords = risk_filters.get('exclude_name_keywords') or []
    if name:
        name_upper = str(name).upper()
        for keyword in keywords:
            if keyword and str(keyword).upper() in name_upper:
                return False
    prefixes = risk_filters.get('exclude_code_prefixes') or []
    return not any(prefix and code.startswith(str(prefix)) for prefix in prefixes)


def _evaluate_stocks_chunk(
    grouped,
    codes: list[str],
    runtime_spec: list[dict],
    screen_context: dict,
    batch_id: str,
    formula_code: str,
    name_map: dict,
) -> list['StrategyScreenResult']:
    """同步评估一批股票，供线程池调用，避免阻塞事件循环。"""
    records: list[StrategyScreenResult] = []
    for pure_code in codes:
        stock_group_raw = grouped.get_group(pure_code)
        available_columns = [
            c for c in ('date', 'open', 'high', 'low', 'close', 'volume', 'turn')
            if c in stock_group_raw.columns
        ]
        stock_group = stock_group_raw[available_columns].copy()
        stock_group['date'] = stock_group['date'].astype(str)
        stock_group = stock_group.sort_values('date')
        eval_context = {**screen_context, 'code': str(pure_code)}
        selected, condition_results, metrics, fail_reason = strategy_conditions.evaluate_stock(
            stock_group, runtime_spec, context=eval_context
        )
        records.append(StrategyScreenResult(
            batch_id=batch_id,
            formula_code=formula_code,
            code=str(pure_code)[:6],
            name=name_map.get(pure_code),
            calc_date=date.today(),
            selected=1 if selected else 0,
            condition_results=_sanitize_json(condition_results),
            metrics=_sanitize_json(metrics),
            fail_reason=fail_reason or None,
        ))
    return records


class StrategyScreenService:
    """通用策略选股主服务。"""

    # 计算状态缓存（内存）
    _calc_status: dict = {}
    _calc_running: bool = False
    _calc_task: asyncio.Task | None = None

    @classmethod
    @property
    def is_calculating(cls) -> bool:
        return cls._calc_running

    @classmethod
    def start_background_calculation(cls, body: StrategyScreenCalcRequestModel) -> bool:
        """启动后台计算任务，返回是否成功启动。"""
        if cls._calc_running:
            return False
        cls._calc_running = True
        cls._calc_task = asyncio.create_task(cls._calculate_in_background(body))
        return True

    @classmethod
    async def cancel_background_calculation(cls) -> bool:
        """取消进行中的后台计算任务，返回是否实际取消了任务。"""
        task = cls._calc_task
        if task is None or task.done():
            cls._calc_running = False
            return False
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        cls._calc_running = False
        cls._calc_task = None
        try:
            async with DataSourceRegistry.session() as db:
                await StrategyScreenDao.fail_stale_running_batches(db, None, '任务已手动取消')
                await db.commit()
        except Exception:
            logger.exception('取消计算后清理批次状态失败')
        return True

    @classmethod
    async def _calculate_in_background(cls, body: StrategyScreenCalcRequestModel) -> None:
        """使用独立数据库会话执行计算，不受HTTP请求超时/断开影响。"""
        try:
            async with DataSourceRegistry.session() as db:
                batch_id = await cls.calculate(db, body)
            cls._calc_status = {'status': 'completed', 'batch_id': batch_id}
        except asyncio.CancelledError:
            cls._calc_status = {'status': 'cancelled'}
            raise
        except Exception as exc:
            cls._calc_status = {'status': 'failed', 'message': str(exc)}
            logger.exception('策略选股后台计算失败')
        finally:
            cls._calc_running = False
            cls._calc_task = None

    @classmethod
    async def calculate(cls, db: AsyncSession, body: StrategyScreenCalcRequestModel) -> str:
        """主入口：加载公式→拉取数据→逐条件评估→入库。返回批次ID。"""
        start_time = time.time()
        batch_id = uuid.uuid4().hex[:32]
        formula = await StrategyFormulaDao.get_by_code(db, body.formula_code)
        if formula is None:
            raise ServiceException(message=f'策略公式不存在: {body.formula_code}')
        if formula.status != 1:
            raise ServiceException(message=f'策略公式已停用: {formula.formula_name}')

        condition_spec = list(formula.condition_spec or [])
        if not condition_spec:
            raise ServiceException(message='策略公式未配置条件块')
        risk_filters = formula.risk_filters if isinstance(formula.risk_filters, dict) else {}
        logger.info(
            f'策略选股准备计算 batch={batch_id} formula={formula.formula_code} '
            f'公式={formula.formula_name} 条件块={len(condition_spec)} '
            f'参数覆盖={"有" if body.param_overrides else "无"}'
        )

        # 运行时参数覆盖仅本次生效，不回写公式
        runtime_spec = StrategyFormulaService.build_runtime_spec(condition_spec, body.param_overrides)
        cls._validate_runtime_spec(runtime_spec)
        logger.info(
            '策略选股条件校验通过 batch=%s 条件明细=%s',
            batch_id,
            ','.join(f"{block.get('id')}:{block.get('type')}" for block in runtime_spec),
        )

        # 清理历史僵尸running批次(服务重启/任务取消遗留)，避免前端轮询到假运行状态
        stale_count = await StrategyScreenDao.fail_stale_running_batches(
            db, formula.formula_code, '任务中断(服务重启或被取消)'
        )
        if stale_count:
            logger.info(f'清理僵尸running批次: formula={formula.formula_code} count={stale_count}')
            await db.commit()

        # 先落批次记录，前端可轮询到 running 状态
        batch = await StrategyScreenDao.create_batch(db, StrategyScreenBatch(
            batch_id=batch_id,
            formula_code=formula.formula_code,
            calc_date=date.today(),
            status='running',
        ))
        await db.commit()

        try:
            await cls.update_batch_progress(db, batch, '步骤1/4：获取股票列表')
            total_count, selected_count = await cls._run_screening(
                db, batch, formula, runtime_spec, risk_filters
            )
            elapsed = time.time() - start_time
            await StrategyScreenDao.update_batch_status(
                db, batch,
                status='completed',
                total_count=total_count,
                selected_count=selected_count,
                elapsed_seconds=elapsed,
            )
            await db.commit()
            logger.info(
                f'策略选股计算完成 batch={batch_id} formula={formula.formula_code} '
                f'总数={total_count} 入选={selected_count} 耗时={elapsed:.1f}s'
            )
            return batch_id
        except Exception as exc:
            # 结果写入失败会让当前事务进入需回滚状态；必须先回滚才能更新批次状态
            try:
                await db.rollback()
            except Exception:
                logger.warning('策略选股失败回滚异常 batch=%s', batch_id, exc_info=True)
            batch = await StrategyScreenDao.get_batch_by_id(db, batch_id)
            if batch is not None:
                await StrategyScreenDao.update_batch_status(
                    db, batch, status='failed', message=str(exc)[:500]
                )
                await db.commit()
            raise

    @staticmethod
    def _validate_runtime_spec(runtime_spec: list[dict]) -> None:
        for block in runtime_spec:
            cond_type = block.get('type')
            if cond_type not in CONDITION_EVALUATORS:
                raise ServiceException(message=f'未知条件类型: {cond_type}')
            error = validate_condition_params(cond_type, block.get('params') or {})
            if error:
                raise ServiceException(message=f'运行时参数覆盖无效: {error}')

    @classmethod
    async def _run_screening(
        cls,
        db: AsyncSession,
        batch: StrategyScreenBatch,
        formula: StrategyFormula,
        runtime_spec: list[dict],
        risk_filters: dict,
    ) -> tuple[int, int]:
        """执行全市场筛选并写入结果，返回(总数, 入选数)。"""
        # 1. 股票列表 + 风控预过滤
        stock_list = await BaostockDataService.fetch_stock_list(db)
        if stock_list.empty:
            raise ServiceException(message='Baostock股票列表为空')
        stock_list = stock_list.copy()
        stock_list['pass_risk'] = stock_list.apply(
            lambda row: _stock_passes_risk_filters(str(row['pure_code']), row.get('code_name'), risk_filters),
            axis=1,
        )
        passed_stocks = stock_list[stock_list['pass_risk']]
        codes_bs = passed_stocks['code'].tolist()
        logger.info(
            f'策略选股开始 batch={batch.batch_id} formula={formula.formula_code} '
            f'候选={len(stock_list)} 风控后={len(passed_stocks)} '
            f'风控排除={len(stock_list) - len(passed_stocks)}'
        )
        await cls.update_batch_progress(
            db, batch,
            f'步骤1/4完成：候选{len(stock_list)}只，风控过滤后{len(passed_stocks)}只',
        )

        # 2. K线数据（共享缓存，含open回补；天数按条件块需求动态扩展）
        kline_days = required_kline_days(runtime_spec)
        logger.info(f'策略选股开始拉取K线 batch={batch.batch_id} 股票数={len(codes_bs)} 天数={kline_days}')
        async def _kline_progress(done: int, total: int) -> None:
            percent = int(done * 100 / total) if total else 100
            logger.info(
                f'策略选股K线回补进度 batch={batch.batch_id} '
                f'{done}/{total} ({percent}%)'
            )
            await cls.update_batch_progress(
                db, batch,
                f'步骤2/4：增量拉取/回补K线 {done}/{total}（{percent}%）',
            )

        kline_start = time.time()
        kline_df = await BaostockDataService.fetch_kline_cached(
            db, codes_bs, days=kline_days, progress_callback=_kline_progress
        )
        kline_elapsed = time.time() - kline_start
        kline_codes = 0 if kline_df.empty else kline_df['code'].nunique()
        logger.info(
            f'策略选股K线拉取完成 batch={batch.batch_id} 行数={len(kline_df)} '
            f'股票数={kline_codes} 耗时={kline_elapsed:.1f}s'
        )
        await cls.update_batch_progress(
            db, batch,
            f'步骤2/4完成：K线行数{len(kline_df)}，覆盖股票{kline_codes}只，耗时{kline_elapsed:.1f}s',
        )

        # 2.5 多因子综合评分预计算(横截面条件factor_composite)
        screen_context: dict = {}
        composite_blocks = [b for b in runtime_spec if b.get('type') == _FACTOR_COMPOSITE_TYPE]
        if composite_blocks and not kline_df.empty:
            try:
                fin_df = await BaostockDataService.fetch_financial_cached(db)
            except Exception as exc:
                logger.warning(f'财务数据拉取失败，成长/盈利因子将降级: {exc}')
                fin_df = None
            await cls.update_batch_progress(db, batch, '步骤2.5/4：计算多因子综合评分(9大类因子+IC加权+Lasso)')
            composite_params = composite_blocks[0].get('params') or {}
            factor_start = time.time()
            factor_scores, factor_meta = await asyncio.to_thread(
                StrategyFactorEngine.compute_composite_scores, kline_df, fin_df, composite_params
            )
            screen_context['factor_scores'] = factor_scores
            logger.info(
                f'多因子综合评分完成 batch={batch.batch_id} 股票数={len(factor_scores)} '
                f"耗时={time.time() - factor_start:.1f}s 因子={factor_meta.get('valid_factors')}"
            )
            degraded = factor_meta.get('degraded_categories') or []
            await cls.update_batch_progress(
                db, batch,
                f'步骤2.5/4完成：多因子评分覆盖{len(factor_scores)}只，降级类别={degraded}',
            )

        # 3. 逐股票评估（分块丢线程池执行，避免阻塞事件循环导致其它接口超时）
        records: list[StrategyScreenResult] = []
        total_count = 0
        if not kline_df.empty:
            kline_df['pure_code'] = kline_df['code'].str.split('.').str[1]
            kline_df = kline_df.sort_values('date')
            grouped = kline_df.groupby('pure_code')
            name_map = dict(zip(stock_list['pure_code'], stock_list['code_name'], strict=False))
            all_codes = list(grouped.groups.keys())
            stock_total = len(all_codes)
            evaluate_start = time.time()
            chunk_size = 200
            for chunk_start in range(0, stock_total, chunk_size):
                chunk_codes = all_codes[chunk_start:chunk_start + chunk_size]
                chunk_records = await asyncio.to_thread(
                    _evaluate_stocks_chunk,
                    grouped,
                    chunk_codes,
                    runtime_spec,
                    screen_context,
                    batch.batch_id,
                    formula.formula_code,
                    name_map,
                )
                records.extend(chunk_records)
                total_count += len(chunk_codes)
                progress = int(total_count * 100 / stock_total)
                await cls.update_batch_progress(
                    db, batch,
                    f'步骤3/4：逐股评估 {total_count}/{stock_total}（{progress}%）',
                )
            evaluate_elapsed = time.time() - evaluate_start
            logger.info(
                f'策略选股评估完成 batch={batch.batch_id} 股票数={total_count} '
                f'入选={sum(1 for r in records if r.selected == 1)} 耗时={evaluate_elapsed:.1f}s'
            )
        else:
            total_count = 0
            logger.warning(f'策略选股K线数据为空 batch={batch.batch_id}')

        if not records:
            raise ServiceException(message='计算结果为空，请检查K线数据缓存')

        logger.info(f'策略选股开始写入结果 batch={batch.batch_id} 结果条数={len(records)}')
        await cls.update_batch_progress(db, batch, f'步骤4/4：写入结果（共{len(records)}条）')
        await StrategyScreenDao.bulk_create_results(db, records)
        await db.flush()
        selected_count = sum(1 for record in records if record.selected == 1)
        logger.info(f'策略选股结果写入完成 batch={batch.batch_id} 总数={total_count} 入选={selected_count}')
        return total_count, selected_count

    # ============ 查询与股票池 ============

    @classmethod
    async def list_results(cls, db: AsyncSession, query: StrategyScreenResultQueryModel) -> dict:
        """查询计算结果。"""
        formula_code = query.formula_code
        if not formula_code:
            raise ServiceException(message='缺少策略公式编码')
        batch_id = query.batch_id
        if not batch_id:
            latest = await StrategyScreenDao.get_latest_batch(db, formula_code)
            if latest is None:
                return {'rows': [], 'total': 0}
            batch_id = latest.batch_id
        page = await StrategyScreenDao.list_results_page(db, query, batch_id)
        rows = [
            StrategyScreenResultModel.model_validate(row).model_dump(by_alias=True)
            for row in page.rows
        ]
        page.rows = rows
        return page

    @classmethod
    async def _mark_stale_running_batch(cls, db: AsyncSession, batch: StrategyScreenBatch) -> bool:
        """恢复服务重启/后台任务丢失导致的僵尸running批次。"""
        if batch.status != 'running' or cls._calc_running:
            return False
        # 同一进程内只要后台计算任务未在运行，running批次必然是重启/异常残留
        logger.warning(f'策略选股发现僵尸running批次，标记失败 batch={batch.batch_id}')
        await StrategyScreenDao.update_batch_status(
            db, batch,
            status='failed',
            message='后台计算已中断（服务重启或任务丢失），请重新点击开始计算',
        )
        await db.commit()
        return True

    @classmethod
    async def update_batch_progress(cls, db: AsyncSession, batch: StrategyScreenBatch, message: str) -> None:
        """写入批次进度消息并提交，供前端轮询展示。"""
        batch.message = message[:500]
        await db.commit()
        logger.info(f'策略选股进度 batch={batch.batch_id} {message}')

    @classmethod
    async def get_latest_batch(cls, db: AsyncSession, formula_code: str) -> StrategyScreenBatchInfoModel | None:
        """获取指定公式最新批次信息。"""
        if not formula_code:
            raise ServiceException(message='缺少策略公式编码')
        latest = await StrategyScreenDao.get_latest_batch(db, formula_code)
        if latest is None:
            return None
        await cls._mark_stale_running_batch(db, latest)
        formula = await StrategyFormulaDao.get_by_code(db, formula_code)
        return StrategyScreenBatchInfoModel(
            batch_id=latest.batch_id,
            formula_code=latest.formula_code,
            formula_name=formula.formula_name if formula else None,
            calc_date=latest.calc_date,
            total_count=latest.total_count,
            selected_count=latest.selected_count,
            status=latest.status,
            message=latest.message,
            elapsed_seconds=float(latest.elapsed_seconds) if latest.elapsed_seconds is not None else None,
        )

    @classmethod
    async def add_selected_to_pool(
        cls, db: AsyncSession, request: StrategyScreenPoolAddRequestModel
    ) -> StrategyScreenPoolAddResultModel:
        """将入选股票批量加入股票池。"""
        formula_code = request.formula_code
        if not formula_code:
            raise ServiceException(message='缺少策略公式编码')
        batch_id = request.batch_id
        if not batch_id:
            latest = await StrategyScreenDao.get_latest_batch(db, formula_code)
            if latest is None:
                raise ServiceException(message='没有可用的计算结果，请先执行计算')
            batch_id = latest.batch_id

        selected_codes: list[str] | None = None
        if request.codes is not None:
            selected_codes = list(dict.fromkeys(code.strip() for code in request.codes))
            invalid_codes = [code for code in selected_codes if len(code) != 6 or not code.isdigit()]
            if invalid_codes:
                raise ServiceException(message=f'股票代码格式错误: {",".join(invalid_codes[:10])}')

        results = await StrategyScreenDao.get_selected_results(db, batch_id, selected_codes)
        if not results:
            if selected_codes is not None:
                raise ServiceException(message='所选股票中没有当前批次的入选股票')
            raise ServiceException(message='该批次没有入选股票')

        added_count = 0
        skipped_count = 0
        for item in results:
            existing = await StockPoolDao.get_existing_codes(db, request.pool_name, [item.code])
            if item.code in existing:
                skipped_count += 1
                continue
            await StockPoolDao.create(db, StockPoolItem(
                pool_name=request.pool_name,
                code=item.code,
                name=item.name,
                source_query=f'策略选股 {formula_code} batch={batch_id}',
                source='strategy_screen',
                remark=f'策略公式[{formula_code}]入选',
            ))
            added_count += 1

        await db.commit()
        return StrategyScreenPoolAddResultModel(
            pool_name=request.pool_name,
            requested_count=len(results),
            added_count=added_count,
            skipped_count=skipped_count,
        )


