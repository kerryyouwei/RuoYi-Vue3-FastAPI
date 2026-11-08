"""国盛多因子综合选股引擎与factor_composite条件单元测试。"""

import numpy as np
import pandas as pd
import pytest

from module_stock.service import strategy_conditions
from module_stock.service.strategy_factor_engine import StrategyFactorEngine
from module_stock.service.strategy_conditions import (
    evaluate_stock,
    required_kline_days,
    normalize_condition_spec,
    validate_condition_params,
)


def _build_synthetic_panel(
    n_stocks: int = 40,
    n_days: int = 320,
    seed: int = 42,
) -> tuple[pd.DataFrame, pd.DataFrame, np.ndarray]:
    """构造带预测性结构的合成K线+财务面板，返回(kline_df, fin_df, hidden质量q)。"""
    rng = np.random.default_rng(seed)
    codes = [f'{600000 + i}' for i in range(n_stocks)]
    q = rng.uniform(0.0, 1.0, size=n_stocks)  # 隐藏质量：驱动收益与因子

    dates = pd.bdate_range('2024-01-01', periods=n_days).strftime('%Y-%m-%d')
    frames = []
    for i, code in enumerate(codes):
        drift = (q[i] - 0.5) * 0.003
        noise = rng.normal(0, 0.008, size=n_days)
        rets = drift + noise
        close = 10 * np.exp(np.cumsum(rets))
        pe = 10 + 60 * (1 - q[i])  # 质量越高 pe 越低 -> ep 越高
        pb = 1 + 4 * (1 - q[i])
        frames.append(pd.DataFrame({
            'code': f'sh.{code}',
            'pure_code': code,
            'date': dates,
            'close': close,
            'turn': rng.uniform(0.5, 8.0, size=n_days) * (1 + q[i]),
            'amount': rng.uniform(5e6, 5e8, size=n_days) * (1 + q[i]),
            'peTTM': pe,
            'pbMRQ': pb,
        }))
    kline_df = pd.concat(frames, ignore_index=True)

    fin_df = pd.DataFrame({
        'pure_code': codes,
        'YOYNI': q * 30,
        'YOYEquity': q * 10,
        'roeAvg': q * 15,
        'npMargin': q * 40,
    })
    return kline_df, fin_df, q


def _rank_corr(a: pd.Series, b: pd.Series) -> float:
    """秩相关(皮尔逊on ranks)，供断言用。"""
    df = pd.DataFrame({'a': a, 'b': b}).dropna()
    ra = df['a'].rank()
    rb = df['b'].rank()
    return float(ra.corr(rb))


def test_compute_scores_basic_structure() -> None:
    kline_df, fin_df, q = _build_synthetic_panel()
    scores, meta = StrategyFactorEngine.compute_composite_scores(kline_df, fin_df, {
        'top_n': 10, 'ic_window': 30, 'fwd_days': 5,
        'lasso_weight': 0.5, 'lasso_alpha': 0.01,
        'use_ic_weight': True, 'use_lasso': True,
    })
    assert scores, '应有得分输出'
    assert len(scores) == 40
    ranks = sorted(info['composite_rank'] for info in scores.values())
    assert ranks == list(range(1, 41)), '排名应为1..N唯一'
    # 三类数据源缺失类别应降级标注
    assert set(meta['degraded_categories']) >= {'杠杆', '红利', '质量'}
    assert set(scores[next(iter(scores))]['degraded']) >= {'杠杆', '红利', '质量'}


def test_compute_scores_predictive_ranking() -> None:
    kline_df, fin_df, q = _build_synthetic_panel()
    scores, _ = StrategyFactorEngine.compute_composite_scores(kline_df, fin_df, {
        'top_n': 10, 'ic_window': 30, 'fwd_days': 5,
        'lasso_weight': 0.5, 'lasso_alpha': 0.01,
        'use_ic_weight': True, 'use_lasso': True,
    })
    total = pd.Series({code: info['total_score'] for code, info in scores.items()})
    hidden = pd.Series(q, index=pd.Series([f'{600000 + i}' for i in range(len(q))]))
    corr = _rank_corr(total, hidden.reindex(total.index))
    assert corr > 0.5, f'综合得分应与隐藏质量强相关, got {corr:.3f}'


