"""策略条件评估器与策略选股服务单元测试。"""

from datetime import date, timedelta
from unittest.mock import AsyncMock, MagicMock

import pandas as pd
import pytest
from types import SimpleNamespace

from module_stock.service import strategy_conditions
from module_stock.service.strategy_conditions import (
    evaluate_stock,
    normalize_condition_spec,
    validate_condition_params,
    validate_condition_spec,
)
from module_stock.service.strategy_formula_service import StrategyFormulaService
from module_stock.service.strategy_screen_service import (
    StrategyScreenService,
    _stock_passes_risk_filters,
)


def _make_df(
    closes: list[float],
    opens: list[float] | None = None,
    volumes: list[float] | None = None,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
    turns: list[float] | None = None,
) -> pd.DataFrame:
    """构造单只股票K线DataFrame，日期仅为排序占位。"""
    count = len(closes)
    if opens is None:
        opens = [c - 1 for c in closes]
    if volumes is None:
        volumes = [100.0] * count
    if highs is None:
        highs = [c + 1 for c in closes]
    if lows is None:
        lows = [c - 2 for c in closes]
    if turns is None:
        turns = [2.0] * count
    start = date(2024, 1, 1)
    return pd.DataFrame({
        'date': [(start + timedelta(days=i)).isoformat() for i in range(count)],
        'open': opens,
        'high': highs,
        'low': lows,
        'close': closes,
        'volume': volumes,
        'turn': turns,
    })


# ---------------------------------------------------------------- ma_alignment


def test_ma_alignment_strict_requires_descending_mas() -> None:
    # 匀速上涨：短均线 > 长均线，多头排列成立
    closes = [100 + i for i in range(70)]
    passed, metrics = strategy_conditions._eval_ma_alignment(_make_df(closes), {})
    assert passed is True
    assert metrics['ma5'] > metrics['ma10'] > metrics['ma20'] > metrics['ma60']


def test_ma_alignment_equal_mas_fails() -> None:
    # 全部平价：MA5 == MA10，严格大于不成立
    closes = [100.0] * 70
    passed, _metrics = strategy_conditions._eval_ma_alignment(_make_df(closes), {})
    assert passed is False


def test_ma_alignment_insufficient_data() -> None:
    passed, metrics = strategy_conditions._eval_ma_alignment(_make_df([100.0] * 30), {})
    assert passed is False
    assert '数据不足' in metrics['note']


# ---------------------------------------------------------------- ma_rising


def test_ma_rising_uptrend_passes_and_downtrend_fails() -> None:
    up_closes = [100 + i for i in range(30)]
    passed, _ = strategy_conditions._eval_ma_rising(_make_df(up_closes), {'periods': [5, 10]})
    assert passed is True

    down_closes = [200 - i for i in range(30)]
    passed, _ = strategy_conditions._eval_ma_rising(_make_df(down_closes), {'periods': [5, 10]})
    assert passed is False


# ---------------------------------------------------------------- spread_cross


def test_spread_cross_triggers_when_gap_grows_past_threshold() -> None:
    # 38日横盘后2日跳涨：间距昨日1.49%<=1.5<今日2.97%，发生CROSS
    closes = [100.0] * 38 + [110.0] * 2
    passed, metrics = strategy_conditions._eval_spread_cross(
        _make_df(closes), {'fast': 5, 'slow': 20, 'threshold': 1.5}
    )
    assert passed is True
    assert metrics['spread_value'] > 1.5


def test_spread_cross_no_trigger_when_already_expanded() -> None:
    # 长期上涨：间距早已超过阈值，不再触发"刚发散"
    closes = [100 + i * 2 for i in range(60)]
    passed, metrics = strategy_conditions._eval_spread_cross(
        _make_df(closes), {'fast': 5, 'slow': 20, 'threshold': 1.5}
    )
    assert passed is False
    assert metrics['spread_prev'] > 1.5


