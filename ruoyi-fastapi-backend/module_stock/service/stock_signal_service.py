"""基于 Backtrader 迷你重放的当日交易信号计算服务。"""

import contextlib
import io
from datetime import datetime
from typing import Any

from exceptions.exception import ServiceException
from module_stock.service.stock_strategy_service import StockStrategyService
from utils.log_util import logger


class StockSignalService:
    """在最新一根 K 线上重放策略并读取其持有/买入/卖出信号。"""

    @classmethod
    def compute_signal(
        cls,
        strategy_name: str,
        code: str,
        strategy_params: dict[str, Any] | None,
        end_date: str,
        close_price: float | None = None,
    ) -> dict[str, Any]:
        """
        加载历史日线并（可选）追加当日快照收盘价，仅重放最后一根 K 线读取信号。

        :return: {'signal': 买入/卖出/持有, 'reason': str, 'close': float | None}
        """
        try:
            import backtrader as bt  # noqa: PLC0415

            from youw_test.strategies import load_strategy  # noqa: PLC0415
        except ImportError as exc:
            raise ServiceException(message='缺少 Backtrader 或其运行依赖') from exc

        strategy_cls = load_strategy(strategy_name)
        params = StockStrategyService._coerce_strategy_params(strategy_name, strategy_params or {})
        warmup_bars = StockStrategyService._strategy_warmup_bars(strategy_cls, params)
        data_start = StockStrategyService._warmup_start_date(str(end_date)[:10], warmup_bars)
        data = StockStrategyService._load_stock_data(code, data_start, str(end_date)[:10])
        if data is None or data.empty:
            return {'signal': '持有', 'reason': '无历史行情数据', 'close': None}

        target = datetime.strptime(str(end_date)[:10], '%Y-%m-%d').date()
        last_date = data.index[-1].date()
        if last_date < target and close_price is not None:
            appended = StockStrategyService._finite(close_price)
            if appended is not None and appended > 0:
                import pandas as pd  # noqa: PLC0415

                row = pd.DataFrame(
                    {'open': [appended], 'high': [appended], 'low': [appended], 'close': [appended], 'volume': [0]},
                    index=[pd.Timestamp(target)],
                )
                data = pd.concat([data, row])
                data = data[~data.index.duplicated(keep='last')].sort_index()

        if data.empty:
            return {'signal': '持有', 'reason': '无有效历史行情数据', 'close': None}

        final_date = data.index[-1].date()
        logs = io.StringIO()
        with contextlib.redirect_stdout(logs):
            cerebro = bt.Cerebro(stdstats=False)
            cerebro.adddata(bt.feeds.PandasData(dataname=data), name=code)
            cerebro.addstrategy(StockStrategyService._live_start_strategy(strategy_cls, final_date), **params)
            cerebro.broker.setcash(1000000)
            strategy = cerebro.run()[0]

        signal = getattr(strategy, 'signal', None) or '持有'
        reason = getattr(strategy, 'signal_reason', '') or ''
        last_close = StockStrategyService._finite(float(data['close'].iloc[-1]))
        logger.bind(strategy_name=strategy_name, code=code, end_date=str(end_date)[:10], signal=signal).debug('交易信号计算完成')
        return {'signal': signal, 'reason': reason, 'close': last_close}

    # ---------------------------------------------------------------- 组合策略信号
    @classmethod
    def compute_portfolio_signal(  # noqa: PLR0912, PLR0915
        cls,
        strategy_name: str,
        codes: list[str],
        strategy_params: dict[str, Any] | None,
        end_date: str,
        close_prices: dict[str, float | None] | None = None,
        benchmark_code: str = '000300',
        benchmark_close_price: float | None = None,
        initial_cash: float = 1_000_000,
    ) -> dict[str, Any]:
        """重放组合策略并返回最新目标持仓，供模拟盘对比实际持仓生成信号。

        与 compute_signal 不同，组合策略必须同时看到基准行情和整个股票池。
        返回值中的 target_codes 已合并“最新持仓 + 仍存活的买入/卖出订单”。
        """
        try:
            import backtrader as bt  # noqa: PLC0415
            import pandas as pd  # noqa: PLC0415

            from youw_test.strategies import load_strategy  # noqa: PLC0415
        except ImportError as exc:
            raise ServiceException(message='缺少 Backtrader 或其运行依赖') from exc

        unique_codes = list(dict.fromkeys(str(code or '').strip() for code in codes if str(code or '').strip()))
        if not unique_codes:
            raise ServiceException(message='组合策略标的池不能为空')
        if benchmark_code in unique_codes:
            unique_codes.remove(benchmark_code)
        if not unique_codes:
            raise ServiceException(message='组合策略标的池不能只包含基准代码')

        strategy_cls = load_strategy(strategy_name)
        params = StockStrategyService._coerce_strategy_params(strategy_name, strategy_params or {})
        warmup_bars = StockStrategyService._strategy_warmup_bars(strategy_cls, params)
        data_start = StockStrategyService._warmup_start_date(str(end_date)[:10], warmup_bars)
        target_date = datetime.strptime(str(end_date)[:10], '%Y-%m-%d').date()
        prices = dict(close_prices or {})

        benchmark_data = StockStrategyService._load_stock_data(benchmark_code, data_start, str(end_date)[:10])
        benchmark_data = cls._append_close_row(
            benchmark_data,
            target_date,
            benchmark_close_price,
            pd=pd,
        )
        if benchmark_data is None or benchmark_data.empty:
            raise ServiceException(message=f'未查询到基准{benchmark_code}的日线数据')
        if benchmark_data.index[-1].date() != target_date:
            actual_date = benchmark_data.index[-1].date().isoformat()
            raise ServiceException(message=f'基准{benchmark_code}行情仅到{actual_date}，请先同步基准日线')

        loaded_frames: dict[str, Any] = {}
        skipped: dict[str, str] = {}
        close_by_code: dict[str, float] = {}
        for code in unique_codes:
            data = StockStrategyService._load_stock_data(code, data_start, str(end_date)[:10])
            data = cls._append_close_row(data, target_date, prices.get(code), pd=pd)
            if data is None or data.empty:
                skipped[code] = '无历史行情数据'
                continue
            if data.index[-1].date() != target_date:
                skipped[code] = f'行情仅到{data.index[-1].date().isoformat()}'
                continue
            loaded_frames[code] = data
            close_by_code[code] = float(data['close'].iloc[-1])
        if not loaded_frames:
            raise ServiceException(message='标的池内没有任何可用行情数据')

        logs = io.StringIO()
        with contextlib.redirect_stdout(logs):
            cerebro = bt.Cerebro(stdstats=False)
            cerebro.adddata(bt.feeds.PandasData(dataname=benchmark_data), name=benchmark_code)
            for code, data in loaded_frames.items():
                cerebro.adddata(bt.feeds.PandasData(dataname=data), name=code)
            cerebro.addstrategy(_PortfolioIntentStrategy(strategy_cls), **params)
            cerebro.broker.setcash(float(initial_cash))
            strategy = cerebro.run()[0]

        pool_datas = getattr(strategy, '_pool_datas', None)
        if pool_datas is None:
            pool_datas = strategy.datas[1:]
        holdings = {
            data._name
            for data in pool_datas
            if strategy.getposition(data).size > 0
        }
        intents = list(getattr(strategy, '_portfolio_order_intents', {}).values())
        sell_codes = {item['code'] for item in intents if item['signal'] == '卖出'}
        buy_codes = {item['code'] for item in intents if item['signal'] == '买入'}
        target_codes = (holdings - sell_codes) | buy_codes
        reasons: dict[str, str] = {}
        for item in intents:
            if item['code'] in target_codes or item['signal'] == '卖出':
                reasons[item['code']] = item['reason']
        for code in target_codes:
            reasons.setdefault(code, '组合策略目标持仓')

        logger.bind(
            strategy_name=strategy_name,
            end_date=str(target_date),
            pool_size=len(unique_codes),
            loaded_size=len(loaded_frames),
            target_size=len(target_codes),
        ).debug('组合策略目标持仓计算完成')
        return {
            'strategy_name': strategy_name,
            'benchmark_code': benchmark_code,
            'signal_date': target_date.isoformat(),
            'target_codes': sorted(target_codes),
            'target_count': len(target_codes),
            'close_prices': close_by_code,
            'reasons': reasons,
            'skipped_codes': skipped,
        }

    @staticmethod
    def _append_close_row(data: Any, target_date: Any, close_price: float | None, *, pd: Any) -> Any:
        """若缺少目标日收盘价，则用当日收盘快照补齐一根K线。"""
        if data is None or getattr(data, 'empty', True):
            return data
        appended = StockStrategyService._finite(close_price)
        if appended is None or appended <= 0:
            return data
        if data.index[-1].date() >= target_date:
            return data
        volume = float(data['volume'].iloc[-1] or 0)
        if volume <= 0:
            volume = 1.0
        row = pd.DataFrame(
            {
                'open': [appended],
                'high': [appended],
                'low': [appended],
                'close': [appended],
                'volume': [volume],
            },
            index=[pd.Timestamp(target_date)],
        )
        data = pd.concat([data, row])
        return data[~data.index.duplicated(keep='last')].sort_index()


