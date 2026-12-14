"""ML增强缠论策略。

缠论三买入场 + 走前式 ML 过滤：GradientBoostingClassifier 预测三买信号成功率，
ML 概率 >= ml_threshold 才允许买入。退出路径：止盈（take_profit_pct）、
跌破三买对应中枢 ZG 止损（无效时用默认止损比例 stop_loss_pct）、三卖信号。

三买判定默认严格（b3_tolerance_pct=0）：回抽低点必须高于中枢上沿 ZG（教科书
三买，与附件 8-ML增强缠论策略.py 口径一致）；真实行情中严格三买触发较少，
调大该值（如 0.08）可放宽为"类三买"以增加信号量。

走前式训练：每次三买信号发生时，只用"标签已完成"（信号确认日 + label_horizon 内，
且标签完成日早于当前 bar）的历史三买样本训练/预测，训练数据截止到当前 bar，
避免未来数据泄露。附件 8-ML增强缠论策略.md 中的离线训练脚本不沿用，
LightGBM/XGBoost 由已安装的 scikit-learn GradientBoostingClassifier 替代。
"""

import numpy as np
import pandas as pd
import talib
import backtrader as bt

from .base import BaseStrategy
from ._chan_analyzer import ChanSignal, BUY_SIGNAL, SELL_SIGNAL, find_signals

DISPLAY_NAME = "ML增强缠论策略"
CATEGORY = "code"
IS_PORTFOLIO = False
DESCRIPTION = (
    "缠论三买信号 + 走前式 GradientBoosting ML 过滤入场；"
    "止盈/中枢ZG止损/三卖平仓，防未来数据泄露。"
)

ADX_PERIOD = 14
RSI_PERIOD = 14
VOL_MA_PERIOD = 20
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9
# 运行时缠论结构识别（分型/笔/中枢）+ 指标预热所需的最少 bar 数
MIN_STRUCTURE_BARS = 60

FEATURE_COLUMNS = [
    "zs_height_ratio",
    "zs_width",
    "bi_in_zs",
    "bi_slope",
    "atr_ratio",
    "adx",
    "vol_ratio",
    "rsi",
    "macd_hist",
    "momentum_10d",
]


def _indicators(frame):
    high = frame["high"].to_numpy(dtype=np.float64)
    low = frame["low"].to_numpy(dtype=np.float64)
    close = frame["close"].to_numpy(dtype=np.float64)
    volume = frame["volume"].to_numpy(dtype=np.float64)
    atr = talib.ATR(high, low, close, timeperiod=14)
    adx = talib.ADX(high, low, close, timeperiod=ADX_PERIOD)
    rsi = talib.RSI(close, timeperiod=RSI_PERIOD)
    vol_ma = talib.SMA(volume, timeperiod=VOL_MA_PERIOD)
    _, _, macd_hist = talib.MACD(
        close, fastperiod=MACD_FAST, slowperiod=MACD_SLOW, signalperiod=MACD_SIGNAL
    )
    return close, atr, adx, rsi, vol_ma, macd_hist


def signal_feature(frame, signal: ChanSignal, ind=None):
    """在信号确认 bar 处提取三买特征；指标无效（NaN）时返回 None。

    特征定义与需求附件保持一致：
    - zs_height_ratio: 中枢高度(ZG-ZD)占确认日收盘价的比例。
    - zs_width: 中枢包含的K线数（盘整越久，突破能量越大）。
    - bi_in_zs: 中枢内的笔数（标准中枢3笔，更多笔=更强的共识）。
    - bi_slope: 离开笔的斜率（上升力度，按日度化并×100对齐附件量纲）。
    - macd_hist: MACD柱状值 / 价格 × 100（对齐附件的归一化方式）。
    """
    t = signal.confirm_index
    if t <= 0 or t >= len(frame):
        return None
    if ind is None:
        ind = _indicators(frame)
    close, atr, adx, rsi, vol_ma, macd_hist = ind
    if np.isnan(atr[t]) or atr[t] <= 0:
        return None
    if np.isnan(adx[t]) or np.isnan(rsi[t]):
        return None
    if np.isnan(vol_ma[t]) or vol_ma[t] <= 0:
        return None
    if np.isnan(macd_hist[t]):
        return None
    zs_span = signal.zg - signal.zd
    if zs_span <= 0:
        return None
    momentum_10d = float(close[t] / close[t - 10] - 1) if t >= 10 else 0.0
    leave = signal.leave
    bi_slope = (
        (leave.end.price - leave.start.price)
        / leave.start.price
        / max(leave.raw_bars, 1)
        * 100
    )
    return {
        "zs_height_ratio": float(zs_span / close[t]),
        "zs_width": float(signal.pivot_raw_end - signal.pivot_raw_start),
        "bi_in_zs": float(signal.bi_count),
        "bi_slope": float(bi_slope),
        "atr_ratio": float(atr[t] / close[t]),
        "adx": float(adx[t]),
        "vol_ratio": float(frame["volume"].iat[t] / vol_ma[t]),
        "rsi": float(rsi[t]),
        "macd_hist": float(macd_hist[t] / close[t] * 100),
        "momentum_10d": momentum_10d,
    }