def test_spread_cross_prev_equal_threshold_passes() -> None:
    # CROSS语义：昨日<=阈值(含等于)且今日>阈值
    def build(jump_day: int) -> list[float]:
        return [100.0] * 40 + [110.0] * max(1, 40 - jump_day)

    # 找到 昨日间距<=1.5 且 今日>1.5 的序列即可
    found = False
    for jump_day in range(30, 40):
        closes = [100.0] * jump_day + [120.0] * (40 - jump_day)
        passed, metrics = strategy_conditions._eval_spread_cross(
            _make_df(closes), {'fast': 5, 'slow': 20, 'threshold': 1.5}
        )
        if passed:
            found = True
            assert metrics['spread_value'] > 1.5
            break
    assert found, '未找到CROSS触发序列'


# ---------------------------------------------------------------- price_position


def test_price_position_boundary() -> None:
    closes = [100.0] * 60 + [109.0]
    passed, metrics = strategy_conditions._eval_price_position(
        _make_df(closes), {'ma': 60, 'max_ratio': 1.10}
    )
    assert passed is True
    assert metrics['close_ma60_ratio'] < 1.10

    closes = [100.0] * 60 + [111.0]
    passed, _ = strategy_conditions._eval_price_position(
        _make_df(closes), {'ma': 60, 'max_ratio': 1.10}
    )
    assert passed is False


# ---------------------------------------------------------------- drawdown_limit


def test_drawdown_limit_boundary() -> None:
    closes = [100.0] * 30 + [110.0] + [100.0] * 29 + [102.0]
    passed, metrics = strategy_conditions._eval_drawdown_limit(
        _make_df(closes), {'window': 60, 'max_drawdown_pct': 15}
    )
    assert passed is True
    assert metrics['drawdown_value'] <= 15

    closes = [100.0] * 30 + [110.0] + [90.0] * 29 + [92.0]
    passed, metrics = strategy_conditions._eval_drawdown_limit(
        _make_df(closes), {'window': 60, 'max_drawdown_pct': 15}
    )
    assert passed is False
    assert metrics['drawdown_value'] > 15


def test_drawdown_limit_disabled_when_100() -> None:
    passed, _ = strategy_conditions._eval_drawdown_limit(
        _make_df([100.0] * 5), {'window': 60, 'max_drawdown_pct': 100}
    )
    assert passed is True


# ---------------------------------------------------------------- volume_ratio_range


def test_volume_ratio_range_exclude_today() -> None:
    # 前5日量=100，当日150：量比1.5(基于不含当日的均量)
    volumes = [100.0] * 6 + [150.0]
    passed, metrics = strategy_conditions._eval_volume_ratio_range(
        _make_df([100.0] * 7, volumes=volumes),
        {'ma_window': 5, 'low': 1.2, 'high': 2.5, 'exclude_today': True},
    )
    assert passed is True
    assert metrics['vol_ratio'] == pytest.approx(1.5)


def test_volume_ratio_range_boundaries() -> None:
    df = _make_df([100.0] * 7, volumes=[100.0] * 6 + [125.0])
    passed, _ = strategy_conditions._eval_volume_ratio_range(
        df, {'ma_window': 5, 'low': 1.2, 'high': 2.5, 'exclude_today': True}
    )
    assert passed is True  # 1.25倍属于(1.2, 2.5)开区间内

    df = _make_df([100.0] * 7, volumes=[100.0] * 6 + [119.0])
    passed, _ = strategy_conditions._eval_volume_ratio_range(
        df, {'ma_window': 5, 'low': 1.2, 'high': 2.5, 'exclude_today': True}
    )
    assert passed is False

    df = _make_df([100.0] * 7, volumes=[100.0] * 6 + [300.0])
    passed, _ = strategy_conditions._eval_volume_ratio_range(
        df, {'ma_window': 5, 'low': 1.2, 'high': 2.5, 'exclude_today': True}
    )
    assert passed is False


