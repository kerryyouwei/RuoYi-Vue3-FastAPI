"""ML增强海龟策略。

完整海龟交易逻辑（通道突破入场、ATR 仓位、分批加仓、ATR 止损/通道退出）
+ 走前式 ML 过滤：GradientBoostingClassifier 预测突破成功率，
ML 概率 >= ml_threshold 才允许首次入场；已持仓后的加仓、止损、退出不受 ML 过滤。

走前式训练：每次突破信号发生时，只用"标签已完成"（突破日 + label_horizon 内）
的历史突破样本训练/预测，训练数据截止到当前 bar，避免未来数据泄露。
"""

import numpy as np
import pandas as pd
import talib
import backtrader as bt

from .base import BaseStrategy

DISPLAY_NAME = "ML增强海龟策略"
CATEGORY = "code"
IS_PORTFOLIO = False
DESCRIPTION = "完整海龟逻辑（ATR仓位/分批加仓/止损）+ 走前式 GradientBoosting ML 过滤首次入场，防假突破。"

ADX_PERIOD = 14
RSI_PERIOD = 14
VOL_MA_PERIOD = 20

FEATURE_COLUMNS = [
    "atr_ratio",
    "adx",
    "vol_ratio",
    "rsi",
    "breakout_strength",
    "momentum_5d",
    "consolidation_days",
    "atr_change",
]


def _warmup_index(entry_period, atr_period):
    return max(entry_period, atr_period, ADX_PERIOD, RSI_PERIOD, VOL_MA_PERIOD) + 20


def _indicators(frame, entry_period, atr_period):
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    volume = frame["volume"].to_numpy(dtype=np.float64)
    atr = talib.ATR(high, low, close, timeperiod=atr_period)
    adx = talib.ADX(high, low, close, timeperiod=ADX_PERIOD)
    rsi = talib.RSI(close, timeperiod=RSI_PERIOD)
    vol_ma = talib.SMA(volume, timeperiod=VOL_MA_PERIOD)
    donchian = pd.Series(high).rolling(entry_period).max().shift(1).to_numpy()
    return high, low, close, volume, atr, adx, rsi, vol_ma, donchian


def _consolidation_days(i, close, donchian, stop_idx):
    """统计突破前的连续盘整天数（从 i-1 向前数，直到上次突破或预热起点）。"""
    days = 0
    for j in range(i - 1, stop_idx, -1):
        if np.isnan(donchian[j]) or close[j] > donchian[j]:
            break
        days += 1
    return days


def _breakout_feature(i, close, volume, atr, adx, rsi, vol_ma, donchian, min_idx):
    """在第 i 根 bar 处提取突破特征；非突破点或指标无效时返回 None。"""
    if np.isnan(donchian[i]) or close[i] <= donchian[i]:
        return None
    if np.isnan(atr[i]) or atr[i] <= 0:
        return None
    if np.isnan(adx[i]) or np.isnan(rsi[i]):
        return None
    if np.isnan(vol_ma[i]) or vol_ma[i] <= 0:
        return None
    momentum_5d = close[i] / close[i - 5] - 1 if i >= 5 else 0.0
    atr_change = 0.0
    if i >= 5 and not np.isnan(atr[i - 5]) and atr[i - 5] > 0:
        atr_change = atr[i] / atr[i - 5] - 1
    return {
        "atr_ratio": atr[i] / close[i],
        "adx": adx[i],
        "vol_ratio": volume[i] / vol_ma[i],
        "rsi": rsi[i],
        "breakout_strength": (close[i] - donchian[i]) / atr[i],
        "momentum_5d": momentum_5d,
        "consolidation_days": _consolidation_days(i, close, donchian, min_idx),
        "atr_change": atr_change,
    }


def build_training_samples(
    frame,
    entry_period=20,
    atr_period=20,
    label_horizon=5,
    label_gain=0.02,
):
    """从日线 DataFrame 提取突破样本特征与标签。

    标签：突破后 label_horizon 个交易日内最高收盘涨幅 > label_gain 记为 1，否则 0。
    标签未完成（突破日 + label_horizon 超出数据范围）的样本直接跳过，不产生未来数据泄露。
    """
    if frame is None or len(frame) == 0:
        return pd.DataFrame(columns=FEATURE_COLUMNS), np.array([], dtype=int)
    _, _, close, _, atr, adx, rsi, vol_ma, donchian = _indicators(frame, entry_period, atr_period)
    min_idx = _warmup_index(entry_period, atr_period)
    rows, labels, indices = [], [], []
    for i in range(min_idx, len(frame)):
        feat = _breakout_feature(i, close, frame["volume"].to_numpy(dtype=np.float64), atr, adx, rsi, vol_ma, donchian, min_idx)
        if feat is None:
            continue
        if i + label_horizon >= len(frame):
            continue
        future_max = close[i + 1 : i + 1 + label_horizon].max()
        rows.append(feat)
        labels.append(1 if future_max / close[i] - 1 > label_gain else 0)
        indices.append(frame.index[i])
    if not rows:
        return pd.DataFrame(columns=FEATURE_COLUMNS), np.array([], dtype=int)
    features = pd.DataFrame(rows, index=pd.Index(indices), columns=FEATURE_COLUMNS)
    return features, np.array(labels, dtype=int)


