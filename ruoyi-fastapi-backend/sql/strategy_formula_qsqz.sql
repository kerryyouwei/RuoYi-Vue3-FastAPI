-- ============================================================
-- 策略公式扩展：强势启爆共振·增强版(qsqb_resonance)
-- 依赖: strategy_formula相关表(先执行strategy_formula.sql)
-- 幂等说明: alter列已存在时报错可忽略; insert用not exists防重
-- ============================================================

-- K线缓存表扩展high/low列(强势突破/回踩共振/非一字板判断需要)
alter table multi_factor_kline_cache
  add column `high` decimal(12,4) null comment '最高价' after `open`;
alter table multi_factor_kline_cache
  add column `low` decimal(12,4) null comment '最低价' after `high`;

-- 种子数据：强势启爆共振·增强版
-- 条件语义：
--   c1 动量翻多     EMA14日变化率由负转正
--   c2 强势突破     涨幅>=9.5% 且 收盘>=前7日最高价
--   c3 回踩共振     换手率>1% 且 长均线向上 且 最低价回踩短均线 且 短均线向上
--   c4 OR组合       c2或c3任一成立
--   c5 中期趋势向上 C>MA60 且 MA60>=5日前
--   c6 乖离过滤     |C-EMA14|/EMA14<=15%
--   c7 可交易       最高价>最低价(非一字板)
insert into strategy_formula (
  formula_code, formula_name, category, description, formula_text, condition_spec, risk_filters, status, create_time
)
select
  'qsqb_resonance', '强势启爆共振·增强版', '量价共振',
  'EMA14动量翻多+强势突破/多头回踩双买点+趋势/乖离/可交易三重过滤的启动追涨选股，内置ST/科创板/北交所过滤',
  'E14:=EMA(C,14);
动量:=(E14-REF(E14,1))/REF(E14,1)*100;
翻多:=CROSS(动量,0);
短均线:=EMA(EMA(EMA(C,2),2),5);
长均线:=EMA(EMA(EMA(EMA(C,2),2),2),13);
短多:=短均线>REF(短均线,1);
长多:=长均线>REF(长均线,1);
强势提示:=翻多 AND C>REF(C,1)*1.095 AND C>=REF(HHV(H,7),1);
换手率:=V/CAPITAL*100;
共振:=翻多 AND 换手率>1 AND 长多 AND L<短均线 AND 短多;
趋势过滤:=C>MA(C,60) AND MA(C,60)>=REF(MA(C,60),5);
乖离:=ABS((C-E14)/E14)*100;
位置过滤:=乖离<=15;
可交易:=H>L;
XG:(强势提示 OR 共振) AND 趋势过滤 AND 位置过滤 AND 可交易;',
  '[{"id":"c1","type":"momentum_flip","params":{"span":14}},{"id":"c2","type":"surge_breakout","params":{"rise_pct":9.5,"window":7}},{"id":"c3","type":"pullback_resonance","params":{"turnover_min":1}},{"id":"c4","type":"any_of","params":{"blocks":["c2","c3"]}},{"id":"c5","type":"trend_filter","params":{"ma":60,"lookback":5}},{"id":"c6","type":"bias_limit","params":{"ema_span":14,"max_bias_pct":15}},{"id":"c7","type":"tradable_candle","params":{}}]',
  '{"exclude_name_keywords":["ST","*"],"exclude_code_prefixes":["688","8","9","4"]}',
  1, current_timestamp
from (select 1) as dummy
where not exists (select 1 from strategy_formula where formula_code = 'qsqb_resonance');