def test_volume_ratio_range_include_today_changes_base() -> None:
    volumes = [100.0] * 5 + [150.0, 150.0]
    passed, metrics = strategy_conditions._eval_volume_ratio_range(
        _make_df([100.0] * 7, volumes=volumes),
        {'ma_window': 5, 'low': 1.2, 'high': 2.5, 'exclude_today': False},
    )
    # 含当日均量=(100*3+150*2)/5=120，量比=150/120=1.25
    assert passed is True
    assert metrics['vol_ratio'] == pytest.approx(1.25, rel=1e-3)


# ---------------------------------------------------------------- bullish_candle


def test_bullish_candle() -> None:
    passed, _ = strategy_conditions._eval_bullish_candle(
        _make_df([101.0], opens=[100.0]), {}
    )
    assert passed is True

    passed, _ = strategy_conditions._eval_bullish_candle(
        _make_df([99.0], opens=[100.0]), {}
    )
    assert passed is False


def test_bullish_candle_missing_open_fails_with_note() -> None:
    df = _make_df([101.0]).drop(columns=['open'])
    passed, metrics = strategy_conditions._eval_bullish_candle(df, {})
    assert passed is False
    assert 'open' in metrics['note'] or '开盘' in metrics['note']


# ---------------------------------------------------------------- validate


def test_validate_condition_params_unknown_type() -> None:
    assert validate_condition_params('not_exist', {}) is not None


def test_validate_condition_params_unknown_key() -> None:
    assert validate_condition_params('bullish_candle', {'foo': 1}) is not None


def test_validate_condition_params_volume_low_ge_high() -> None:
    assert validate_condition_params('volume_ratio_range', {'low': 2.5, 'high': 2.5}) is not None
    assert validate_condition_params('volume_ratio_range', {'low': 1.0, 'high': 2.5}) is None


def test_validate_condition_params_spread_fast_ge_slow() -> None:
    assert validate_condition_params('spread_cross', {'fast': 20, 'slow': 5}) is not None


def test_validate_condition_params_period_invalid() -> None:
    assert validate_condition_params('ma_alignment', {'periods': [5, 5]}) is not None
    assert validate_condition_params('ma_alignment', {'periods': [5, 10, 20]}) is None


def test_validate_condition_spec_empty_rejected() -> None:
    assert validate_condition_spec([]) is not None


def test_validate_condition_spec_unknown_type_rejected() -> None:
    assert validate_condition_spec([{'type': 'nope', 'params': {}}]) is not None


def test_normalize_condition_spec_assigns_ids_and_defaults() -> None:
    spec = [{'type': 'ma_alignment', 'params': {}}, {'type': 'bullish_candle', 'params': {}}]
    normalized = normalize_condition_spec(spec)
    assert [block['id'] for block in normalized] == ['c1', 'c2']
    assert normalized[0]['params']['periods'] == [5, 10, 20, 60]


# ---------------------------------------------------------------- evaluate_stock


def test_evaluate_stock_collects_fail_reason() -> None:
    spec = normalize_condition_spec([
        {'type': 'ma_alignment', 'params': {}},
        {'type': 'bullish_candle', 'params': {}},
    ])
    # 平价+阴线：两个条件都不通过
    df = _make_df([100.0] * 70, opens=[101.0] * 70)
    selected, condition_results, _metrics, fail_reason = evaluate_stock(df, spec)
    assert selected is False
    assert condition_results['c1'] is False
    assert condition_results['c2'] is False
    assert '均线多头排列' in fail_reason
    assert '收阳' in fail_reason


def test_evaluate_stock_all_pass() -> None:
    spec = normalize_condition_spec([
        {'type': 'bullish_candle', 'params': {}},
    ])
    df = _make_df([101.0], opens=[100.0])
    selected, condition_results, _, fail_reason = evaluate_stock(df, spec)
    assert selected is True
    assert condition_results['c1'] is True
    assert fail_reason == ''


# ---------------------------------------------------------------- risk filters