def test_compute_scores_without_financial_data_still_works() -> None:
    kline_df, _, _ = _build_synthetic_panel()
    scores, meta = StrategyFactorEngine.compute_composite_scores(kline_df, None, {
        'top_n': 5, 'ic_window': 30, 'fwd_days': 5, 'lasso_weight': 0.5, 'use_lasso': True,
    })
    assert scores
    # 成长/盈利因子应随财务缺失降级
    degraded = meta['degraded_categories']
    assert set(degraded) >= {'成长', '盈利', '杠杆', '红利', '质量'}


def test_factor_weights_sum_to_one() -> None:
    kline_df, fin_df, _ = _build_synthetic_panel()
    _, meta = StrategyFactorEngine.compute_composite_scores(kline_df, fin_df, {
        'ic_window': 30, 'fwd_days': 5, 'use_ic_weight': True, 'use_lasso': False,
    })
    weights = meta['factor_weights']
    assert weights
    assert abs(sum(weights.values()) - 1.0) < 1e-3


def test_required_kline_days_expands_for_factor_composite() -> None:
    spec_plain = [{'id': 'c1', 'type': 'ma_alignment', 'params': {}}]
    assert required_kline_days(spec_plain) == 150
    spec_factor = [{
        'id': 'c1', 'type': 'factor_composite',
        'params': {'top_n': 20, 'kline_days': 500},
    }]
    assert required_kline_days(spec_factor) == 500


# ---------------------------------------------------------------- 条件块校验/评估


def test_validate_factor_composite_params() -> None:
    assert validate_condition_params('factor_composite', {'top_n': 20}) is None
    assert validate_condition_params('factor_composite', {'top_n': 0}) is not None
    assert validate_condition_params('factor_composite', {'top_n': 2000}) is not None
    assert validate_condition_params('factor_composite', {'lasso_weight': 1.5}) is not None
    assert validate_condition_params('factor_composite', {'unknown_key': 1}) is not None


def test_normalize_factor_composite_merges_defaults() -> None:
    normalized = normalize_condition_spec([
        {'id': 'c1', 'type': 'factor_composite', 'params': {'top_n': 20}},
    ])
    assert normalized[0]['type'] == 'factor_composite'
    params = normalized[0]['params']
    assert params['top_n'] == 20
    assert params['kline_days'] == 420
    assert params['ic_window'] == 60
    assert params['use_ic_weight'] is True
    assert params['use_lasso'] is True


def test_factor_composite_evaluator_selects_topn() -> None:
    scores = {
        '600001': {'composite_rank': 5, 'total_score': 88.0, 'factor_score': 80.0,
                   'lasso_score': 90.0, 'lasso_pred': 0.02,
                   'category_scores': {'波动性': 70.0}, 'degraded': ['leverage'],
                   'valid_factor_count': 12},
        '600002': {'composite_rank': 80, 'total_score': 40.0, 'factor_score': 35.0,
                   'lasso_score': 42.0, 'lasso_pred': -0.01,
                   'category_scores': {}, 'degraded': ['leverage'],
                   'valid_factor_count': 12},
    }
    df = pd.DataFrame({'date': ['2024-01-01'], 'close': [10.0]})
    spec = [{'id': 'c1', 'type': 'factor_composite', 'params': {'top_n': 50}}]

    selected, _, metrics, _ = evaluate_stock(df, spec, context={'code': '600001', 'factor_scores': scores})
    assert selected and metrics['c1']['rank'] == 5

    selected, _, metrics, _ = evaluate_stock(df, spec, context={'code': '600002', 'factor_scores': scores})
    assert not selected and metrics['c1']['rank'] == 80


