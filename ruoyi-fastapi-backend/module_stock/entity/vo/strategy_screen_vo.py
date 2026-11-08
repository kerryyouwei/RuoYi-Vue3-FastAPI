from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class StrategyScreenBaseModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, str_strip_whitespace=True)


class StrategyScreenCalcRequestModel(StrategyScreenBaseModel):
    """触发策略选股计算请求。"""

    formula_code: str = Field(min_length=2, max_length=32, description='策略公式编码')
    param_overrides: dict[str, dict[str, Any]] | None = Field(
        default=None,
        description='运行时参数覆盖，键为条件块编号(c1..cn)，仅本次计算生效',
    )


class StrategyScreenFormulaOptionModel(StrategyScreenBaseModel):
    """策略下拉选项。"""

    formula_code: str = Field(description='策略公式编码')
    formula_name: str = Field(description='策略名称')
    category: str | None = Field(default=None, description='分类')
    description: str | None = Field(default=None, description='描述')
    condition_count: int = Field(default=0, ge=0, description='条件块数量')


class StrategyScreenResultModel(StrategyScreenBaseModel):
    """单条策略选股结果。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)

    id: int
    batch_id: str
    formula_code: str
    code: str
    name: str | None = None
    calc_date: date | None = None
    selected: int = 0
    condition_results: dict[str, Any] | None = None
    metrics: dict[str, Any] | None = None
    fail_reason: str | None = None


class StrategyScreenResultQueryModel(StrategyScreenBaseModel):
    """策略选股结果查询条件。"""

    batch_id: str | None = Field(default=None, max_length=32, description='批次ID，不传则查该策略最新批次')
    formula_code: str | None = Field(default=None, max_length=32, description='策略公式编码')
    selected_only: bool = Field(default=True, description='是否只显示入选股票')
    keyword: str | None = Field(default=None, max_length=100, description='代码或名称关键词')
    page_num: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


class StrategyScreenBatchInfoModel(StrategyScreenBaseModel):
    """策略选股批次信息。"""

    batch_id: str = Field(description='批次ID')
    formula_code: str = Field(description='策略公式编码')
    formula_name: str | None = Field(default=None, description='策略名称')
    calc_date: date | None = Field(default=None, description='计算日期')
    total_count: int = Field(default=0, ge=0, description='参与计算股票总数')
    selected_count: int = Field(default=0, ge=0, description='入选股票数')
    status: str = Field(default='completed', description='批次状态')
    message: str | None = Field(default=None, description='批次消息')
    elapsed_seconds: float | None = Field(default=None, description='计算耗时(秒)')


class StrategyScreenPoolAddRequestModel(StrategyScreenBaseModel):
    """策略选股结果加入股票池请求。"""

    pool_name: str = Field(default='default', min_length=1, max_length=64, description='股票池名称')
    batch_id: str | None = Field(default=None, max_length=32, description='批次ID，不传则用该策略最新')
    formula_code: str | None = Field(default=None, max_length=32, description='策略公式编码，batch_id为空时必填')
    codes: list[str] | None = Field(
        default=None,
        min_length=1,
        max_length=5000,
        description='要加入的入选股票代码；不传则加入全部入选股票',
    )


class StrategyScreenPoolAddResultModel(StrategyScreenBaseModel):
    """加入股票池结果。"""

    pool_name: str
    requested_count: int = Field(default=0, ge=0)
    added_count: int = Field(default=0, ge=0)
    skipped_count: int = Field(default=0, ge=0)
