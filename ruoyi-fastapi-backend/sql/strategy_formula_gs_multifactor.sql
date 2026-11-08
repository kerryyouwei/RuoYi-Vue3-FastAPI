-- ============================================================
-- 策略公式扩展：国盛多因子·IC加权+Lasso收益预测(gs_multi_factor)
-- 依赖: strategy_formula相关表(先执行strategy_formula.sql)，
--       后端需包含 strategy_factor_engine.py 与 factor_composite 条件类型
-- 数据源: 系统已有数据源(Baostock K线缓存 + 财务缓存)，数据存在天然延迟
-- 幂等: not exists 防重
-- ============================================================

-- 种子数据：国盛多因子综合选股
-- 条件语义：
--   c1 多因子综合评分TopN
--      · 9大类因子体系：波动性(20日收益波动/60日特质波动)、成长(净利润同比/净资产同比)、
--        反转(252日动量/20日反转)、价值(市盈率倒数/市净率倒数)、
--        流动性(20日均换手/Amihud非流动性)、盈利(ROE/毛利率)
--      · 杠杆/红利/质量三类因系统数据源缺失自动降级(结果指标中明确标注)
--      · 因子按历史ICIR加权(ic_window个截面、fwd_days前瞻收益)
--      · Lasso(坐标下降)预测前瞻收益，与IC加权因子得分按lasso_weight融合
--      · 横截面综合得分前top_n名入选
-- 风控：排除ST/*、科创板688、北交所8/4、9开头
insert into strategy_formula (
  formula_code, formula_name, category, description, formula_text, condition_spec, risk_filters, status, create_time
)
select
  'gs_multi_factor', '国盛多因子·IC加权+Lasso', '多因子',
  '国盛证券9大类多因子体系(数据源受限类别自动降级) + 因子ICIR加权 + Lasso收益预测融合的横截面TopN周频选股；基于系统Baostock K线/财务缓存，数据存在天然延迟',
  '# 国盛多因子·IC加权+Lasso 选股公式说明
#
# 一、因子体系(9大类，其中3类数据源缺失自动降级)
#   1.波动性  ret_std_20(20日日收益标准差,低好) / ivol_60(60日特质波动代理,低好)
#   2.成长    yoy_ni(净利润同比,高好) / yoy_equity(净资产同比,高好)
#   3.反转    mom_252(252交易日动量,低好) / reverse_20(20日收益,低好)
#   4.杠杆    [降级] 系统无负债数据
#   5.红利    [降级] 系统无分红数据
#   6.价值    ep(1/peTTM,高好) / bp(1/pbMRQ,高好)
#   7.流动性  turn_mean_20(20日均换手,低好) / illiq_20(Amihud|收益|/成交额,高好)
#   8.盈利    roe(ROE,高好) / grossmargin(销售毛利率,高好)
#   9.质量    [降级] 系统无现金流量/营运资本数据
#
# 二、合成方法
#   类内得分 = 类内因子ICIR加权平均(方向调整后的百分位排名0-100)
#   因子总得分 = 各大类等权累加(与国盛"选股体系"一致的类别等权)
#   IC加权: 近ic_window个隔fwd_days交易日截面上的RankIC均值/标准差(ICIR)，截断负值后归一化
#   Lasso: 堆叠历史截面的因子z-score -> 前瞻fwd_days收益z-score，标准化Lasso(坐标下降)
#           预测最新截面收益，取百分位排名得分
#   综合得分 = (1-lasso_weight)*因子得分 + lasso_weight*Lasso得分
#
# 三、选股
#   综合得分横截面排名前top_n名入选，周频调仓建议等权持有。
#
# 四、参数
#   top_n=50          横截面入选数量
#   kline_days=420    K线回看天数(覆盖252日动量约需370+自然日)
#   ic_window=60      IC回看截面数(约15个月)
#   fwd_days=5        前瞻收益天数(周频)
#   ic_min=0          平均IC低于该值的因子权重置零
#   lasso_weight=0.5  Lasso得分权重
#   lasso_alpha=0.01  Lasso正则强度(标准化数据)
#   use_ic_weight=True / use_lasso=True',
  '[{"id":"c1","type":"factor_composite","params":{"top_n":50,"kline_days":420,"ic_window":60,"fwd_days":5,"ic_min":0,"lasso_weight":0.5,"lasso_alpha":0.01,"use_ic_weight":true,"use_lasso":true}}]',
  '{"exclude_name_keywords":["ST","*"],"exclude_code_prefixes":["688","8","9","4"]}',
  1, current_timestamp
from (select 1) as dummy
where not exists (select 1 from strategy_formula where formula_code = 'gs_multi_factor');