def test_factor_composite_evaluator_missing_score_fails_with_note() -> None:
    df = pd.DataFrame({'date': ['2024-01-01'], 'close': [10.0]})
    spec = [{'id': 'c1', 'type': 'factor_composite', 'params': {'top_n': 50}}]
    selected, _, metrics, _ = evaluate_stock(df, spec, context={'code': '999999', 'factor_scores': {}})
    assert not selected
    assert '综合评分缺失' in metrics['c1']['note']


def test_factor_composite_evaluator_missing_context_fails() -> None:
    df = pd.DataFrame({'date': ['2024-01-01'], 'close': [10.0]})
    spec = [{'id': 'c1', 'type': 'factor_composite', 'params': {'top_n': 50}}]
    selected, _, metrics, _ = evaluate_stock(df, spec)
    assert not selected
    assert '缺少股票代码上下文' in metrics['c1']['note']


def test_factor_composite_in_condition_metadata() -> None:
    meta_types = {item['type'] for item in strategy_conditions.get_condition_metadata()}
    assert 'factor_composite' in meta_types


# ---------------------------------------------------------------- 筛选链路集成


@pytest.mark.asyncio
async def test_run_screening_with_factor_composite(monkeypatch: pytest.MonkeyPatch) -> None:
    """筛选链路：factor_composite横截面条件按TopN入选。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from module_stock.service.strategy_screen_service import StrategyScreenService

    kline_df, fin_df, _q = _build_synthetic_panel(n_stocks=40, n_days=320)
    codes = [f'{600000 + i}' for i in range(40)]
    stock_list = pd.DataFrame({
        'code': [f'sh.{c}' for c in codes],
        'code_name': [f'股票{c}' for c in codes],
        'pure_code': codes,
    })

    async def fake_fetch_stock_list(db: object = None) -> pd.DataFrame:
        return stock_list

    async def fake_fetch_kline_cached(db: object, codes_bs: list[str], days: int = 120, progress_callback=None) -> pd.DataFrame:
        assert days == 420, 'factor_composite应触发长窗口K线拉取'
        return kline_df

    async def fake_fetch_financial_cached(db: object) -> pd.DataFrame:
        return fin_df

    monkeypatch.setattr(
        'module_stock.service.strategy_screen_service.BaostockDataService.fetch_stock_list',
        fake_fetch_stock_list,
    )
    monkeypatch.setattr(
        'module_stock.service.strategy_screen_service.BaostockDataService.fetch_kline_cached',
        fake_fetch_kline_cached,
    )
    monkeypatch.setattr(
        'module_stock.service.strategy_screen_service.BaostockDataService.fetch_financial_cached',
        fake_fetch_financial_cached,
    )

    db = MagicMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    formula = MagicMock()
    formula.formula_code = 'gs_multi_factor'

    runtime_spec = [{
        'id': 'c1', 'type': 'factor_composite',
        'params': {'top_n': 3, 'kline_days': 420, 'ic_window': 20, 'fwd_days': 5,
                   'lasso_weight': 0.5, 'lasso_alpha': 0.01,
                   'use_ic_weight': True, 'use_lasso': True},
    }]
    total_count, selected_count = await StrategyScreenService._run_screening(
        db, SimpleNamespace(batch_id='batch_factor'), formula, runtime_spec, {}
    )

    assert total_count == 40
    assert selected_count == 3
    records = db.add_all.call_args[0][0]
    selected_records = [r for r in records if r.selected == 1]
    assert len(selected_records) == 3
    ranks = sorted(r.metrics['c1']['rank'] for r in selected_records)
    assert ranks == [1, 2, 3]
    # 指标应透出类别得分与降级信息
    sample = selected_records[0].metrics['c1']
    assert sample['category_scores']
    assert set(sample['degraded_categories']) >= {'杠杆', '红利', '质量'}