def build_training_samples(
    frame,
    label_horizon=20,
    label_gain=0.05,
    buy_tolerance=0.0,
):
    """从日线 DataFrame 提取三买样本特征与标签。

    标签：信号确认后 label_horizon 个交易日内最高收盘涨幅 > label_gain 记为 1，否则 0。
    标签未完成（确认日 + label_horizon 超出数据范围）的样本直接跳过，
    保证确认日与标签完成日都早于"当前 bar"（frame 末尾），不产生未来数据泄露。
    buy_tolerance 与实盘 find_signals 口径一致（三买回抽容忍度）。
    """
    empty = (pd.DataFrame(columns=FEATURE_COLUMNS), np.array([], dtype=int))
    if frame is None or len(frame) == 0:
        return empty
    signals = [
        s for s in find_signals(frame, buy_tolerance) if s.kind == BUY_SIGNAL
    ]
    if not signals:
        return empty
    ind = _indicators(frame)
    rows, labels, indices = [], [], []
    close = ind[0]
    for signal in signals:
        t = signal.confirm_index
        if t + label_horizon >= len(frame):
            continue
        feat = signal_feature(frame, signal, ind)
        if feat is None:
            continue
        future_max = close[t + 1 : t + 1 + label_horizon].max()
        rows.append(feat)
        labels.append(1 if future_max / close[t] - 1 > label_gain else 0)
        indices.append(frame.index[t])
    if not rows:
        return empty
    features = pd.DataFrame(rows, index=pd.Index(indices), columns=FEATURE_COLUMNS)
    return features, np.array(labels, dtype=int)


def train_model(features, labels, min_train_samples=10):
    """训练 GradientBoostingClassifier（浅树+正则化防过拟合）；样本不足或类别单一时返回 None。"""
    if features is None or len(features) < min_train_samples:
        return None
    if len(set(np.asarray(labels).tolist())) < 2:
        return None
    from sklearn.ensemble import GradientBoostingClassifier

    model = GradientBoostingClassifier(
        n_estimators=60,
        max_depth=3,
        learning_rate=0.1,
        min_samples_leaf=2,
        random_state=42,
    )
    model.fit(features, labels)
    return model


def buy_probability(model, features):
    """返回三买样本属于"成功"（标签 1）的概率。"""
    if model is None:
        return None
    proba = model.predict_proba(pd.DataFrame([features], columns=FEATURE_COLUMNS))
    classes = list(getattr(model, "classes_", [0, 1]))
    if 1 not in classes:
        return 0.0
    return float(proba[0, classes.index(1)])