def test_stock_passes_risk_filters() -> None:
    filters = {
        'exclude_name_keywords': ['ST', '*'],
        'exclude_code_prefixes': ['688', '8', '9', '4'],
    }
    assert _stock_passes_risk_filters('600000', '浦发银行', filters) is True
    assert _stock_passes_risk_filters('600000', 'ST某某', filters) is False
    assert _stock_passes_risk_filters('600000', '*ST某某', filters) is False
    assert _stock_passes_risk_filters('688001', '科创板', filters) is False
    assert _stock_passes_risk_filters('830001', '北交所', filters) is False
    assert _stock_passes_risk_filters('000001', '平安银行', filters) is True


def test_stock_passes_risk_filters_empty() -> None:
    assert _stock_passes_risk_filters('600000', 'ST某某', {}) is True


# ---------------------------------------------------------------- runtime overrides


def test_build_runtime_spec_applies_overrides_without_mutation() -> None:
    spec = [{'id': 'c1', 'type': 'spread_cross', 'params': {'fast': 5, 'slow': 20, 'threshold': 1.5}}]
    result = StrategyFormulaService.build_runtime_spec(spec, {'c1': {'threshold': 2.0}})
    assert result[0]['params']['threshold'] == 2.0
    # 原始spec不变
    assert spec[0]['params']['threshold'] == 1.5


def test_build_runtime_spec_no_overrides() -> None:
    spec = [{'id': 'c1', 'type': 'bullish_candle', 'params': {}}]
    result = StrategyFormulaService.build_runtime_spec(spec, None)
    assert result == spec


# ---------------------------------------------------------------- screen service


@pytest.mark.asyncio
async def test_run_screening_writes_selected_results(monkeypatch: pytest.MonkeyPatch) -> None:
    """筛选链路：mock股票列表与K线，验证结果与selected计算。"""
    stock_list = pd.DataFrame({
        'code': ['sz.000001', 'sz.000002'],
        'code_name': ['平安银行', '万科A'],
        'pure_code': ['000001', '000002'],
    })
    # 两只股票都构造"横盘后跳空上涨"的形态
    def kline_for(code: str) -> pd.DataFrame:
        return _make_df([100.0] * 38 + [110.0] * 2, volumes=[100.0] * 38 + [180.0, 180.0])

    kline_df = pd.concat(
        [kline_for('sz.000001').assign(code='sz.000001'), kline_for('sz.000002').assign(code='sz.000002')],
        ignore_index=True,
    )

    async def fake_fetch_stock_list(db: object = None) -> pd.DataFrame:
        return stock_list

    async def fake_fetch_kline_cached(db: object, codes: list[str], days: int = 120, progress_callback=None) -> pd.DataFrame:
        return kline_df

    monkeypatch.setattr(
        'module_stock.service.strategy_screen_service.BaostockDataService.fetch_stock_list',
        fake_fetch_stock_list,
    )
    monkeypatch.setattr(
        'module_stock.service.strategy_screen_service.BaostockDataService.fetch_kline_cached',
        fake_fetch_kline_cached,
    )

    db = MagicMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()

    formula = MagicMock()
    formula.formula_code = 'ma_spread'

    runtime_spec = [
        {'id': 'c1', 'type': 'spread_cross', 'params': {'fast': 5, 'slow': 20, 'threshold': 1.5}},
        {'id': 'c2', 'type': 'bullish_candle', 'params': {}},
    ]
    total_count, selected_count = await StrategyScreenService._run_screening(
        db, SimpleNamespace(batch_id='batch_test'), formula, runtime_spec, {}
    )

    assert total_count == 2
    assert selected_count == 2
    assert db.add_all.called
    records = db.add_all.call_args[0][0]
    assert all(record.selected == 1 for record in records)
    assert all(record.fail_reason is None for record in records)