class _PortfolioIntentStrategy:
    """构造组合策略子类，记录重放结束后的存活订单意图。"""

    def __init__(self, strategy_cls: type) -> None:
        self._strategy_cls = strategy_cls

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        strategy_cls = self._strategy_cls

        class _Strategy(strategy_cls):
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                super().__init__(*args, **kwargs)
                self._portfolio_order_intents = {}

            def _order_reason(self, order: Any) -> str:
                pending = getattr(self, '_pending', {}).get(order.ref, {})
                meta = getattr(self, '_order_meta', {}).get(order.ref, {})
                return str(
                    meta.get('reason')
                    or pending.get('reason')
                    or self.signal_reason
                    or '组合策略调仓'
                )

            def notify_order(self, order: Any) -> None:
                code = getattr(order.data, '_name', None)
                if code:
                    if order.status in (order.Submitted, order.Accepted):
                        self._portfolio_order_intents[order.ref] = {
                            'code': str(code),
                            'signal': '买入' if order.isbuy() else '卖出',
                            'reason': self._order_reason(order),
                        }
                    elif order.status in (
                        order.Completed,
                        order.Canceled,
                        order.Margin,
                        order.Rejected,
                        order.Expired,
                    ):
                        self._portfolio_order_intents.pop(order.ref, None)
                super().notify_order(order)

        return _Strategy(*args, **kwargs)
