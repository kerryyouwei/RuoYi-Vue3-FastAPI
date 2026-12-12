"""ADX趋势过滤海龟策略。

在经典海龟通道突破的基础上，用 ADX(平均趋向指数) 作为入场"门卫"：
- ADX >= 阈值：市场有趋势，允许海龟突破买入；
- ADX < 阈值：市场震荡，拒绝入场，过滤假突破。
已持仓后只使用退出通道卖出，ADX 不影响退出逻辑。
"""

import numpy as np
import talib
import backtrader as bt

from .base import BaseStrategy

DISPLAY_NAME = "ADX趋势过滤海龟策略"
CATEGORY = "code"
IS_PORTFOLIO = False
DESCRIPTION = "海龟通道突破 + talib.ADX 趋势强度过滤开仓，跌破退出通道卖出，过滤震荡市假突破。"


class Strategy(BaseStrategy):
    params = (
        ("entry_period", 20),
        ("exit_period", 10),
        ("adx_period", 14),
        ("adx_threshold", 15),
    )

    def __init__(self):
        super().__init__()
        self.entry_high = bt.indicators.Highest(
            self.data.high(-1), period=self.p.entry_period
        )
        self.exit_low = bt.indicators.Lowest(
            self.data.low(-1), period=self.p.exit_period
        )

    def _calc_adx(self):
        """用 talib 计算当前 ADX 值，早期结果为 NaN 时按 0.0 处理以阻止入场。"""
        size = len(self.data)
        high = np.array(self.data.high.get(size=size), dtype=np.float64)
        low = np.array(self.data.low.get(size=size), dtype=np.float64)
        close = np.array(self.data.close.get(size=size), dtype=np.float64)
        adx = talib.ADX(high, low, close, timeperiod=self.p.adx_period)
        return adx[-1] if not np.isnan(adx[-1]) else 0.0

    def next(self):
        if not self.position:
            if self._calc_adx() < self.p.adx_threshold:
                return
            if self.data.close[0] > self.entry_high[0]:
                self.buy_position("ADX达标且突破前N日高点")
        elif self.data.close[0] < self.exit_low[0]:
            self.close_position("跌破退出通道")