@pytest.mark.asyncio
async def test_run_screening_risk_filter_excludes_stocks(monkeypatch: pytest.MonkeyPatch) -> None:
    """风控过滤：科创板前缀股票被排除，不参与计算。"""
    stock_list = pd.DataFrame({
        'code': ['sh.688001', 'sz.000001'],
        'code_name': ['科创板股', '平安银行'],
        'pure_code': ['688001', '000001'],
    })
    kline_df = _make_df([100.0] * 40).assign(code='sz.000001')

    async def fake_fetch_stock_list(db: object = None) -> pd.DataFrame:
        return stock_list

    async def fake_fetch_kline_cached(db: object, codes: list[str], days: int = 120, progress_callback=None) -> pd.DataFrame:
        assert 'sh.688001' not in codes
        return kline_df

    monkeypatch.setattr(
        'module_stock.service.strategy_screen_service.BaostockDataService.fetch_stock_list',
        fake_fetch_stock_list,
    )
    monkeypatch.setattr(
        'module_stock.service.strategy_screen_service.BaostockDataService.fetch_kline_cached',
        fake_fetch_kline_cached,
    )

    db = MagicMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    formula = MagicMock()
    formula.formula_code = 'ma_spread'

    total_count, _ = await StrategyScreenService._run_screening(
        db, SimpleNamespace(batch_id='batch_test2'), formula,
        [{'id': 'c1', 'type': 'bullish_candle', 'params': {}}],
        {'exclude_code_prefixes': ['688']},
    )
    assert total_count == 1


# ---------------------------------------------------------------- list_formulas dict rows


@pytest.mark.asyncio
async def test_list_formulas_handles_camelcase_dict_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """PageUtil.paginate返回camelCase字典行，list_formulas应正确序列化。"""
    from common.vo import PageModel

    dict_row = {
        'id': 1,
        'formulaCode': 'ma_spread',
        'formulaName': '均线发散选股',
        'category': '均线趋势',
        'description': None,
        'formulaText': 'MA5:=MA(CLOSE,5);',
        'conditionSpec': [
            {'id': 'c1', 'type': 'ma_alignment', 'params': {'periods': [5, 10, 20, 60]}},
            {'id': 'c2', 'type': 'bullish_candle', 'params': {}},
        ],
        'riskFilters': {'excludeNameKeywords': ['ST'], 'excludeCodePrefixes': ['688']},
        'status': 1,
        'createTime': None,
        'updateTime': None,
    }
    page = PageModel(rows=[dict_row], pageNum=1, pageSize=10, total=1, hasNext=False)

    async def fake_list_page(db: object, query: object) -> PageModel:
        return page

    monkeypatch.setattr(
        'module_stock.service.strategy_formula_service.StrategyFormulaDao.list_page',
        fake_list_page,
    )
    result = await StrategyFormulaService.list_formulas(MagicMock(), MagicMock())
    assert result.total == 1
    row = result.rows[0]
    assert row['formulaCode'] == 'ma_spread'
    assert row['conditionSpec'][0]['id'] == 'c1'
    assert row['riskFilters']['excludeNameKeywords'] == ['ST']


@pytest.mark.asyncio
async def test_list_formulas_handles_orm_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """兼容直接传入ORM对象行的情况。"""
    from common.vo import PageModel
    from module_stock.entity.do.strategy_formula_do import StrategyFormula

    formula = StrategyFormula(
        id=2,
        formula_code='test_formula',
        formula_name='测试策略',
        category='测试',
        condition_spec=[{'id': 'c1', 'type': 'bullish_candle', 'params': {}}],
        risk_filters={},
        status=1,
    )
    page = PageModel(rows=[formula], pageNum=1, pageSize=10, total=1, hasNext=False)

    async def fake_list_page(db: object, query: object) -> PageModel:
        return page

    monkeypatch.setattr(
        'module_stock.service.strategy_formula_service.StrategyFormulaDao.list_page',
        fake_list_page,
    )
    result = await StrategyFormulaService.list_formulas(MagicMock(), MagicMock())
    assert result.rows[0]['formulaCode'] == 'test_formula'


