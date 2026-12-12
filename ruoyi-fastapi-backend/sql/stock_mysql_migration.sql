-- =============================================================
-- 股票模块去MongoDB化：MySQL数据表（替代QUANTAXIS的MongoDB集合）
-- stock_list_cache       替代 MongoDB stock_list 集合
-- stock_realtime_snapshot 替代 MongoDB stock_realtime 集合
-- index_day_cache        替代 MongoDB index_day 集合
-- （股票日线已复用 multi_factor_kline_cache 表，无需新建）
-- =============================================================

CREATE TABLE IF NOT EXISTS stock_list_cache (
    id          BIGINT       NOT NULL AUTO_INCREMENT COMMENT '记录ID',
    code        VARCHAR(12)  NOT NULL COMMENT 'Baostock代码，如sh.600000',
    pure_code   VARCHAR(6)   NOT NULL COMMENT '6位股票代码',
    name        VARCHAR(100) NULL COMMENT '股票名称',
    sse         VARCHAR(2)   NOT NULL DEFAULT 'sz' COMMENT '市场：sh上海，sz深圳',
    ipo_date    DATE         NULL COMMENT '上市日期',
    out_date    DATE         NULL COMMENT '退市日期',
    status      VARCHAR(1)   NOT NULL DEFAULT '1' COMMENT '状态：1上市，0退市',
    update_time DATETIME     NULL COMMENT '更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uq_stock_list_pure_code (pure_code),
    KEY idx_stock_list_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci COMMENT='A股股票列表缓存表';

CREATE TABLE IF NOT EXISTS stock_realtime_snapshot (
    id          BIGINT        NOT NULL AUTO_INCREMENT COMMENT '记录ID',
    code        VARCHAR(6)    NOT NULL COMMENT '6位股票代码',
    snap_date   DATE          NOT NULL COMMENT '快照日期',
    price       DECIMAL(12,4) NULL COMMENT '最新价/收盘价',
    open        DECIMAL(12,4) NULL COMMENT '开盘价',
    high        DECIMAL(12,4) NULL COMMENT '最高价',
    low         DECIMAL(12,4) NULL COMMENT '最低价',
    pre_close   DECIMAL(12,4) NULL COMMENT '昨收价',
    volume      DECIMAL(20,2) NULL COMMENT '成交量',
    amount      DECIMAL(20,2) NULL COMMENT '成交额',
    update_time DATETIME      NULL COMMENT '更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uq_stock_realtime_code_date (code, snap_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci COMMENT='实时行情快照表';

CREATE TABLE IF NOT EXISTS index_day_cache (
    id          BIGINT        NOT NULL AUTO_INCREMENT COMMENT '记录ID',
    code        VARCHAR(12)   NOT NULL COMMENT 'Baostock代码，如sh.000300',
    pure_code   VARCHAR(6)    NOT NULL COMMENT '6位指数代码',
    trade_date  DATE          NOT NULL COMMENT '交易日期',
    open        DECIMAL(12,4) NULL COMMENT '开盘价',
    high        DECIMAL(12,4) NULL COMMENT '最高价',
    low         DECIMAL(12,4) NULL COMMENT '最低价',
    close       DECIMAL(12,4) NULL COMMENT '收盘价',
    volume      DECIMAL(20,2) NULL COMMENT '成交量',
    amount      DECIMAL(20,2) NULL COMMENT '成交额',
    update_time DATETIME      NULL COMMENT '更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uq_index_day_code_date (code, trade_date),
    KEY idx_index_day_pure_code (pure_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci COMMENT='指数日线缓存表';
