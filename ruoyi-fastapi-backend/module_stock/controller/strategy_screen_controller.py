from typing import Annotated

from fastapi import Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from common.aspect.db_session import DBSessionDependency
from common.aspect.interface_auth import UserInterfaceAuthDependency
from common.aspect.pre_auth import PreAuthDependency
from common.router import APIRouterPro
from common.vo import DataResponseModel, PageResponseModel
from module_stock.entity.vo.strategy_screen_vo import (
    StrategyScreenBatchInfoModel,
    StrategyScreenCalcRequestModel,
    StrategyScreenFormulaOptionModel,
    StrategyScreenPoolAddRequestModel,
    StrategyScreenPoolAddResultModel,
    StrategyScreenResultModel,
    StrategyScreenResultQueryModel,
)
from module_stock.service.strategy_formula_service import StrategyFormulaService
from module_stock.service.strategy_screen_service import StrategyScreenService
from utils.log_util import logger
from utils.response_util import ResponseUtil

strategy_screen_controller = APIRouterPro(
    prefix='/stock/strategy-screen', order_num=21, tags=['股票管理-通用策略选股'], dependencies=[PreAuthDependency()]
)


@strategy_screen_controller.post(
    '/calculate',
    summary='触发策略选股后台计算',
    description='按指定策略公式启动全市场计算后台任务，立即返回；结果请轮询最新批次接口',
    response_model=DataResponseModel[dict],
    dependencies=[UserInterfaceAuthDependency('stock:strategyScreen:calculate')],
)
async def calculate_strategy_screen(
    request: Request,
    body: StrategyScreenCalcRequestModel,
) -> Response:
    started = StrategyScreenService.start_background_calculation(body)
    if started:
        return ResponseUtil.success(
            data={'started': True, 'running': True},
            msg='已开始后台计算，请稍后刷新结果',
        )
    return ResponseUtil.success(
        data={'started': False, 'running': True},
        msg='策略选股计算正在进行中',
    )


@strategy_screen_controller.get(
    '/formulas/enabled',
    summary='查询启用中的策略公式',
    description='获取启用中的策略公式下拉选项',
    response_model=DataResponseModel[list[StrategyScreenFormulaOptionModel]],
    dependencies=[UserInterfaceAuthDependency('stock:strategyScreen:list')],
)
async def list_enabled_formulas(
    request: Request,
    db: Annotated[AsyncSession, DBSessionDependency()],
) -> Response:
    return ResponseUtil.success(data=await StrategyFormulaService.list_enabled(db))


@strategy_screen_controller.get(
    '/condition-types',
    summary='查询条件类型元数据',
    description='获取条件评估器类型与参数定义',
    response_model=DataResponseModel[list[dict]],
    dependencies=[UserInterfaceAuthDependency('stock:strategyScreen:list')],
)
async def get_condition_types(request: Request) -> Response:
    return ResponseUtil.success(data=await StrategyFormulaService.get_condition_types())


@strategy_screen_controller.post(
    '/cancel',
    summary='取消进行中的策略选股计算',
    description='取消当前后台计算任务，并将running批次标记为失败',
    response_model=DataResponseModel[dict],
    dependencies=[UserInterfaceAuthDependency('stock:strategyScreen:calculate')],
)
async def cancel_strategy_screen_calculation(request: Request) -> Response:
    cancelled = await StrategyScreenService.cancel_background_calculation()
    if cancelled:
        logger.info('策略选股后台计算已手动取消')
        return ResponseUtil.success(data={'cancelled': True, 'running': False}, msg='已取消计算')
    return ResponseUtil.success(
        data={'cancelled': False, 'running': StrategyScreenService.is_calculating},
        msg='当前没有进行中的计算任务',
    )


@strategy_screen_controller.get(
    '/list',
    summary='查询策略选股结果',
    description='分页查询指定公式计算结果，支持筛选入选/全部',
    response_model=PageResponseModel[StrategyScreenResultModel],
    dependencies=[UserInterfaceAuthDependency('stock:strategyScreen:list')],
)
async def list_strategy_screen_results(
    request: Request,
    query: Annotated[StrategyScreenResultQueryModel, Query()],
    db: Annotated[AsyncSession, DBSessionDependency()],
) -> Response:
    page = await StrategyScreenService.list_results(db, query)
    return ResponseUtil.success(model_content=page)


@strategy_screen_controller.get(
    '/batch/latest',
    summary='查询最新批次信息',
    description='获取指定公式最新计算批次的状态与计数',
    response_model=DataResponseModel[StrategyScreenBatchInfoModel],
    dependencies=[UserInterfaceAuthDependency('stock:strategyScreen:list')],
)
async def get_latest_screen_batch(
    request: Request,
    formula_code: Annotated[str, Query(alias='formulaCode', max_length=32)],
    db: Annotated[AsyncSession, DBSessionDependency()],
) -> Response:
    result = await StrategyScreenService.get_latest_batch(db, formula_code)
    if result is None:
        return ResponseUtil.success(data=None, msg='暂无计算结果')
    return ResponseUtil.success(data=result)


@strategy_screen_controller.post(
    '/pool/add',
    summary='入选股票加入股票池',
    description='将指定批次入选股票批量加入股票池，支持指定股票代码',
    response_model=DataResponseModel[StrategyScreenPoolAddResultModel],
    dependencies=[UserInterfaceAuthDependency('stock:strategyScreen:poolAdd')],
)
async def add_strategy_screen_to_pool(
    request: Request,
    body: StrategyScreenPoolAddRequestModel,
    db: Annotated[AsyncSession, DBSessionDependency()],
) -> Response:
    result = await StrategyScreenService.add_selected_to_pool(db, body)
    logger.info(
        f'策略选股加入股票池: formula={body.formula_code} pool={result.pool_name} '
        f'新增={result.added_count} 跳过={result.skipped_count}'
    )
    return ResponseUtil.success(data=result, msg='已加入股票池')