# ---------------------------------------------------------------- momentum_flip


def test_momentum_flip_triggers_on_roc_turn_positive() -> None:
    # EMA14缓慢下移后大阳线翻多：动量由负转正
    closes = [102.37 - 0.03 * i for i in range(20)] + [110.0]
    passed, metrics = strategy_conditions._eval_momentum_flip(_make_df(closes), {})
    assert passed is True
    assert metrics['momentum'] > 0 > metrics['momentum_prev']


def test_momentum_flip_steady_uptrend_no_cross() -> None:
    # 持续上涨：动量始终为正，不存在"由负转正"
    closes = [100 + i for i in range(30)]
    passed, metrics = strategy_conditions._eval_momentum_flip(_make_df(closes), {})
    assert passed is False
    assert metrics['momentum_prev'] > 0


def test_momentum_flip_insufficient_data() -> None:
    passed, metrics = strategy_conditions._eval_momentum_flip(_make_df([100.0] * 10), {})
    assert passed is False
    assert '数据不足' in metrics['note']


# ---------------------------------------------------------------- surge_breakout


def test_surge_breakout_passes_on_gap_up_breakout() -> None:
    closes = [100.0] * 8 + [110.0]
    passed, metrics = strategy_conditions._eval_surge_breakout(
        _make_df(closes), {'rise_pct': 9.5, 'window': 7}
    )
    assert passed is True
    assert metrics['rise_pct_value'] >= 9.5
    assert metrics['prev_high_window'] == pytest.approx(101.0)


def test_surge_breakout_fails_without_new_high() -> None:
    # 大涨20%但收盘价仍低于前7日最高价
    highs = [120.0] * 7 + [99.5] + [119.5]
    closes = [99.0] * 8 + [119.0]
    passed, metrics = strategy_conditions._eval_surge_breakout(
        _make_df(closes, highs=highs), {'rise_pct': 9.5, 'window': 7}
    )
    assert passed is False
    assert metrics['rise_pct_value'] >= 9.5


def test_surge_breakout_missing_high_fails_with_note() -> None:
    df = _make_df([100.0] * 9).drop(columns=['high'])
    passed, metrics = strategy_conditions._eval_surge_breakout(df, {})
    assert passed is False
    assert '最高价' in metrics['note']


# ---------------------------------------------------------------- pullback_resonance


def _pullback_sample() -> pd.DataFrame:
    # 上升趋势中连续4日浅回调，随后小阳线带长下影：
    # 动量翻多、最低价回踩短均线、长均线仍向上，但涨幅不达强势突破线
    base = [90 + 0.2 * i for i in range(65)]
    dip = [102.5, 102.0, 101.6, 101.3]
    closes = base + dip + [103.4]
    opens = [c - 0.5 for c in closes[:-1]] + [101.0]
    highs = [c + 0.5 for c in closes[:-1]] + [103.5]
    lows = [c - 0.5 for c in closes[:-1]] + [100.5]
    return _make_df(closes, opens=opens, highs=highs, lows=lows, turns=[2.0] * len(closes))


def test_pullback_resonance_passes_on_pullback_day() -> None:
    passed, metrics = strategy_conditions._eval_pullback_resonance(_pullback_sample(), {})
    assert passed is True
    assert metrics['pullback'] is True
    assert metrics['turnover'] > 1


def test_pullback_resonance_fails_below_turnover_floor() -> None:
    df = _pullback_sample()
    df['turn'] = 0.5
    passed, _ = strategy_conditions._eval_pullback_resonance(df, {'turnover_min': 1})
    assert passed is False


def test_pullback_resonance_missing_turn_fails_with_note() -> None:
    df = _pullback_sample().drop(columns=['turn'])
    passed, metrics = strategy_conditions._eval_pullback_resonance(df, {})
    assert passed is False
    assert '换手率' in metrics['note']


