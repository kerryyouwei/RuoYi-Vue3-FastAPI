# -*- coding: utf-8 -*-
"""
数据补充脚本 - 使用Baostock下载股票日线数据存入MySQL（akshare 通道的备用方案）

为什么需要它：
  akshare 走东方财富 HTTP 接口，当前被东财风控拦截（对 python 的 TLS/UA
  特征间歇性断连 RemoteDisconnected）。Baostock 走自有 TCP 协议，不受影响。

用途：
  补充 trade_stock_daily 表中缺失的股票日线（前复权），重复运行安全。
  ETF（510300/159941）Baostock 不支持，需走 akshare 通道或已有数据。

运行：python 0-补数据-baostock入库.py
环境：pip install baostock pymysql python-dotenv
"""
import sys
import os

sys.path.insert(0, __file__.rsplit('\\', 1)[0] if '\\' in __file__ else '.')
from db_config import get_connection

if sys.platform == 'win32' and hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

import baostock as bs
import pandas as pd

# (baostock代码, 完整代码, 名称)
TARGETS = [
    ('sz.300750', '300750.SZ', '宁德时代'),
    ('sh.600519', '600519.SH', '贵州茅台'),
    ('sh.601318', '601318.SH', '中国平安'),
    ('sh.688981', '688981.SH', '中芯国际'),
]
DATA_START = '2023-01-01'
DATA_END = '2026-12-31'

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


def download(code, start, end):
    """下载前复权日线，返回 DataFrame 或 None"""
    rs = bs.query_history_k_data_plus(
        code,
        'date,open,high,low,close,volume,amount,turn',
        start_date=start, end_date=end,
        frequency='d', adjustflag='2',
    )
    if rs.error_code != '0':
        print(f'  Baostock查询失败: {rs.error_code} {rs.err_msg}')
        return None
    return rs.get_data()


def save_to_db(full_code, df):
    conn = get_connection()
    cursor = conn.cursor()
    rows = []
    for _, r in df.iterrows():
        vol = int(float(r['volume'])) if r['volume'] not in ('', None) else 0
        amount = float(r['amount']) if r['amount'] not in ('', None) else None
        turn = float(r['turn']) if r['turn'] not in ('', None) else None
        rows.append((
            full_code,
            pd.to_datetime(r['date']).strftime('%Y-%m-%d'),
            float(r['open']), float(r['high']), float(r['low']), float(r['close']),
            vol, amount, turn,
        ))
    cursor.executemany(INSERT_SQL, rows)
    conn.commit()
    cursor.close()
    conn.close()
    return len(rows)


def main():
    print('=' * 60)
    print('数据补充 (Baostock -> MySQL trade_stock_daily)')
    print('=' * 60)

    lg = bs.login()
    if lg.error_code != '0':
        print(f'Baostock登录失败: {lg.error_code} {lg.err_msg}')
        return
    try:
        for code, full_code, name in TARGETS:
            print(f'\n--- {name}({full_code}) ---')
            try:
                df = download(code, DATA_START, DATA_END)
            except Exception as e:
                print(f'  下载失败: {e}')
                continue
            if df is None or len(df) == 0:
                print('  下载失败: 无数据')
                continue
            # Baostock 返回含停牌日(volume/close为空或0)的行，过滤掉
            df['volume'] = pd.to_numeric(df['volume'], errors='coerce')
            df['close'] = pd.to_numeric(df['close'], errors='coerce')
            df = df[(df['volume'] > 0) & (df['close'] > 0)]
            print(f'  下载 {len(df)} 条, 范围 {df["date"].iloc[0]} ~ {df["date"].iloc[-1]}')
            count = save_to_db(full_code, df)
            print(f'  已写入 {count} 条')
    finally:
        bs.logout()

    print('\n数据库 trade_stock_daily 现状:')
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        'SELECT stock_code, COUNT(*) AS cnt, MIN(trade_date) AS mn, MAX(trade_date) AS mx '
        'FROM trade_stock_daily GROUP BY stock_code'
    )
    for r in cursor.fetchall():
        print(f'  {r[0]}: {r[1]} 条, {r[2]} ~ {r[3]}')
    cursor.close()
    conn.close()
    print('=' * 60)


if __name__ == '__main__':
    main()
