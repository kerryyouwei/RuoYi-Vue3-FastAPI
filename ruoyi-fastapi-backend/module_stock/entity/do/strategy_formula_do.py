from sqlalchemy import JSON, BigInteger, Column, Date, Numeric, SmallInteger, String, Text, UniqueConstraint

from common.mixin import AuditTimeMixin
from config.database import Base


class StrategyFormula(AuditTimeMixin, Base):
    """选股策略公式定义。"""

    __tablename__ = 'strategy_formula'
    __table_args__ = (
        {'comment': '选股策略公式表'},
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True, comment='记录ID')
    formula_code = Column(String(32), nullable=False, unique=True, comment='策略公式编码')
    formula_name = Column(String(100), nullable=False, comment='策略名称')
    category = Column(String(50), nullable=True, comment='策略分类')
    description = Column(String(500), nullable=True, comment='策略描述')
    formula_text = Column(Text, nullable=True, comment='原始公式文本(如通达信公式，仅作文档参考)')
    condition_spec = Column(JSON, nullable=False, comment='条件块定义JSON数组')
    risk_filters = Column(JSON, nullable=True, comment='风控预过滤JSON(排除名称关键词/代码前缀)')
    status = Column(SmallInteger, nullable=False, default=1, comment='状态(1启用 0停用)')


class StrategyScreenBatch(AuditTimeMixin, Base):
    """策略选股计算批次。"""

    __tablename__ = 'strategy_screen_batch'
    __table_args__ = (
        {'comment': '策略选股计算批次表'},
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True, comment='记录ID')
    batch_id = Column(String(32), nullable=False, unique=True, index=True, comment='批次ID')
    formula_code = Column(String(32), nullable=False, index=True, comment='策略公式编码')
    calc_date = Column(Date, nullable=False, comment='计算日期')
    total_count = Column(BigInteger, nullable=False, default=0, comment='参与计算股票总数')
    selected_count = Column(BigInteger, nullable=False, default=0, comment='入选股票数')
    status = Column(String(20), nullable=False, default='running', comment='批次状态(running/completed/failed)')
    message = Column(String(500), nullable=True, comment='批次消息(失败原因等)')
    elapsed_seconds = Column(Numeric(10, 1), nullable=True, comment='计算耗时(秒)')


class StrategyScreenResult(AuditTimeMixin, Base):
    """策略选股计算结果。"""

    __tablename__ = 'strategy_screen_result'
    __table_args__ = (
        UniqueConstraint('batch_id', 'code', name='uq_strategy_screen_batch_code'),
        {'comment': '策略选股结果表'},
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True, comment='记录ID')
    batch_id = Column(String(32), nullable=False, index=True, comment='批次ID')
    formula_code = Column(String(32), nullable=False, index=True, comment='策略公式编码')
    code = Column(String(6), nullable=False, index=True, comment='6位股票代码')
    name = Column(String(100), nullable=True, comment='股票简称')
    calc_date = Column(Date, nullable=False, comment='计算日期')
    selected = Column(SmallInteger, nullable=False, default=0, comment='是否入选(全部条件通过)')
    condition_results = Column(JSON, nullable=True, comment='各条件通过情况JSON')
    metrics = Column(JSON, nullable=True, comment='条件指标值JSON')
    fail_reason = Column(String(255), nullable=True, comment='未通过条件汇总')