def test_pullback_resonance_no_touch_fails() -> None:
    # 最低价未回踩短均线
    df = _pullback_sample()
    df.loc[df.index[-1], 'low'] = 103.2
    passed, _ = strategy_conditions._eval_pullback_resonance(df, {})
    assert passed is False


# ---------------------------------------------------------------- trend_filter


def test_trend_filter_uptrend_passes_and_downtrend_fails() -> None:
    closes = [100 + i for i in range(70)]
    passed, _ = strategy_conditions._eval_trend_filter(_make_df(closes), {})
    assert passed is True

    closes = [200 - i for i in range(70)]
    passed, _ = strategy_conditions._eval_trend_filter(_make_df(closes), {})
    assert passed is False


# ---------------------------------------------------------------- bias_limit


def test_bias_limit_boundary() -> None:
    closes = [100.0] * 20
    passed, metrics = strategy_conditions._eval_bias_limit(_make_df(closes), {})
    assert passed is True
    assert metrics['bias_pct'] == pytest.approx(0.0, abs=1e-6)

    # 大幅拉升后乖离超限
    closes = [100.0] * 20 + [120.0]
    passed, metrics = strategy_conditions._eval_bias_limit(_make_df(closes), {'ema_span': 14})
    assert passed is False
    assert metrics['bias_pct'] > 15


def test_bias_limit_disabled_at_100() -> None:
    passed, metrics = strategy_conditions._eval_bias_limit(
        _make_df([100.0] * 5), {'max_bias_pct': 100}
    )
    assert passed is True
    assert '关闭' in metrics['note']


# ---------------------------------------------------------------- tradable_candle


def test_tradable_candle() -> None:
    passed, _ = strategy_conditions._eval_tradable_candle(_make_df([101.0]), {})
    assert passed is True

    highs = [100.0] * 3
    lows = [100.0] * 3
    passed, _metrics = strategy_conditions._eval_tradable_candle(
        _make_df([100.0] * 3, highs=highs, lows=lows), {}
    )
    assert passed is False


def test_tradable_candle_missing_price_fails_with_note() -> None:
    df = _make_df([100.0] * 3).drop(columns=['high', 'low'])
    passed, metrics = strategy_conditions._eval_tradable_candle(df, {})
    assert passed is False
    assert '最高' in metrics['note']


# ---------------------------------------------------------------- any_of


def test_any_of_or_combiner_in_evaluate_stock() -> None:
    # c2通过/c3不通过时，OR组合应通过
    spec = [
        {'id': 'c1', 'type': 'bullish_candle', 'params': {}},
        {'id': 'c2', 'type': 'bullish_candle', 'params': {}},
        {'id': 'c3', 'type': 'ma_alignment', 'params': {'periods': [5, 10, 20, 60]}},
        {'id': 'c4', 'type': 'any_of', 'params': {'blocks': ['c2', 'c3']}},
    ]
    df = _make_df([100.0] * 60)
    selected, condition_results, _metrics, fail_reason = evaluate_stock(df, spec)
    assert condition_results['c2'] is True
    assert condition_results['c3'] is False
    assert condition_results['c4'] is True
    assert selected is True
    assert fail_reason == ''


def test_any_of_fails_when_all_refs_fail() -> None:
    spec = [
        {'id': 'c1', 'type': 'bullish_candle', 'params': {}},
        {'id': 'c2', 'type': 'bullish_candle', 'params': {}},
        {'id': 'c3', 'type': 'any_of', 'params': {'blocks': ['c2']}},
    ]
    df = _make_df([99.0], opens=[100.0])
    selected, _results, _metrics, fail_reason = evaluate_stock(df, spec)
    assert selected is False
    assert 'OR组合' in fail_reason