def train_model(features, labels, min_train_samples=10):
    """训练 GradientBoostingClassifier（浅树防过拟合）；样本不足或类别单一时返回 None。"""
    if features is None or len(features) < min_train_samples:
        return None
    if len(set(np.asarray(labels).tolist())) < 2:
        return None
    from sklearn.ensemble import GradientBoostingClassifier

    model = GradientBoostingClassifier(
        n_estimators=80,
        max_depth=3,
        learning_rate=0.1,
        min_samples_leaf=3,
        random_state=42,
    )
    model.fit(features, labels)
    return model


def breakout_probability(model, features):
    """返回突破样本属于"真突破"（标签 1）的概率。"""
    if model is None:
        return None
    proba = model.predict_proba(pd.DataFrame([features], columns=FEATURE_COLUMNS))
    classes = list(getattr(model, "classes_", [0, 1]))
    if 1 not in classes:
        return 0.0
    return float(proba[0, classes.index(1)])


class Strategy(BaseStrategy):
    params = (
        ("entry_period", 20),
        ("exit_period", 10),
        ("atr_period", 20),
        ("risk_pct", 0.01),
        ("max_units", 4),
        ("add_n", 0.5),
        ("stop_n", 2.0),
        ("ml_threshold", 0.5),
        ("train_codes", "600519,300750,510300,688981,601318,159941"),
        ("train_history_days", 750),
        ("retrain_interval_bars", 20),
        ("min_train_samples", 10),
        ("label_horizon", 5),
        ("label_gain", 0.02),
    )

    def __init__(self):
        super().__init__()
        self.entry_high = bt.indicators.Highest(
            self.data.high(-1), period=self.p.entry_period
        )
        self.exit_low = bt.indicators.Lowest(
            self.data.low(-1), period=self.p.exit_period
        )
        self.atr = bt.indicators.ATR(period=self.p.atr_period)
        self.units = 0
        self.entry_prices = []
        self.stop_price = 0.0
        self.last_add_price = 0.0
        self.ml_model = None
        self.ml_trained_bar = None
        self.ml_skipped_reason = ""
        self.ml_passed = 0
        self.ml_filtered = 0

    # ---------- 数据与样本 ----------

    def _current_frame(self):
        """把 Backtrader 数据线转为与训练一致的日线 DataFrame（仅截至当前 bar）。"""
        size = len(self.data)
        dates = [self.data.datetime.date(-(size - 1 - k)) for k in range(size)]
        return pd.DataFrame(
            {
                "open": np.array(self.data.open.get(size=size), dtype=np.float64),
                "high": np.array(self.data.high.get(size=size), dtype=np.float64),
                "low": np.array(self.data.low.get(size=size), dtype=np.float64),
                "close": np.array(self.data.close.get(size=size), dtype=np.float64),
                "volume": np.array(self.data.volume.get(size=size), dtype=np.float64),
            },
            index=pd.DatetimeIndex(pd.to_datetime(dates)),
        )

    def _fetch_external_frame(self, code, start, end):
        """从平台数据库读取外部训练标的日线；不可用时返回 None。"""
        try:
            from module_stock.dao.market_data_dao import MarketDataDao

            return MarketDataDao.fetch_daily_frame(code, start, end)
        except Exception:
            return None

    def _collect_training_samples(self, end_date):
        """收集截止 end_date 的突破训练样本：外部标的 + 当前回测标的回退。"""
        start = (end_date - pd.Timedelta(days=self.p.train_history_days)).date().isoformat()
        end = end_date.date().isoformat()
        all_features, all_labels = [], []
        for code in [c.strip() for c in str(self.p.train_codes).split(",") if c.strip()]:
            frame = self._fetch_external_frame(code, start, end)
            if frame is None or frame.empty:
                continue
            features, labels = build_training_samples(
                frame,
                self.p.entry_period,
                self.p.atr_period,
                self.p.label_horizon,
                self.p.label_gain,
            )
            if len(features):
                all_features.append(features)
                all_labels.append(labels)
        target_frame = None
        if self.data._name:
            target_frame = self._fetch_external_frame(self.data._name, start, end)
        if target_frame is None or target_frame.empty:
            target_frame = self._current_frame()
        features, labels = build_training_samples(
            target_frame,
            self.p.entry_period,
            self.p.atr_period,
            self.p.label_horizon,
            self.p.label_gain,
        )
        if len(features):
            all_features.append(features)
            all_labels.append(labels)
        if not all_features:
            return pd.DataFrame(columns=FEATURE_COLUMNS), np.array([], dtype=int)
        return pd.concat(all_features).sort_index(), np.concatenate(all_labels)

    # ---------- ML 模型管理 ----------

    def _ensure_model(self):
        """按 retrain_interval_bars 节流的走前式训练；失败时记录原因并保持空仓。"""
        bar_index = len(self.data) - 1
        if (
            self.ml_trained_bar is not None
            and bar_index - self.ml_trained_bar < self.p.retrain_interval_bars
        ):
            return
        end_date = pd.Timestamp(self.data.datetime.date(0))
        features, labels = self._collect_training_samples(end_date)
        model = train_model(features, labels, self.p.min_train_samples)
        self.ml_trained_bar = bar_index
        if model is None:
            if self.ml_model is None:
                self.ml_skipped_reason = (
                    f"训练样本不足({len(features)}<{self.p.min_train_samples})"
                    "或标签类别单一，保持空仓不交易"
                )
                self.log(f"ML模型不可用: {self.ml_skipped_reason}")
            return
        self.ml_model = model
        self.ml_skipped_reason = ""

    # ---------- 交易逻辑 ----------

    def _calc_unit_size(self, atr_value):
        """ATR 仓位：按 risk_pct / ATR 计算买入股数，A 股按手（100 股）向下取整。"""
        if atr_value is None or np.isnan(atr_value) or atr_value <= 0:
            return 0
        value = float(self.broker.getvalue())
        return max(int(value * self.p.risk_pct / atr_value // 100) * 100, 100)

    def _live_breakout_feature(self):
        """在当前 bar 提取突破特征；非突破点返回 (None, None, atr)。"""
        frame = self._current_frame()
        i = len(frame) - 1
        _, _, close, _, atr, adx, rsi, vol_ma, donchian = _indicators(
            frame, self.p.entry_period, self.p.atr_period
        )
        min_idx = _warmup_index(self.p.entry_period, self.p.atr_period)
        if i < min_idx:
            return None, None, atr[i] if len(atr) else None
        feat = _breakout_feature(
            i, close, frame["volume"].to_numpy(dtype=np.float64), atr, adx, rsi, vol_ma, donchian, min_idx
        )
        return feat, close[i], atr[i]

    def _submit_buy(self, size, reason):
        self.signal = "买入"
        self.signal_reason = reason
        self.log(f"买入信号({reason}): close={self.data.close[0]:.2f}, 数量={size}")
        self.pending_order = self.buy(size=size)

    def next(self):
        if self.pending_order is not None:
            return
        atr_value = self.atr[0]
        if np.isnan(atr_value) or atr_value <= 0:
            return

        if not self.position:
            feat, close_v, atr_v = self._live_breakout_feature()
            if feat is None:
                return
            self._ensure_model()
            if self.ml_model is None:
                return
            prob = breakout_probability(self.ml_model, feat)
            if prob < self.p.ml_threshold:
                self.ml_filtered += 1
                return
            self.ml_passed += 1
            size = self._calc_unit_size(atr_v)
            if size <= 0:
                return
            self._submit_buy(size, f"ML通过(概率{prob:.2f})且突破前N日高点")
        else:
            close = self.data.close[0]
            if close < self.stop_price:
                self.close_position("ATR止损")
                return
            if close < self.exit_low[0]:
                self.close_position("跌破退出通道")
                return
            if self.units < self.p.max_units:
                if close >= self.last_add_price + self.p.add_n * atr_value:
                    size = self._calc_unit_size(atr_value)
                    cash = float(self.broker.getcash())
                    if size > 0 and cash > close * size * 1.01:
                        self._submit_buy(size, "ATR分批加仓")

    def notify_order(self, order):
        super().notify_order(order)
        if order.status == order.Completed:
            if order.isbuy():
                fill_price = order.executed.price
                self.entry_prices.append(fill_price)
                self.units = len(self.entry_prices)
                self.stop_price = fill_price - self.p.stop_n * self.atr[0]
                self.last_add_price = fill_price
            elif order.issell():
                self.units = 0
                self.entry_prices = []
                self.stop_price = 0.0
                self.last_add_price = 0.0
