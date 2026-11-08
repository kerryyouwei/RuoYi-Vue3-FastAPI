"""策略公式管理服务：CRUD、启停、条件块校验。"""

import copy
import json

from sqlalchemy.ext.asyncio import AsyncSession

from common.vo import PageModel
from exceptions.exception import ServiceException
from module_stock.dao.strategy_formula_dao import StrategyFormulaDao
from module_stock.entity.do.strategy_formula_do import StrategyFormula
from module_stock.entity.vo.strategy_formula_vo import (
    ConditionTypeMetaModel,
    StrategyFormulaModel,
    StrategyFormulaQueryModel,
    StrategyFormulaSaveRequestModel,
)
from module_stock.service.strategy_conditions import (
    get_condition_metadata,
    normalize_condition_spec,
    validate_condition_spec,
)


def _formula_to_model(formula: StrategyFormula) -> StrategyFormulaModel:
    condition_spec = formula.condition_spec or []
    if isinstance(condition_spec, str):
        condition_spec = json.loads(condition_spec)
    risk_filters = formula.risk_filters or {}
    if isinstance(risk_filters, str):
        risk_filters = json.loads(risk_filters)
    return StrategyFormulaModel.model_validate({
        **{column.name: getattr(formula, column.name) for column in formula.__table__.columns},
        'condition_spec': condition_spec,
        'risk_filters': risk_filters,
    })


def _apply_save_fields(formula: StrategyFormula, body: StrategyFormulaSaveRequestModel) -> None:
    formula.formula_code = body.formula_code
    formula.formula_name = body.formula_name
    formula.category = body.category
    formula.description = body.description
    formula.formula_text = body.formula_text
    formula.condition_spec = [
        {'id': block.id, 'type': block.type, 'params': block.params}
        for block in body.condition_spec
    ]
    formula.risk_filters = body.risk_filters.model_dump(by_alias=False) if body.risk_filters else {}
    formula.status = body.status


class StrategyFormulaService:
    """策略公式管理主服务。"""

    @classmethod
    async def list_formulas(cls, db: AsyncSession, query: StrategyFormulaQueryModel) -> PageModel:
        """分页查询策略公式。"""
        page = await StrategyFormulaDao.list_page(db, query)
        # PageUtil.paginate 已将行转为camelCase字典；兼容ORM对象便于复用
        rows = []
        for row in page.rows:
            if isinstance(row, dict):
                rows.append(StrategyFormulaModel.model_validate(row).model_dump(by_alias=True))
            else:
                rows.append(_formula_to_model(row).model_dump(by_alias=True))
        page.rows = rows
        return page

    @classmethod
    async def get_formula(cls, db: AsyncSession, formula_code: str) -> StrategyFormulaModel:
        """按编码获取公式详情。"""
        formula = await StrategyFormulaDao.get_by_code(db, formula_code)
        if formula is None:
            raise ServiceException(message=f'策略公式不存在: {formula_code}')
        return _formula_to_model(formula)

    @classmethod
    async def list_enabled(cls, db: AsyncSession) -> list[dict]:
        """查询启用中的策略公式(下拉选项)。"""
        formulas = await StrategyFormulaDao.list_enabled(db)
        return [
            {
                'formulaCode': item.formula_code,
                'formulaName': item.formula_name,
                'category': item.category,
                'description': item.description,
                'conditionCount': len(item.condition_spec or []),
            }
            for item in formulas
        ]

    @classmethod
    async def get_condition_types(cls) -> list[ConditionTypeMetaModel]:
        """获取条件类型元数据(供前端渲染参数表单)。"""
        return [ConditionTypeMetaModel.model_validate(item) for item in get_condition_metadata()]

    @classmethod
    async def create_formula(cls, db: AsyncSession, body: StrategyFormulaSaveRequestModel) -> StrategyFormulaModel:
        """新增策略公式。"""
        error = validate_condition_spec([block.model_dump() for block in body.condition_spec])
        if error:
            raise ServiceException(message=error)
        if await StrategyFormulaDao.code_exists(db, body.formula_code):
            raise ServiceException(message=f'策略公式编码已存在: {body.formula_code}')

        normalized = normalize_condition_spec([block.model_dump() for block in body.condition_spec])
        formula = StrategyFormula(formula_code=body.formula_code)
        _apply_save_fields(formula, body)
        formula.condition_spec = normalized
        await StrategyFormulaDao.create(db, formula)
        await db.commit()
        return _formula_to_model(formula)

    @classmethod
    async def update_formula(cls, db: AsyncSession, body: StrategyFormulaSaveRequestModel) -> StrategyFormulaModel:
        """编辑策略公式。"""
        if body.id is None:
            raise ServiceException(message='缺少公式记录ID')
        formula = await StrategyFormulaDao.get_by_id(db, body.id)
        if formula is None:
            raise ServiceException(message=f'策略公式不存在: id={body.id}')
        error = validate_condition_spec([block.model_dump() for block in body.condition_spec])
        if error:
            raise ServiceException(message=error)
        if await StrategyFormulaDao.code_exists(db, body.formula_code, exclude_id=formula.id):
            raise ServiceException(message=f'策略公式编码已存在: {body.formula_code}')

        normalized = normalize_condition_spec([block.model_dump() for block in body.condition_spec])
        _apply_save_fields(formula, body)
        formula.condition_spec = normalized
        await db.flush()
        await db.commit()
        return _formula_to_model(formula)

    @classmethod
    async def delete_formula(cls, db: AsyncSession, formula_code: str) -> None:
        """删除策略公式；存在计算批次时拒绝。"""
        formula = await StrategyFormulaDao.get_by_code(db, formula_code)
        if formula is None:
            raise ServiceException(message=f'策略公式不存在: {formula_code}')
        batch_count = await StrategyFormulaDao.count_batches(db, formula_code)
        if batch_count > 0:
            raise ServiceException(
                message=f'该公式已有{batch_count}个计算批次，禁止删除；如需下线请使用停用功能'
            )
        await StrategyFormulaDao.delete(db, formula)
        await db.commit()

    @classmethod
    async def change_status(cls, db: AsyncSession, formula_code: str, status: int) -> None:
        """启用/停用策略公式。"""
        formula = await StrategyFormulaDao.get_by_code(db, formula_code)
        if formula is None:
            raise ServiceException(message=f'策略公式不存在: {formula_code}')
        formula.status = status
        await db.flush()
        await db.commit()

    @classmethod
    def build_runtime_spec(cls, condition_spec: list[dict], param_overrides: dict | None) -> list[dict]:
        """合并运行时参数覆盖，返回仅本次计算使用的条件规格深拷贝。"""
        spec = copy.deepcopy(condition_spec)
        if not param_overrides:
            return spec
        for block in spec:
            block_id = block.get('id')
            override = param_overrides.get(block_id)
            if isinstance(override, dict):
                block['params'] = {**(block.get('params') or {}), **override}
        return spec
