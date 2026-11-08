from typing import Annotated

from fastapi import Path, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from common.aspect.db_session import DBSessionDependency
from common.aspect.interface_auth import UserInterfaceAuthDependency
from common.aspect.pre_auth import PreAuthDependency
from common.router import APIRouterPro
from common.vo import DataResponseModel, PageResponseModel, ResponseBaseModel
from module_stock.entity.vo.strategy_formula_vo import (
    ConditionTypeMetaModel,
    StrategyFormulaModel,
    StrategyFormulaQueryModel,
    StrategyFormulaSaveRequestModel,
    StrategyFormulaStatusRequestModel,
)
from module_stock.service.strategy_formula_service import StrategyFormulaService
from utils.log_util import logger
from utils.response_util import ResponseUtil

strategy_formula_controller = APIRouterPro(
    prefix='/stock/strategy-formula', order_num=20, tags=['股票管理-策略公式管理'], dependencies=[PreAuthDependency()]
)


@strategy_formula_controller.get(
    '/list',
    summary='分页查询策略公式',
    description='按关键词/分类/状态分页查询策略公式',
    response_model=PageResponseModel[StrategyFormulaModel],
    dependencies=[UserInterfaceAuthDependency('stock:strategyFormula:list')],
)
async def list_strategy_formulas(
    request: Request,
    query: Annotated[StrategyFormulaQueryModel, Query()],
    db: Annotated[AsyncSession, DBSessionDependency()],
) -> Response:
    page = await StrategyFormulaService.list_formulas(db, query)
    return ResponseUtil.success(model_content=page)


@strategy_formula_controller.get(
    '/condition-types',
    summary='查询条件类型元数据',
    description='获取全部条件评估器类型及参数定义，供公式编辑器渲染参数表单',
    response_model=DataResponseModel[list[ConditionTypeMetaModel]],
    dependencies=[UserInterfaceAuthDependency('stock:strategyFormula:list')],
)
async def get_condition_types(request: Request) -> Response:
    return ResponseUtil.success(data=await StrategyFormulaService.get_condition_types())


@strategy_formula_controller.get(
    '/{formula_code}',
    summary='查询策略公式详情',
    description='按公式编码获取公式详情',
    response_model=DataResponseModel[StrategyFormulaModel],
    dependencies=[UserInterfaceAuthDependency('stock:strategyFormula:list')],
)
async def get_strategy_formula(
    request: Request,
    formula_code: Annotated[str, Path(max_length=32)],
    db: Annotated[AsyncSession, DBSessionDependency()],
) -> Response:
    return ResponseUtil.success(data=await StrategyFormulaService.get_formula(db, formula_code))


@strategy_formula_controller.post(
    '',
    summary='新增策略公式',
    description='新增策略公式，条件块类型与参数在保存时校验',
    response_model=DataResponseModel[StrategyFormulaModel],
    dependencies=[UserInterfaceAuthDependency('stock:strategyFormula:add')],
)
async def add_strategy_formula(
    request: Request,
    body: StrategyFormulaSaveRequestModel,
    db: Annotated[AsyncSession, DBSessionDependency()],
) -> Response:
    result = await StrategyFormulaService.create_formula(db, body)
    logger.info(f'新增策略公式: {result.formula_code} {result.formula_name}')
    return ResponseUtil.success(data=result, msg='新增成功')


@strategy_formula_controller.put(
    '',
    summary='编辑策略公式',
    description='编辑策略公式基础信息、条件块与风控过滤',
    response_model=DataResponseModel[StrategyFormulaModel],
    dependencies=[UserInterfaceAuthDependency('stock:strategyFormula:edit')],
)
async def update_strategy_formula(
    request: Request,
    body: StrategyFormulaSaveRequestModel,
    db: Annotated[AsyncSession, DBSessionDependency()],
) -> Response:
    result = await StrategyFormulaService.update_formula(db, body)
    logger.info(f'编辑策略公式: {result.formula_code} {result.formula_name}')
    return ResponseUtil.success(data=result, msg='修改成功')


@strategy_formula_controller.put(
    '/status',
    summary='启用/停用策略公式',
    description='切换策略公式状态',
    response_model=ResponseBaseModel,
    dependencies=[UserInterfaceAuthDependency('stock:strategyFormula:edit')],
)
async def change_strategy_formula_status(
    request: Request,
    body: StrategyFormulaStatusRequestModel,
    db: Annotated[AsyncSession, DBSessionDependency()],
) -> Response:
    await StrategyFormulaService.change_status(db, body.formula_code, body.status)
    return ResponseUtil.success(msg='修改成功')


@strategy_formula_controller.delete(
    '/{formula_code}',
    summary='删除策略公式',
    description='删除策略公式；存在计算批次时拒绝删除',
    response_model=ResponseBaseModel,
    dependencies=[UserInterfaceAuthDependency('stock:strategyFormula:remove')],
)
async def delete_strategy_formula(
    request: Request,
    formula_code: Annotated[str, Path(max_length=32)],
    db: Annotated[AsyncSession, DBSessionDependency()],
) -> Response:
    await StrategyFormulaService.delete_formula(db, formula_code)
    logger.info(f'删除策略公式: {formula_code}')
    return ResponseUtil.success(msg='删除成功')
