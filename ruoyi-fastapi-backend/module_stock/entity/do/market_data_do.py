"""股票与指数行情数据 MySQL 实体。"""


from sqlalchemy import BigInteger, Column, Date, Float, Numeric, String, UniqueConstraint

from common.mixin import AuditTimeMixin
from config.database import Base


class StockList(AuditTimeMixin, Base):
    """A股股票列表。"""

    __tablename__ = 'stock_list'
    __table_args__ = (
        UniqueConstraint('code', 'sse', name='uq_stock_list_code_sse'),
        {'comment': 'A股股票列表'},
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True, comment='记录ID')
    code = Column(String(12), nullable=False, index=True, comment='股票代码')
    name = Column(String(100), nullable=False, index=True, comment='股票名称')
    sse = Column(String(8), nullable=True, comment='市场：sh/sz/bj')
    ipo_date = Column(Date, nullable=True, comment='上市日期')
    out_date = Column(Date, nullable=True, comment='退市日期')
    status = Column(String(1), nullable=False, default='1', comment='状态：1上市，0退市')


class StockDay(AuditTimeMixin, Base):
    """股票日线数据。"""

    __tablename__ = 'stock_day'
    __table_args__ = (
        UniqueConstraint('code', 'date', name='uq_stock_day_code_date'),
        {'comment': '股票日线数据'},
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True, comment='记录ID')
    code = Column(String(12), nullable=False, index=True, comment='股票代码')
    date = Column(Date, nullable=False, comment='交易日期')
    open = Column(Numeric(20, 8), nullable=False, comment='开盘价')
    high = Column(Numeric(20, 8), nullable=False, comment='最高价')
    low = Column(Numeric(20, 8), nullable=False, comment='最低价')
    close = Column(Numeric(20, 8), nullable=False, comment='收盘价')
    vol = Column(Numeric(24, 4), nullable=False, comment='成交量')
    amount = Column(Numeric(24, 4), nullable=True, comment='成交额')
    date_stamp = Column(Float, nullable=True, comment='日期时间戳')
    time_stamp = Column(Float, nullable=True, comment='时间时间戳')


class IndexDay(AuditTimeMixin, Base):
    """指数日线数据。"""

    __tablename__ = 'index_day'
    __table_args__ = (
        UniqueConstraint('code', 'date', name='uq_index_day_code_date'),
        {'comment': '指数日线数据'},
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True, comment='记录ID')
    code = Column(String(12), nullable=False, index=True, comment='指数代码')
    date = Column(Date, nullable=False, comment='交易日期')
    open = Column(Numeric(20, 8), nullable=False, comment='开盘价')
    high = Column(Numeric(20, 8), nullable=False, comment='最高价')
    low = Column(Numeric(20, 8), nullable=False, comment='最低价')
    close = Column(Numeric(20, 8), nullable=False, comment='收盘价')
    vol = Column(Numeric(24, 4), nullable=False, comment='成交量')
    amount = Column(Numeric(24, 4), nullable=True, comment='成交额')
    date_stamp = Column(Float, nullable=True, comment='日期时间戳')
    time_stamp = Column(Float, nullable=True, comment='时间时间戳')


class StockRealtime(AuditTimeMixin, Base):
    """股票实时行情快照，按股票和交易日保存最新一条。"""

    __tablename__ = 'stock_realtime'
    __table_args__ = (
        UniqueConstraint('code', 'date', name='uq_stock_realtime_code_date'),
        {'comment': '股票实时行情快照'},
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True, comment='记录ID')
    code = Column(String(12), nullable=False, index=True, comment='股票代码')
    date = Column(Date, nullable=False, comment='行情日期')
    price = Column(Numeric(20, 8), nullable=False, comment='最新价')
    open = Column(Numeric(20, 8), nullable=True, comment='开盘价')
    high = Column(Numeric(20, 8), nullable=True, comment='最高价')
    low = Column(Numeric(20, 8), nullable=True, comment='最低价')
    pre_close = Column(Numeric(20, 8), nullable=True, comment='昨收价')
    volume = Column(Numeric(24, 4), nullable=True, comment='成交量')
    amount = Column(Numeric(24, 4), nullable=True, comment='成交额')
    quote_time = Column(String(40), nullable=True, comment='行情更新时间')