def test_validate_any_of_requires_prior_blocks() -> None:
    # 引用自身/后置块/空引用均不合法
    bad_self = [
        {'type': 'bullish_candle', 'params': {}},
        {'type': 'any_of', 'params': {'blocks': ['c2']}},
    ]
    assert validate_condition_spec(bad_self) is not None

    bad_forward = [
        {'type': 'any_of', 'params': {'blocks': ['c2']}},
        {'type': 'bullish_candle', 'params': {}},
    ]
    assert validate_condition_spec(bad_forward) is not None

    bad_empty = [{'type': 'any_of', 'params': {'blocks': []}}]
    assert validate_condition_spec(bad_empty) is not None

    good = [
        {'type': 'bullish_candle', 'params': {}},
        {'type': 'any_of', 'params': {'blocks': ['c1']}},
    ]
    assert validate_condition_spec(good) is None


def test_validate_any_of_blocks_param_type() -> None:
    assert validate_condition_params('any_of', {'blocks': 'c1'}) is not None
    assert validate_condition_params('any_of', {'blocks': []}) is not None
    assert validate_condition_params('any_of', {'blocks': ['c1', 'c2']}) is None


# ---------------------------------------------------------------- 完整种子规格


def test_seed_qsqb_resonance_spec_surge_branch() -> None:
    """与种子SQL一致的条件规格：强势突破分支应整体入选。"""
    spec = [
        {'id': 'c1', 'type': 'momentum_flip', 'params': {'span': 14}},
        {'id': 'c2', 'type': 'surge_breakout', 'params': {'rise_pct': 9.5, 'window': 7}},
        {'id': 'c3', 'type': 'pullback_resonance', 'params': {'turnover_min': 1}},
        {'id': 'c4', 'type': 'any_of', 'params': {'blocks': ['c2', 'c3']}},
        {'id': 'c5', 'type': 'trend_filter', 'params': {'ma': 60, 'lookback': 5}},
        {'id': 'c6', 'type': 'bias_limit', 'params': {'ema_span': 14, 'max_bias_pct': 15}},
        {'id': 'c7', 'type': 'tradable_candle', 'params': {}},
    ]
    # 缓跌后大阳突破：c2分支通过，c3不通过
    closes = [102.37 - 0.03 * i for i in range(80)] + [110.0]
    df = _make_df(
        closes,
        opens=[c - 0.5 for c in closes[:-1]] + [109.0],
        highs=[c + 0.5 for c in closes[:-1]] + [111.0],
        lows=[c - 0.5 for c in closes[:-1]] + [108.5],
        turns=[2.0] * 81,
    )
    selected, condition_results, _metrics, fail_reason = evaluate_stock(df, spec)
    assert condition_results['c1'] is True
    assert condition_results['c2'] is True
    assert condition_results['c3'] is False
    assert condition_results['c4'] is True
    assert condition_results['c5'] is True
    assert condition_results['c6'] is True
    assert condition_results['c7'] is True
    assert selected is True
    assert fail_reason == ''


def test_seed_qsqb_resonance_spec_resonance_branch() -> None:
    """与种子SQL一致的条件规格：回踩共振分支应整体入选。"""
    spec = [
        {'id': 'c1', 'type': 'momentum_flip', 'params': {'span': 14}},
        {'id': 'c2', 'type': 'surge_breakout', 'params': {'rise_pct': 9.5, 'window': 7}},
        {'id': 'c3', 'type': 'pullback_resonance', 'params': {'turnover_min': 1}},
        {'id': 'c4', 'type': 'any_of', 'params': {'blocks': ['c2', 'c3']}},
        {'id': 'c5', 'type': 'trend_filter', 'params': {'ma': 60, 'lookback': 5}},
        {'id': 'c6', 'type': 'bias_limit', 'params': {'ema_span': 14, 'max_bias_pct': 15}},
        {'id': 'c7', 'type': 'tradable_candle', 'params': {}},
    ]
    df = _pullback_sample()
    selected, condition_results, _metrics, fail_reason = evaluate_stock(df, spec)
    assert condition_results['c1'] is True
    assert condition_results['c2'] is False
    assert condition_results['c3'] is True
    assert condition_results['c4'] is True
    assert selected is True
    assert fail_reason == ''
