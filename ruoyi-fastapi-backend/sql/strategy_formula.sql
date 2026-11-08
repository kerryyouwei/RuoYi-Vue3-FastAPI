-- ============================================================
-- 策略公式管理与通用策略选股
-- 依赖: multi_factor_kline_cache(需先执行open列扩展)
-- ============================================================

-- K线缓存表扩展open列(策略选股收阳判断需要；幂等: 已存在时报错可忽略)
alter table multi_factor_kline_cache
  add column `open` decimal(12,4) null comment '开盘价' after volume;

-- 历史表结构修复：结果表补齐update_time(幂等: 已存在时报错可忽略)
alter table strategy_screen_result
  add column update_time datetime(3) null comment '更新时间' after create_time;

-- 策略公式表
create table if not exists strategy_formula (
  id bigint not null auto_increment,
  formula_code varchar(32) not null comment '策略公式编码',
  formula_name varchar(100) not null comment '策略名称',
  category varchar(50) null comment '策略分类',
  description varchar(500) null comment '策略描述',
  formula_text text null comment '原始公式文本(如通达信公式，仅作文档参考)',
  condition_spec json not null comment '条件块定义JSON数组',
  risk_filters json null comment '风控预过滤JSON(排除名称关键词/代码前缀)',
  status tinyint not null default 1 comment '状态(1启用 0停用)',
  create_time datetime(3) null comment '创建时间',
  update_time datetime(3) null comment '更新时间',
  primary key (id),
  unique key uq_strategy_formula_code (formula_code)
) engine=innodb comment='选股策略公式表';

-- 策略选股计算批次表
create table if not exists strategy_screen_batch (
  id bigint not null auto_increment,
  batch_id varchar(32) not null comment '批次ID',
  formula_code varchar(32) not null comment '策略公式编码',
  calc_date date not null comment '计算日期',
  total_count bigint not null default 0 comment '参与计算股票总数',
  selected_count bigint not null default 0 comment '入选股票数',
  status varchar(20) not null default 'running' comment '批次状态(running/completed/failed)',
  message varchar(500) null comment '批次消息(失败原因等)',
  elapsed_seconds decimal(10,1) null comment '计算耗时(秒)',
  create_time datetime(3) null comment '创建时间',
  update_time datetime(3) null comment '更新时间',
  primary key (id),
  unique key uq_strategy_screen_batch_id (batch_id),
  key ix_strategy_screen_batch_formula (formula_code)
) engine=innodb comment='策略选股计算批次表';

-- 策略选股结果表
create table if not exists strategy_screen_result (
  id bigint not null auto_increment,
  batch_id varchar(32) not null comment '批次ID',
  formula_code varchar(32) not null comment '策略公式编码',
  code varchar(6) not null comment '6位股票代码',
  name varchar(100) null comment '股票简称',
  calc_date date not null comment '计算日期',
  selected tinyint not null default 0 comment '是否入选(全部条件通过)',
  condition_results json null comment '各条件通过情况JSON',
  metrics json null comment '条件指标值JSON',
  fail_reason varchar(255) null comment '未通过条件汇总',
  create_time datetime(3) null comment '创建时间',
  update_time datetime(3) null comment '更新时间',
  primary key (id),
  unique key uq_strategy_screen_batch_code (batch_id, code),
  key ix_strategy_screen_result_formula (formula_code),
  key ix_strategy_screen_result_code (code)
) engine=innodb comment='策略选股结果表';

-- 种子数据：均线发散选股(多因子同源的均线刚发散策略)
insert into strategy_formula (
  formula_code, formula_name, category, description, formula_text, condition_spec, risk_filters, status, create_time
)
select
  'ma_spread', '均线发散选股', '均线趋势',
  '均线多头排列+刚发散+温和放量+位置安全的趋势启动选股，内置ST/北交所过滤与60日高点回撤保护',
  'MA5:=MA(CLOSE,5);
MA10:=MA(CLOSE,10);
MA20:=MA(CLOSE,20);
MA60:=MA(CLOSE,60);
多头排列:=MA5>MA10 AND MA10>MA20 AND MA20>MA60;
均线向上:=MA5>REF(MA5,1) AND MA10>REF(MA10,1) AND MA20>REF(MA20,1);
间距值:=(MA5-MA20)/MA20*100;
刚发散:=CROSS(间距值,1.5);
位置安全:=CLOSE/MA60<1.10;
温和放量:=VOL>MA(VOL,5)*1.2 AND VOL<MA(VOL,5)*2.5;
收阳:=CLOSE>OPEN;
XG:多头排列 AND 均线向上 AND 刚发散 AND 位置安全 AND 温和放量 AND 收阳;',
  '[{"id":"c1","type":"ma_alignment","params":{"periods":[5,10,20,60]}},{"id":"c2","type":"ma_rising","params":{"periods":[5,10,20]}},{"id":"c3","type":"spread_cross","params":{"fast":5,"slow":20,"threshold":1.5}},{"id":"c4","type":"price_position","params":{"ma":60,"max_ratio":1.1}},{"id":"c5","type":"drawdown_limit","params":{"window":60,"max_drawdown_pct":15}},{"id":"c6","type":"volume_ratio_range","params":{"ma_window":5,"low":1.2,"high":2.5,"exclude_today":true}},{"id":"c7","type":"bullish_candle","params":{}}]',
  '{"exclude_name_keywords":["ST","*"],"exclude_code_prefixes":["688","8","9","4"]}',
  1, current_timestamp
from (select 1) as dummy
where not exists (select 1 from strategy_formula where formula_code = 'ma_spread');

