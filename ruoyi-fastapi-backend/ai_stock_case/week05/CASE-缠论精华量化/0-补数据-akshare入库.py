# -*- coding: utf-8 -*-
"""
数据补充脚本 - 使用AkShare下载ETF/股票日线数据存入MySQL

用途：
  补充 CASE-海龟交易法则 所需标的的日K线数据到 trade_stock_daily 表
  （默认补 510300.SH 沪深300ETF 和 159941.SZ 纳指ETF，与已有 600519.SH 对齐）

说明：
  - 使用 ak.fund_etf_hist_em（东方财富接口），前复权，无需Token
  - ON DUPLICATE KEY UPDATE，重复运行安全（增量更新）
  - 与第二周 1-行情数据采集.py (MiniQMT版) 写入同一张表、同一格式

运行：python 0-补数据-akshare入库.py
环境：pip install akshare pymysql python-dotenv
"""
import sys
import os

# 绕过代理直连东财接口。注意：requests 的 NO_PROXY 只支持域名后缀匹配，
# 不支持 curl 的 '*' 通配符，必须写真实域名才能真正绕过系统代理。
os.environ['NO_PROXY'] = 'eastmoney.com,push2his.eastmoney.com,fund.eastmoney.com'
os.environ['no_proxy'] = os.environ['NO_PROXY']

# 东财接口对 python-requests 默认 UA 风控（RemoteDisconnected 直接断连），
# 必须在 akshare 发起任何请求前，把 requests 默认 UA 补丁为浏览器 UA。
import requests.utils

requests.utils.default_user_agent = (
    lambda: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
            '(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
)

import akshare as ak
import pandas as pd

sys.path.insert(0, __file__.rsplit('\\', 1)[0] if '\\' in __file__ else '.')
from db_config import get_connection

if sys.platform == 'win32' and hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

# ============================================================
# 配置
# ============================================================
TARGETS = [
    # (akshare代码, 完整代码, 名称, 接口)
    ('510300', '510300.SH', '沪深300ETF', 'etf'),
    ('159941', '159941.SZ', '纳指ETF', 'etf'),
    ('601318', '601318.SH', '中国平安', 'stock'),
    ('600519', '600519.SH', '贵州茅台', 'stock'),
    ('300750', '300750.SZ', '宁德时代', 'stock'),
    ('688981', '688981.SH', '中芯国际', 'stock')
]
DATA_START = '20220101'
DATA_END = '20261231'

INSERT_SQL = """
    INSERT INTO trade_stock_daily
    (stock_code, trade_date, open_price, high_price, low_price, close_price, volume, amount, turnover_rate)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
    ON DUPLICATE KEY UPDATE
    open_price=VALUES(open_price), high_price=VALUES(high_price),
    low_price=VALUES(low_price), close_price=VALUES(close_price),
    volume=VALUES(volume), amount=VALUES(amount),
    turnover_rate=VALUES(turnover_rate)
"""


def download_hist(symbol, start, end, api):
    """下载前复权日线数据, 返回 DataFrame"""
    if api == 'etf':
        return ak.fund_etf_hist_em(symbol=symbol, period='daily',
                                   start_date=start, end_date=end, adjust='qfq')
    return ak.stock_zh_a_hist(symbol=symbol, period='daily',
                              start_date=start, end_date=end, adjust='qfq')


def save_to_db(full_code, df):
    """写入MySQL trade_stock_daily"""
    conn = get_connection()
    cursor = conn.cursor()
    rows = []
    for _, r in df.iterrows():
        rows.append((
            full_code,
            pd.to_datetime(r['日期']).strftime('%Y-%m-%d'),
            float(r['开盘']), float(r['最高']), float(r['最低']), float(r['收盘']),
            int(r['成交量']), float(r['成交额']),
            float(r['换手率']) if pd.notna(r.get('换手率')) else None,
        ))
    cursor.executemany(INSERT_SQL, rows)
    conn.commit()
    cursor.close()
    conn.close()
    return len(rows)


def main():
    print("=" * 60)
    print("数据补充 (AkShare -> MySQL trade_stock_daily)")
    print("=" * 60)

    for symbol, full_code, name, api in TARGETS:
        print(f"\n--- {name}({full_code}) ---")
        try:
            df = download_hist(symbol, DATA_START, DATA_END, api)
        except Exception as e:
            print(f"  下载失败: {e}")
            continue
        if df is None or len(df) == 0:
            print("  下载失败: 无数据")
            continue
        print(f"  下载 {len(df)} 条, 范围 {df['日期'].iloc[0]} ~ {df['日期'].iloc[-1]}")
        count = save_to_db(full_code, df)
        print(f"  已写入 {count} 条")

    print("\n数据库 trade_stock_daily 现状:")
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT stock_code, COUNT(*) AS cnt, MIN(trade_date) AS mn, MAX(trade_date) AS mx "
        "FROM trade_stock_daily GROUP BY stock_code"
    )
    for r in cursor.fetchall():
        print(f"  {r[0]}: {r[1]} 条, {r[2]} ~ {r[3]}")
    cursor.close()
    conn.close()
    print("=" * 60)


if __name__ == '__main__':
    main()