class Strategy(BaseStrategy):
    params = (
        ("ml_threshold", 0.5),
        # 三买回抽容忍度：回抽低点不跌破 ZG×(1-容忍度) 即有效（0 为教科书严格三买，
        # 与附件 8-ML增强缠论策略.py 口径一致）。调大（如 0.08）放宽为"类三买"，
        # 信号更频繁但质量下降。
        ("b3_tolerance_pct", 0),
        ("take_profit_pct", 0.15),
        ("stop_loss_pct", 0.07),
        ("train_codes", "600519,300750,000001,688981,601318,159941"),
        # 批量回测时由平台自动注入股票池代码（逗号分隔）；股票池标的与
        # train_codes 去重后一并加入走前式训练样本。留空则只用 train_codes。
        ("pool_codes", ""),
        ("train_history_days", 750),
        ("retrain_interval_bars", 20),
        ("min_train_samples", 10),
        ("label_horizon", 20),
        ("label_gain", 0.05),
        ("lookback_bars", 30),  # 平台预热回看窗口：启动前预加载历史 bar，保证缠论结构识别有上下文
        ("all_in", True),
        ("trade_size", 1000),
    )

    def __init__(self):
        super().__init__()
        self.ml_model = None
        self.ml_trained_bar = None
        self.ml_skipped_reason = ""
        self.ml_passed = 0
        self.ml_filtered = 0
        self.entry_price = 0.0
        self.stop_price = 0.0
        self.take_profit_price = 0.0
        self.pending_signal = None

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
        """收集截止 end_date 的三买训练样本：固定训练标的 + 股票池标的 + 当前回测标的回退。"""
        start = (end_date - pd.Timedelta(days=self.p.train_history_days)).date().isoformat()
        end = end_date.date().isoformat()
        # 固定训练标的在前，股票池标的去重追加
        codes: list[str] = []
        for source in (str(self.p.train_codes), str(self.p.pool_codes)):
            for c in source.split(","):
                c = c.strip()
                if c and c not in codes:
                    codes.append(c)
        all_features, all_labels = [], []
        for code in codes:
            frame = self._fetch_external_frame(code, start, end)
            if frame is None or frame.empty:
                continue
            features, labels = build_training_samples(
                frame,
                self.p.label_horizon,
                self.p.label_gain,
                self.p.b3_tolerance_pct,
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
            self.p.label_horizon,
            self.p.label_gain,
            self.p.b3_tolerance_pct,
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

    def _latest_signals(self, frame):
        """当前 bar 上新确认的信号（确认日等于最新 bar，避免用到尚未确认的信号）。"""
        last = len(frame) - 1
        return [
            s
            for s in find_signals(frame, self.p.b3_tolerance_pct)
            if s.confirm_index == last
        ]

    def next(self):
        if self.pending_order is not None:
            return
        frame = self._current_frame()
        # 缠论结构（分型/笔/中枢）与指标预热需要足够的回看窗口
        if len(frame) < MIN_STRUCTURE_BARS:
            return
        signals = self._latest_signals(frame)

        if not self.position:
            buys = [s for s in signals if s.kind == BUY_SIGNAL]
            if not buys:
                return
            signal = buys[-1]
            self._ensure_model()
            if self.ml_model is None:
                return
            feat = signal_feature(frame, signal)
            if feat is None:
                return
            prob = buy_probability(self.ml_model, feat)
            if prob < self.p.ml_threshold:
                self.ml_filtered += 1
                self.log(
                    f"三买信号被ML过滤(概率{prob:.2f}<{self.p.ml_threshold}): "
                    f"close={self.data.close[0]:.2f}"
                )
                return
            self.ml_passed += 1
            self.pending_signal = signal
            self.buy_position(f"ML通过(概率{prob:.2f})且缠论三买确认")
        else:
            close = float(self.data.close[0])
            if self.take_profit_price > 0 and close >= self.take_profit_price:
                self.close_position("达到止盈")
                return
            if self.stop_price > 0 and close < self.stop_price:
                self.close_position("跌破三买中枢ZG止损")
                return
            sells = [s for s in signals if s.kind == SELL_SIGNAL]
            if sells:
                self.close_position("缠论三卖信号")

    def notify_order(self, order):
        super().notify_order(order)
        if order.status == order.Completed:
            if order.isbuy():
                fill_price = float(order.executed.price)
                self.entry_price = fill_price
                self.take_profit_price = fill_price * (1 + self.p.take_profit_pct)
                zg = self.pending_signal.zg if self.pending_signal is not None else 0.0
                # 三买对应中枢 ZG 作为止损参考；无效（不在成本价下方）时用默认止损比例
                if zg > 0 and zg < fill_price:
                    self.stop_price = zg
                    stop_desc = f"中枢ZG={zg:.2f}"
                else:
                    self.stop_price = fill_price * (1 - self.p.stop_loss_pct)
                    stop_desc = f"默认止损比例{self.p.stop_loss_pct:.2%}"
                self.log(
                    f"买入完成: entry={fill_price:.2f}, 止盈={self.take_profit_price:.2f}, "
                    f"止损={self.stop_price:.2f}({stop_desc})"
                )
                self.pending_signal = None
            elif order.issell():
                self.entry_price = 0.0
                self.stop_price = 0.0
                self.take_profit_price = 0.0
                self.pending_signal = None
