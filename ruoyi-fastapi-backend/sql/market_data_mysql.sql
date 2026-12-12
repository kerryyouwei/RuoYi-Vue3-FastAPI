-- 股票/指数行情数据表：MySQL
-- 与 SQLAlchemy 实体 module_stock/entity/do/market_data_do.py 保持一致。
-- 已有库升级：直接执行本文件即可（create table if not exists）。

create table if not exists stock_list (
  id bigint not null auto_increment comment '记录ID',
  code varchar(12) not null comment '股票代码',
  name varchar(100) not null comment '股票名称',
  sse varchar(8) null comment '市场：sh/sz/bj',
  ipo_date date null comment '上市日期',
  out_date date null comment '退市日期',
  status varchar(1) not null default '1' comment '状态：1上市，0退市',
  create_time datetime(3) null comment '创建时间',
  update_time datetime(3) null comment '更新时间',
  primary key (id),
  key ix_stock_list_code (code),
  unique key uq_stock_list_code_sse (code, sse),
  key ix_stock_list_name (name)
) engine=innodb comment='A股股票列表';

create table if not exists stock_day (
  id bigint not null auto_increment comment '记录ID',
  code varchar(12) not null comment '股票代码',
  date date not null comment '交易日期',
  open decimal(20,8) not null comment '开盘价',
  high decimal(20,8) not null comment '最高价',
  low decimal(20,8) not null comment '最低价',
  close decimal(20,8) not null comment '收盘价',
  vol decimal(24,4) not null comment '成交量',
  amount decimal(24,4) null comment '成交额',
  date_stamp double null comment '日期时间戳',
  time_stamp double null comment '时间时间戳',
  create_time datetime(3) null comment '创建时间',
  update_time datetime(3) null comment '更新时间',
  primary key (id),
  unique key uq_stock_day_code_date (code, date),
  key ix_stock_day_code (code)
) engine=innodb comment='股票日线数据';

create table if not exists index_day (
  id bigint not null auto_increment comment '记录ID',
  code varchar(12) not null comment '指数代码',
  date date not null comment '交易日期',
  open decimal(20,8) not null comment '开盘价',
  high decimal(20,8) not null comment '最高价',
  low decimal(20,8) not null comment '最低价',
  close decimal(20,8) not null comment '收盘价',
  vol decimal(24,4) not null comment '成交量',
  amount decimal(24,4) null comment '成交额',
  date_stamp double null comment '日期时间戳',
  time_stamp double null comment '时间时间戳',
  create_time datetime(3) null comment '创建时间',
  update_time datetime(3) null comment '更新时间',
  primary key (id),
  unique key uq_index_day_code_date (code, date),
  key ix_index_day_code (code)
) engine=innodb comment='指数日线数据';

create table if not exists stock_realtime (
  id bigint not null auto_increment comment '记录ID',
  code varchar(12) not null comment '股票代码',
  date date not null comment '行情日期',
  price decimal(20,8) not null comment '最新价',
  open decimal(20,8) null comment '开盘价',
  high decimal(20,8) null comment '最高价',
  low decimal(20,8) null comment '最低价',
  pre_close decimal(20,8) null comment '昨收价',
  volume decimal(24,4) null comment '成交量',
  amount decimal(24,4) null comment '成交额',
  quote_time varchar(40) null comment '行情更新时间',
  create_time datetime(3) null comment '创建时间',
  update_time datetime(3) null comment '更新时间',
  primary key (id),
  unique key uq_stock_realtime_code_date (code, date),
  key ix_stock_realtime_code (code)
) engine=innodb comment='股票实时行情快照';

-- 旧版本曾把 code 单独设为唯一键；Baostock 中同一代码可能同时出现在指数和股票市场。
-- 例如：000001(sh, 上证综合指数) 与 000001(sz, 平安银行)。这里兼容升级为 (code, sse) 唯一。
set @ix_stock_list_code_exists = (
  select count(*) from information_schema.statistics
  where table_schema = database()
    and table_name = 'stock_list'
    and index_name = 'ix_stock_list_code'
    and non_unique = 0
);
set @drop_old_stock_list_index_sql = if(
  @ix_stock_list_code_exists > 0,
  'alter table stock_list drop index ix_stock_list_code',
  'select 1'
);
prepare drop_old_stock_list_index_stmt from @drop_old_stock_list_index_sql;
execute drop_old_stock_list_index_stmt;
deallocate prepare drop_old_stock_list_index_stmt;

set @uq_stock_list_code_exists = (
  select count(*) from information_schema.statistics
  where table_schema = database()
    and table_name = 'stock_list'
    and index_name = 'uq_stock_list_code'
    and non_unique = 0
);
set @drop_uq_stock_list_code_sql = if(
  @uq_stock_list_code_exists > 0,
  'alter table stock_list drop index uq_stock_list_code',
  'select 1'
);
prepare drop_uq_stock_list_code_stmt from @drop_uq_stock_list_code_sql;
execute drop_uq_stock_list_code_stmt;
deallocate prepare drop_uq_stock_list_code_stmt;

set @uq_stock_list_code_sse_exists = (
  select count(*) from information_schema.statistics
  where table_schema = database()
    and table_name = 'stock_list'
    and index_name = 'uq_stock_list_code_sse'
    and non_unique = 0
);
set @add_uq_stock_list_code_sse_sql = if(
  @uq_stock_list_code_sse_exists = 0,
  'alter table stock_list add unique key uq_stock_list_code_sse (code, sse)',
  'select 1'
);
prepare add_uq_stock_list_code_sse_stmt from @add_uq_stock_list_code_sse_sql;
execute add_uq_stock_list_code_sse_stmt;
deallocate prepare add_uq_stock_list_code_sse_stmt;
