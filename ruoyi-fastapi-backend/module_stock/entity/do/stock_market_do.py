
from sqlalchemy import BigInteger, Column, Date, DateTime, Numeric, String, UniqueConstraint

from config.database import Base
from utils.time_util import TimezoneUtil


class StockListCache(Base):
    """A股股票列表本地缓存（原MongoDB stock_list集合的MySQL替代）。"""

    __tablename__ = 'stock_list_cache'
    __table_args__ = (
        UniqueConstraint('pure_code', name='uq_stock_list_pure_code'),
        {'comment': 'A股股票列表缓存表'},
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    code = Column(String(12), nullable=False, comment='Baostock代码，如sh.600000')
    pure_code = Column(String(6), nullable=False, comment='6位股票代码')
    name = Column(String(100), nullable=True, comment='股票名称')
    sse = Column(String(2), nullable=False, default='sz', comment='市场：sh上海，sz深圳')
    ipo_date = Column(Date, nullable=True, comment='上市日期')
    out_date = Column(Date, nullable=True, comment='退市日期')
    status = Column(String(1), nullable=False, default='1', comment='状态：1上市，0退市')
    update_time = Column(DateTime, nullable=True, default=TimezoneUtil.utc_now, onupdate=TimezoneUtil.utc_now, comment='更新时间')


class StockRealtimeSnapshot(Base):
    """实时行情快照（原MongoDB stock_realtime集合的MySQL替代）。"""

    __tablename__ = 'stock_realtime_snapshot'
    __table_args__ = (
        UniqueConstraint('code', 'snap_date', name='uq_stock_realtime_code_date'),
        {'comment': '实时行情快照表'},
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    code = Column(String(6), nullable=False, comment='6位股票代码')
    snap_date = Column(Date, nullable=False, comment='快照日期')
    price = Column(Numeric(12, 4), nullable=True, comment='最新价/收盘价')
    open = Column(Numeric(12, 4), nullable=True, comment='开盘价')
    high = Column(Numeric(12, 4), nullable=True, comment='最高价')
    low = Column(Numeric(12, 4), nullable=True, comment='最低价')
    pre_close = Column(Numeric(12, 4), nullable=True, comment='昨收价')
    volume = Column(Numeric(20, 2), nullable=True, comment='成交量')
    amount = Column(Numeric(20, 2), nullable=True, comment='成交额')
    update_time = Column(DateTime, nullable=True, default=TimezoneUtil.utc_now, onupdate=TimezoneUtil.utc_now, comment='更新时间')


class IndexDayCache(Base):
    """指数日线本地缓存（原MongoDB index_day集合的MySQL替代）。"""

    __tablename__ = 'index_day_cache'
    __table_args__ = (
        UniqueConstraint('code', 'trade_date', name='uq_index_day_code_date'),
        {'comment': '指数日线缓存表'},
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    code = Column(String(12), nullable=False, comment='Baostock代码，如sh.000300')
    pure_code = Column(String(6), nullable=False, comment='6位指数代码')
    trade_date = Column(Date, nullable=False, comment='交易日期')
    open = Column(Numeric(12, 4), nullable=True, comment='开盘价')
    high = Column(Numeric(12, 4), nullable=True, comment='最高价')
    low = Column(Numeric(12, 4), nullable=True, comment='最低价')
    close = Column(Numeric(12, 4), nullable=True, comment='收盘价')
    volume = Column(Numeric(20, 2), nullable=True, comment='成交量')
    amount = Column(Numeric(20, 2), nullable=True, comment='成交额')
    update_time = Column(DateTime, nullable=True, default=TimezoneUtil.utc_now, onupdate=TimezoneUtil.utc_now, comment='更新时间')