-- ===================== 菜单与按钮权限 =====================
-- 股票管理 > 策略公式管理
insert into sys_menu (
  menu_name, parent_id, order_num, path, component, query, route_name,
  is_frame, is_cache, menu_type, visible, status, perms, icon,
  create_by, create_time, update_by, update_time, remark
)
select
  '策略公式管理', 121, 5, 'strategyFormula', 'stock/strategyFormula/index', '', '',
  1, 0, 'C', '0', '0', 'stock:strategyFormula:list', 'edit',
  'admin', current_timestamp, '', null, '选股策略公式集中管理菜单'
from (select 1) as dummy
where not exists (
  select 1 from sys_menu where menu_name = '策略公式管理' and parent_id = 121
);

set @strategy_formula_menu_id = (
  select menu_id from sys_menu where menu_name = '策略公式管理' and parent_id = 121 limit 1
);

insert into sys_menu (menu_name, parent_id, order_num, path, component, query, route_name, is_frame, is_cache, menu_type, visible, status, perms, icon, create_by, create_time, update_by, update_time, remark)
select '公式查询', @strategy_formula_menu_id, 1, '#', '', '', '', 1, 0, 'F', '0', '0', 'stock:strategyFormula:list', '#', 'admin', current_timestamp, '', null, ''
from (select 1) as dummy where not exists (select 1 from sys_menu where menu_name = '公式查询' and parent_id = @strategy_formula_menu_id);

insert into sys_menu (menu_name, parent_id, order_num, path, component, query, route_name, is_frame, is_cache, menu_type, visible, status, perms, icon, create_by, create_time, update_by, update_time, remark)
select '公式新增', @strategy_formula_menu_id, 2, '#', '', '', '', 1, 0, 'F', '0', '0', 'stock:strategyFormula:add', '#', 'admin', current_timestamp, '', null, ''
from (select 1) as dummy where not exists (select 1 from sys_menu where menu_name = '公式新增' and parent_id = @strategy_formula_menu_id);

insert into sys_menu (menu_name, parent_id, order_num, path, component, query, route_name, is_frame, is_cache, menu_type, visible, status, perms, icon, create_by, create_time, update_by, update_time, remark)
select '公式编辑', @strategy_formula_menu_id, 3, '#', '', '', '', 1, 0, 'F', '0', '0', 'stock:strategyFormula:edit', '#', 'admin', current_timestamp, '', null, ''
from (select 1) as dummy where not exists (select 1 from sys_menu where menu_name = '公式编辑' and parent_id = @strategy_formula_menu_id);

insert into sys_menu (menu_name, parent_id, order_num, path, component, query, route_name, is_frame, is_cache, menu_type, visible, status, perms, icon, create_by, create_time, update_by, update_time, remark)
select '公式删除', @strategy_formula_menu_id, 4, '#', '', '', '', 1, 0, 'F', '0', '0', 'stock:strategyFormula:remove', '#', 'admin', current_timestamp, '', null, ''
from (select 1) as dummy where not exists (select 1 from sys_menu where menu_name = '公式删除' and parent_id = @strategy_formula_menu_id);

-- 股票管理 > 策略选股
insert into sys_menu (
  menu_name, parent_id, order_num, path, component, query, route_name,
  is_frame, is_cache, menu_type, visible, status, perms, icon,
  create_by, create_time, update_by, update_time, remark
)
select
  '策略选股', 121, 6, 'strategyScreen', 'stock/strategyScreen/index', '', '',
  1, 0, 'C', '0', '0', 'stock:strategyScreen:list', 'chart',
  'admin', current_timestamp, '', null, '基于策略公式的通用选股筛选菜单'
from (select 1) as dummy
where not exists (
  select 1 from sys_menu where menu_name = '策略选股' and parent_id = 121
);

set @strategy_screen_menu_id = (
  select menu_id from sys_menu where menu_name = '策略选股' and parent_id = 121 limit 1
);

insert into sys_menu (menu_name, parent_id, order_num, path, component, query, route_name, is_frame, is_cache, menu_type, visible, status, perms, icon, create_by, create_time, update_by, update_time, remark)
select '触发计算', @strategy_screen_menu_id, 1, '#', '', '', '', 1, 0, 'F', '0', '0', 'stock:strategyScreen:calculate', '#', 'admin', current_timestamp, '', null, ''
from (select 1) as dummy where not exists (select 1 from sys_menu where menu_name = '触发计算' and parent_id = @strategy_screen_menu_id);

insert into sys_menu (menu_name, parent_id, order_num, path, component, query, route_name, is_frame, is_cache, menu_type, visible, status, perms, icon, create_by, create_time, update_by, update_time, remark)
select '结果查询', @strategy_screen_menu_id, 2, '#', '', '', '', 1, 0, 'F', '0', '0', 'stock:strategyScreen:list', '#', 'admin', current_timestamp, '', null, ''
from (select 1) as dummy where not exists (select 1 from sys_menu where menu_name = '结果查询' and parent_id = @strategy_screen_menu_id);

insert into sys_menu (menu_name, parent_id, order_num, path, component, query, route_name, is_frame, is_cache, menu_type, visible, status, perms, icon, create_by, create_time, update_by, update_time, remark)
select '加入股票池', @strategy_screen_menu_id, 3, '#', '', '', '', 1, 0, 'F', '0', '0', 'stock:strategyScreen:poolAdd', '#', 'admin', current_timestamp, '', null, ''
from (select 1) as dummy where not exists (select 1 from sys_menu where menu_name = '加入股票池' and parent_id = @strategy_screen_menu_id);
