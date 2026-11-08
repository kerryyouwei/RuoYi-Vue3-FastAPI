"""国盛多因子综合选股引擎：9大类因子体系 + IC加权 + Lasso收益预测。

数据来源（仅使用系统已有数据源，天然存在延迟）：
- K线缓存(multi_factor_kline_cache)：close/turn/amount/peTTM/pbMRQ
- 财务缓存(multi_factor_financial_cache)：roeAvg/npMargin/YOYNI/YOYEquity

9大类因子映射（研报因子 → 本系统可计算因子）：
1. 波动性: ret_std_20(20日收益波动,低好) / ivol_60(60日特质波动代理,低好)
2. 成长:   yoy_ni(净利润同比,高好) / yoy_equity(净资产同比,高好)
3. 反转:   mom_252(252日动量,低好) / reverse_20(20日收益,低好)
4. 杠杆:   数据源缺失 -> 自动降级
5. 红利:   数据源缺失 -> 自动降级
6. 价值:   ep(市盈率倒数,高好) / bp(市净率倒数,高好)
7. 流动性: turn_mean_20(20日均换手,低好) / illiq_20(20日Amihud非流动性,高好)
8. 盈利:   roe(ROE,高好) / grossmargin(毛利率,高好)
9. 质量:   数据源缺失 -> 自动降级

综合得分 = (1-lasso_weight) * ICIR加权因子得分 + lasso_weight * Lasso预测收益得分
（类内因子加权平均，类别等权累加；Lasso用坐标下降实现，不引入sklearn依赖）
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# 因子定义: (因子名, 类别key, 方向(+1越高越好/-1越低越好))
FACTOR_DEFS: list[tuple[str, str, int]] = [
    ('ret_std_20', 'volatility', -1),
    ('ivol_60', 'volatility', -1),
    ('yoy_ni', 'growth', 1),
    ('yoy_equity', 'growth', 1),
    ('mom_252', 'reversal', -1),
    ('reverse_20', 'reversal', -1),
    ('ep', 'value', 1),
    ('bp', 'value', 1),
    ('turn_mean_20', 'liquidity', -1),
    ('illiq_20', 'liquidity', 1),
    ('roe', 'profit', 1),
    ('grossmargin', 'profit', 1),
]

CATEGORY_LABELS: dict[str, str] = {
    'volatility': '波动性',
    'growth': '成长',
    'reversal': '反转',
    'leverage': '杠杆',
    'dividend': '红利',
    'value': '价值',
    'liquidity': '流动性',
    'profit': '盈利',
    'quality': '质量',
}

# 数据源缺失、只能降级的大类（引擎不做计算，指标中明确标注）
DEGRADED_CATEGORIES: list[str] = ['leverage', 'dividend', 'quality']

_FACTOR_NAMES = [item[0] for item in FACTOR_DEFS]
_FACTOR_DIRECTION = {item[0]: item[2] for item in FACTOR_DEFS}
_FACTOR_CATEGORY = {item[0]: item[1] for item in FACTOR_DEFS}

# 横截面最少有效股票数（少于该值的相关系数视为无效）
_MIN_SECTION_STOCKS = 30
# Lasso训练最少样本数（截面数×股票数）
_MIN_LASSO_ROWS = 200
_LASSO_MAX_ITER = 300
_LASSO_TOL = 1e-4
# z-score截断，抑制极端值
_ZSCORE_CLIP = 3.0


def _build_pivots(kline_df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """K线转面板：index=date, columns=pure_code。"""
    df = kline_df.copy()
    df['date'] = df['date'].astype(str)
    df['pure_code'] = df['pure_code'].astype(str)
    value_cols = ['close', 'turn', 'amount', 'peTTM', 'pbMRQ']
    for col in value_cols:
        if col not in df.columns:
            df[col] = np.nan
    df = df[['pure_code', 'date', *value_cols]].drop_duplicates(['pure_code', 'date'])
    for col in value_cols:
        df[col] = pd.to_numeric(df[col], errors='coerce')
    pivots: dict[str, pd.DataFrame] = {}
    for col in value_cols:
        pivots[col] = df.pivot(index='date', columns='pure_code', values=col).sort_index()
    return pivots


def _financial_series(fin_df: pd.DataFrame | None, column: str) -> pd.Series:
    """财务缓存转 pure_code -> 值 的Series（最新季度已由缓存服务去重）。"""
    if fin_df is None or fin_df.empty or column not in fin_df.columns:
        return pd.Series(dtype=float)
    series = pd.to_numeric(fin_df[column], errors='coerce')
    result = pd.Series(series.values, index=fin_df['pure_code'].astype(str))
    return result[~result.index.duplicated(keep='last')]


def compute_kline_factor_panels(pivots: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """基于K线面板计算全部K线因子（index=date, columns=pure_code）。"""
    close = pivots['close']
    rets = close.pct_change(fill_method=None)
    market_ret = rets.mean(axis=1)
    residual = rets.sub(market_ret, axis=0)

    pe = pivots['peTTM']
    pb = pivots['pbMRQ']
    panels = {
        'ret_std_20': rets.rolling(20, min_periods=15).std(),
        'ivol_60': residual.rolling(60, min_periods=40).std(),
        'mom_252': close.pct_change(252, fill_method=None),
        'reverse_20': close.pct_change(20, fill_method=None),
        'ep': np.where(pe > 0, 1.0 / pe, np.nan),
        'bp': np.where(pb > 0, 1.0 / pb, np.nan),
        'turn_mean_20': pivots['turn'].rolling(20, min_periods=15).mean(),
        'illiq_20': (rets.abs() / pivots['amount'].replace(0, np.nan)).rolling(20, min_periods=15).mean(),
    }
    panels['ep'] = pd.DataFrame(panels['ep'], index=pe.index, columns=pe.columns)
    panels['bp'] = pd.DataFrame(panels['bp'], index=pb.index, columns=pb.columns)
    return panels


def _zscore_section(row: pd.Series) -> pd.Series:
    """横截面z-score（截断极端值）。"""
    valid = row.dropna()
    if len(valid) < 2:
        return row * np.nan
    mean = valid.mean()
    std = valid.std()
    if not std or np.isnan(std) or std == 0:
        return row * np.nan
    z = (row - mean) / std
    return z.clip(-_ZSCORE_CLIP, _ZSCORE_CLIP)


def _lasso_coordinate_descent(
    x: np.ndarray, y: np.ndarray, alpha: float
) -> np.ndarray:
    """标准化数据上的Lasso坐标下降（目标: (1/2n)||y-Xb||^2 + alpha*|b|_1）。"""
    n_samples, n_features = x.shape
    if n_samples == 0 or n_features == 0:
        return np.zeros(0)
    gram = x.T @ x / n_samples
    corr = x.T @ y / n_samples
    diag = np.diag(gram).copy()
    diag[diag < 1e-8] = 1e-8
    gram = gram + np.eye(n_features) * 1e-8  # 数值稳定
    beta = np.zeros(n_features)
    for _ in range(_LASSO_MAX_ITER):
        max_delta = 0.0
        for j in range(n_features):
            residual_corr = corr[j] - gram[j] @ beta + gram[j, j] * beta[j]
            threshold = alpha
            if residual_corr > threshold:
                new_value = (residual_corr - threshold) / diag[j]
            elif residual_corr < -threshold:
                new_value = (residual_corr + threshold) / diag[j]
            else:
                new_value = 0.0
            delta = abs(new_value - beta[j])
            if delta > max_delta:
                max_delta = delta
            beta[j] = new_value
        if max_delta < _LASSO_TOL:
            break
    return beta


def compute_composite_scores(
    kline_df: pd.DataFrame,
    fin_df: pd.DataFrame | None,
    params: dict,
) -> tuple[dict[str, dict], dict]:
    """计算全市场多因子综合得分。

    :returns: (每股得分信息dict, 全局meta)
        每股信息: composite_rank/total_score/factor_score/lasso_score/lasso_pred/
                  category_scores/degraded/valid_factor_count
        meta: factor_weights/ic_mean/icir/lasso_beta/degraded_categories/sample_info
    """
    ic_window = max(int(params.get('ic_window') or 60), 10)
    fwd_days = max(int(params.get('fwd_days') or 5), 1)
    ic_min = float(params.get('ic_min') or 0.0)
    lasso_weight = min(max(float(params.get('lasso_weight') or 0.0), 0.0), 1.0)
    lasso_alpha = float(params.get('lasso_alpha') or 0.01)
    use_ic_weight = bool(params.get('use_ic_weight', True))
    use_lasso = bool(params.get('use_lasso', True))

    pivots = _build_pivots(kline_df)
    close = pivots['close']
    if close.empty or len(close.index) < 60:
        return {}, {'error': 'K线数据不足（少于60个交易日），无法计算综合评分'}

    panels = compute_kline_factor_panels(pivots)
    dates = close.index
    codes = list(close.columns)

    # 财务因子：静态值广播到面板
    for name, source_col in (('yoy_ni', 'YOYNI'), ('yoy_equity', 'YOYEquity'), ('roe', 'roeAvg'), ('grossmargin', 'npMargin')):
        values = _financial_series(fin_df, source_col).reindex(codes)
        panels[name] = pd.DataFrame(
            np.tile(values.values, (len(dates), 1)), index=dates, columns=codes
        )

    # 有效因子 = 该面板有非空数据的因子
    valid_factors = [name for name in _FACTOR_NAMES if panels[name].notna().to_numpy().any()]
    if not valid_factors:
        return {}, {'error': '无任何可计算因子'}
    degraded_categories = [cat for cat in DEGRADED_CATEGORIES]
    for cat in set(_FACTOR_CATEGORY[f] for f in _FACTOR_NAMES):
        if cat not in {_FACTOR_CATEGORY[f] for f in valid_factors} and cat not in degraded_categories:
            degraded_categories.append(cat)

    # 训练截面（隔fwd_days取一个，共ic_window个，不含最新截面）
    eligible_positions = list(range(0, len(dates) - fwd_days, fwd_days))
    train_positions = eligible_positions[-ic_window:]

    # IC矩阵
    ic_rows: list[dict[str, float]] = []
    fwd_returns_by_pos: dict[int, pd.Series] = {}
    for pos in train_positions:
        factor_row = panels[valid_factors[0]].iloc[pos]
        if factor_row.notna().sum() < _MIN_SECTION_STOCKS:
            continue
        fwd = close.iloc[pos + fwd_days] / close.iloc[pos] - 1
        if fwd.notna().sum() < _MIN_SECTION_STOCKS:
            continue
        fwd_returns_by_pos[pos] = fwd
        fwd_rank = fwd.rank(pct=True)
        row: dict[str, float] = {}
        for name in valid_factors:
            signed = panels[name].iloc[pos] * _FACTOR_DIRECTION[name]
            if signed.notna().sum() < _MIN_SECTION_STOCKS:
                row[name] = np.nan
                continue
            corr = signed.rank(pct=True).corr(fwd_rank)
            row[name] = float(corr) if corr is not None and not np.isnan(corr) else np.nan
        ic_rows.append(row)

    ic_df = pd.DataFrame(ic_rows, columns=valid_factors)
    ic_mean = ic_df.mean(axis=0)
    ic_std = ic_df.std(axis=0).replace(0, np.nan)
    icir = (ic_mean / ic_std).fillna(0.0)
    if use_ic_weight:
        weights = icir.clip(lower=0.0)
        weights[ic_mean.fillna(0.0) < ic_min] = 0.0
        if weights.sum() <= 0:
            weights = pd.Series(1.0, index=valid_factors)
    else:
        weights = pd.Series(1.0, index=valid_factors)
    weights = weights / weights.sum()

    # Lasso：训练矩阵（截面堆叠）
    lasso_beta: np.ndarray | None = None
    lasso_sections: list[int] = sorted(fwd_returns_by_pos.keys())
    x_frames: list[pd.DataFrame] = []
    y_frames: list[pd.Series] = []
    for pos in lasso_sections:
        cols = {}
        for name in valid_factors:
            signed = panels[name].iloc[pos] * _FACTOR_DIRECTION[name]
            cols[name] = _zscore_section(signed)
        x_frames.append(pd.DataFrame(cols))
        y_frames.append(_zscore_section(fwd_returns_by_pos[pos]))
    train_rows = 0
    if use_lasso and x_frames and len(lasso_sections) >= 10:
        x_train = pd.concat(x_frames, axis=0).reindex(columns=valid_factors).fillna(0.0)
        y_train = pd.concat(y_frames, axis=0).reindex(x_train.index).fillna(0.0)
        train_rows = int(len(x_train))
        if train_rows >= _MIN_LASSO_ROWS:
            lasso_beta = _lasso_coordinate_descent(x_train.to_numpy(), y_train.to_numpy(), max(lasso_alpha, 1e-6))

    # 最新截面打分
    latest_pos = len(dates) - 1
    factor_rank_score: dict[str, pd.Series] = {}
    for name in valid_factors:
        signed = panels[name].iloc[latest_pos] * _FACTOR_DIRECTION[name]
        factor_rank_score[name] = signed.rank(pct=True)  # 0~1

    weight_arr = weights.reindex(valid_factors).fillna(0.0)
    factor_scores = pd.Series(np.nan, index=codes, dtype=float)
    for code in codes:
        num = 0.0
        den = 0.0
        for name in valid_factors:
            value = factor_rank_score[name].get(code)
            weight = float(weight_arr[name])
            if value is None or np.isnan(value) or weight <= 0:
                continue
            num += weight * float(value)
            den += weight
        if den > 0:
            factor_scores[code] = num / den

    lasso_pred = pd.Series(np.nan, index=codes, dtype=float)
    if lasso_beta is not None:
        latest_x = pd.DataFrame({
            name: _zscore_section(panels[name].iloc[latest_pos] * _FACTOR_DIRECTION[name])
            for name in valid_factors
        }).reindex(columns=valid_factors).fillna(0.0)
        pred = latest_x.to_numpy() @ lasso_beta
        lasso_pred = pd.Series(pred, index=codes)

    # 类别得分（类内加权平均，用于指标透出）
    category_scores_all: dict[str, pd.Series] = {}
    for cat in sorted(set(_FACTOR_CATEGORY[f] for f in valid_factors)):
        cat_factors = [f for f in valid_factors if _FACTOR_CATEGORY[f] == cat]
        cat_num = pd.Series(0.0, index=codes)
        cat_den = pd.Series(0.0, index=codes)
        for name in cat_factors:
            weight = float(weight_arr[name])
            rank = factor_rank_score[name]
            cat_num = cat_num + rank.fillna(0.0) * weight
            cat_den = cat_den + rank.notna().astype(float) * weight
        result = (cat_num / cat_den.replace(0, np.nan)).where(cat_den > 0)
        category_scores_all[cat] = result

    # 最终综合得分
    lasso_rank = lasso_pred.rank(pct=True)
    if lasso_weight > 0 and lasso_pred.notna().sum() >= _MIN_SECTION_STOCKS:
        total = (1 - lasso_weight) * factor_scores + lasso_weight * lasso_rank
        lasso_enabled = True
    else:
        total = factor_scores
        lasso_enabled = False

    total = total.where(factor_scores.notna())
    ranked = total.sort_values(ascending=False)
    rank_map = {code: idx + 1 for idx, code in enumerate(ranked.index)}

    scores: dict[str, dict] = {}
    for code in codes:
        total_value = total.get(code)
        if total_value is None or np.isnan(total_value):
            continue
        entry = {
            'composite_rank': rank_map.get(code),
            'total_score': round(float(total_value) * 100, 2),
            'factor_score': round(float(factor_scores.get(code)) * 100, 2) if not np.isnan(factor_scores.get(code, np.nan)) else None,
            'lasso_score': round(float(lasso_rank.get(code)) * 100, 2) if lasso_enabled and not np.isnan(lasso_rank.get(code, np.nan)) else None,
            'lasso_pred': round(float(lasso_pred.get(code)), 6) if not np.isnan(lasso_pred.get(code, np.nan)) else None,
            'category_scores': {
                CATEGORY_LABELS.get(cat, cat): round(float(category_scores_all[cat].get(code)) * 100, 2)
                for cat in category_scores_all
                if not np.isnan(category_scores_all[cat].get(code, np.nan))
            },
            'degraded': [CATEGORY_LABELS.get(cat, cat) for cat in degraded_categories],
            'valid_factor_count': len(valid_factors),
        }
        scores[code] = entry

    meta = {
        'valid_factors': valid_factors,
        'degraded_categories': [CATEGORY_LABELS.get(cat, cat) for cat in degraded_categories],
        'factor_weights': {name: round(float(weight_arr[name]), 4) for name in valid_factors},
        'ic_mean': {name: round(float(ic_mean.get(name, np.nan)), 4) if not np.isnan(ic_mean.get(name, np.nan)) else None for name in valid_factors},
        'icir': {name: round(float(icir.get(name, np.nan)), 4) if not np.isnan(icir.get(name, np.nan)) else None for name in valid_factors},
        'lasso_enabled': lasso_enabled,
        'lasso_beta': {name: round(float(lasso_beta[i]), 6) for i, name in enumerate(valid_factors)} if lasso_beta is not None else None,
        'train_sections': len(lasso_sections),
        'train_rows': train_rows,
        'stock_count': len(scores),
    }
    logger.info(f'多因子综合评分完成: {meta}')
    return scores, meta


class StrategyFactorEngine:
    """多因子综合选股引擎门面。"""

    @staticmethod
    def compute_composite_scores(
        kline_df: pd.DataFrame,
        fin_df: pd.DataFrame | None,
        params: dict,
    ) -> tuple[dict[str, dict], dict]:
        """计算全市场多因子综合得分，返回(每股得分, 全局meta)。"""
        return compute_composite_scores(kline_df, fin_df, params)

    @staticmethod
    def required_kline_days(params: dict) -> int:
        """按参数估算所需K线天数(自然日，覆盖252交易日动量)。"""
        return max(int(params.get('kline_days') or 420), 120)
