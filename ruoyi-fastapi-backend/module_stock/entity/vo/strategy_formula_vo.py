from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class StrategyFormulaBaseModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, str_strip_whitespace=True)


class ConditionParamMetaModel(StrategyFormulaBaseModel):
    """条件参数元数据。"""

    key: str = Field(description='参数键')
    label: str = Field(description='参数中文标签')
    type: str = Field(description='参数类型(number/int/boolean/periods)')
    default: Any = Field(default=None, description='默认值')
    min: float | None = Field(default=None, description='最小值')
    max: float | None = Field(default=None, description='最大值')
    step: float | None = Field(default=None, description='步长')


class ConditionTypeMetaModel(StrategyFormulaBaseModel):
    """条件类型元数据。"""

    type: str = Field(description='条件类型编码')
    label: str = Field(description='条件中文标签')
    params: list[ConditionParamMetaModel] = Field(default_factory=list, description='参数定义列表')


class ConditionBlockModel(StrategyFormulaBaseModel):
    """条件块定义。"""

    id: str | None = Field(default=None, max_length=8, description='条件块编号(c1..cn)，保存时自动生成')
    type: str = Field(min_length=1, max_length=50, description='条件类型')
    params: dict[str, Any] = Field(default_factory=dict, description='条件参数')


class RiskFilterModel(StrategyFormulaBaseModel):
    """风控预过滤配置。"""

    exclude_name_keywords: list[str] = Field(default_factory=list, description='排除名称包含关键词(如ST/*)')
    exclude_code_prefixes: list[str] = Field(default_factory=list, description='排除代码前缀(如688/8/9/4)')


class StrategyFormulaModel(StrategyFormulaBaseModel):
    """策略公式。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)

    id: int
    formula_code: str
    formula_name: str
    category: str | None = None
    description: str | None = None
    formula_text: str | None = None
    condition_spec: list[dict[str, Any]] = Field(default_factory=list)
    risk_filters: dict[str, Any] | None = None
    status: int = 1
    create_time: datetime | None = None
    update_time: datetime | None = None


class StrategyFormulaQueryModel(StrategyFormulaBaseModel):
    """策略公式查询条件。"""

    keyword: str | None = Field(default=None, max_length=100, description='编码/名称关键词')
    category: str | None = Field(default=None, max_length=50, description='分类')
    status: int | None = Field(default=None, ge=0, le=1, description='状态')
    page_num: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=100)


class StrategyFormulaSaveRequestModel(StrategyFormulaBaseModel):
    """策略公式新增/编辑请求。"""

    id: int | None = Field(default=None, description='编辑时的记录ID')
    formula_code: str = Field(min_length=2, max_length=32, pattern=r'^[a-zA-Z][a-zA-Z0-9_]*$', description='策略公式编码')
    formula_name: str = Field(min_length=2, max_length=100, description='策略名称')
    category: str | None = Field(default=None, max_length=50, description='分类')
    description: str | None = Field(default=None, max_length=500, description='描述')
    formula_text: str | None = Field(default=None, description='原始公式文本')
    condition_spec: list[ConditionBlockModel] = Field(min_length=1, description='条件块列表')
    risk_filters: RiskFilterModel = Field(default_factory=RiskFilterModel, description='风控预过滤')
    status: int = Field(default=1, ge=0, le=1, description='状态')


class StrategyFormulaStatusRequestModel(StrategyFormulaBaseModel):
    """策略公式启停请求。"""

    formula_code: str = Field(min_length=2, max_length=32, description='策略公式编码')
    status: int = Field(ge=0, le=1, description='状态')
