"""一次性迁移 QUANTAXIS Mongo 业务行情数据到 MySQL。

默认只迁移业务数据：stock_list、stock_day、index_day、stock_realtime。
QUANTAXIS 内部配置集合 usersetting 不迁移。脚本使用幂等 upsert，可重复执行。
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

# 允许在仓库根目录或 scripts/ 目录直接执行。
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from pymongo import MongoClient  # noqa: E402
from sqlalchemy import Table, create_engine, text  # noqa: E402
from sqlalchemy.dialects.mysql import insert as mysql_insert  # noqa: E402

from config.database import Base, DataBaseConfig, build_sync_sqlalchemy_database_url  # noqa: E402
from module_stock.entity.do import market_data_do  # noqa: E402,F401  # 导入实体确保表注册到Base.metadata

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

LOGGER = logging.getLogger('mongo_to_mysql')
BUSINESS_COLLECTIONS = ('stock_list', 'stock_day', 'index_day', 'stock_realtime')
UTC_NOW = lambda: datetime.now(timezone.utc)  # noqa: E731


def _clean_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _clean_text(value: Any) -> str:
    if value is None:
        return ''
    text_value = str(value).strip()
    return '' if text_value.lower() in {'', 'nan', 'none', 'nat'} else text_value


def _clean_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raw = _clean_text(value)
    if not raw:
        return None
    return date.fromisoformat(raw[:10])


def _parse_status(value: Any) -> str:
    raw = _clean_text(value)
    if raw in {'0', '0.0'}:
        return '0'
    return '1'


def normalize_stock_list(doc: dict[str, Any]) -> dict[str, Any]:
    code = _clean_text(doc.get('code'))
    name = _clean_text(doc.get('name')) or _clean_text(doc.get('code_name')) or _clean_text(doc.get('stock_name'))
    if not code or not name:
        raise ValueError('stock_list 缺少 code 或 name')
    sse = _clean_text(doc.get('sse')) or _clean_text(doc.get('market')) or _clean_text(doc.get('exchange'))
    return {
        'code': code,
        'name': name,
        'sse': sse.lower() or None,
        'ipo_date': _clean_date(doc.get('ipoDate') or doc.get('ipo_date')),
        'out_date': _clean_date(doc.get('outDate') or doc.get('out_date')),
        'status': _parse_status(doc.get('status')),
        'create_time': UTC_NOW(),
        'update_time': UTC_NOW(),
    }


def _normalize_daily(doc: dict[str, Any]) -> dict[str, Any]:
    code = _clean_text(doc.get('code'))
    trade_date = _clean_date(doc.get('date'))
    values = [_clean_float(doc.get(name)) for name in ('open', 'high', 'low', 'close')]
    volume = _clean_float(doc.get('vol') if doc.get('vol') is not None else doc.get('volume'))
    if not code or trade_date is None or any(value is None for value in values) or volume is None:
        raise ValueError('日线缺少 code/date/OHLC/volume')
    open_price, high, low, close = values
    return {
        'code': code,
        'date': trade_date,
        'open': open_price,
        'high': high,
        'low': low,
        'close': close,
        'vol': volume,
        'amount': _clean_float(doc.get('amount')),
        'date_stamp': _clean_float(doc.get('date_stamp')),
        'time_stamp': _clean_float(doc.get('time_stamp')),
        'create_time': UTC_NOW(),
        'update_time': UTC_NOW(),
    }


def normalize_stock_day(doc: dict[str, Any]) -> dict[str, Any]:
    return _normalize_daily(doc)


def normalize_index_day(doc: dict[str, Any]) -> dict[str, Any]:
    return _normalize_daily(doc)


def normalize_stock_realtime(doc: dict[str, Any]) -> dict[str, Any]:
    code = _clean_text(doc.get('code'))
    trade_date = _clean_date(doc.get('date'))
    price = _clean_float(doc.get('price'))
    if not code or trade_date is None or price is None:
        raise ValueError('实时快照缺少 code/date/price')
    return {
        'code': code,
        'date': trade_date,
        'price': price,
        'open': _clean_float(doc.get('open')),
        'high': _clean_float(doc.get('high')),
        'low': _clean_float(doc.get('low')),
        'pre_close': _clean_float(doc.get('pre_close')),
        'volume': _clean_float(doc.get('volume') if doc.get('volume') is not None else doc.get('vol')),
        'amount': _clean_float(doc.get('amount')),
        'quote_time': _clean_text(doc.get('update_time')) or None,
        'create_time': UTC_NOW(),
        'update_time': UTC_NOW(),
    }


NORMALIZERS = {
    'stock_list': normalize_stock_list,
    'stock_day': normalize_stock_day,
    'index_day': normalize_index_day,
    'stock_realtime': normalize_stock_realtime,
}


def mysql_table(name: str) -> Table:
    return Base.metadata.tables[name]


def _updatable_columns(table: Any, keys: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        column.name
        for column in table.columns
        if column.name not in {'id', 'create_time', *keys}
    )


def upsert_batch(engine: Engine, collection_name: str, rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    table = mysql_table(collection_name)
    keys = ('code',) if collection_name == 'stock_list' else ('code', 'date')
    stmt = mysql_insert(table).values(rows)
    stmt = stmt.on_duplicate_key_update(
        {
            column: stmt.inserted[column]
            for column in _updatable_columns(table, keys)
        }
    )
    with engine.begin() as conn:
        conn.execute(stmt)
        # MySQL rowcount returns 2 for every updated row; return logical input rows for idempotent reruns.
        return len(rows)


def migrate_collection(
    mongo_db: Any,
    engine: Engine,
    collection_name: str,
    batch_size: int,
    reject_log_path: str | None = None,
) -> tuple[int, int]:
    """迁移单个集合，返回读取数量和写入 upsert 行数。"""
    collection = mongo_db[collection_name]
    total = collection.estimated_document_count()
    LOGGER.info('开始迁移 %s，预估 %s 条', collection_name, total)
    read_count = 0
    write_count = 0
    rejected = 0
    reject_records: list[dict[str, Any]] = []

    batch: list[dict[str, Any]] = []
    for document in collection.find({}, {'_id': 0}).sort('code', 1):
        read_count += 1
        try:
            batch.append(NORMALIZERS[collection_name](document))
        except Exception as exc:
            rejected += 1
            LOGGER.warning('%s 第 %s 条文档无效，已跳过：%s', collection_name, read_count, exc)
            reject_records.append(
                {'collection': collection_name, 'row': read_count, 'error': str(exc), 'document': document}
            )
            continue

        if len(batch) >= batch_size:
            write_count += upsert_batch(engine, collection_name, batch)
            batch.clear()

        write_count += upsert_batch(engine, collection_name, batch)
        batch.clear()

    if reject_log_path and reject_records:
        with open(reject_log_path, 'a', encoding='utf-8') as reject_log:
            for record in reject_records:
                reject_log.write(json.dumps(record, ensure_ascii=False, default=str) + '\n')

    LOGGER.info(
        '%s 迁移完成：读取 %s，写入/upsert %s，跳过 %s',
        collection_name,
        read_count,
        write_count,
        rejected,
    )
    return read_count, write_count


def _table_count(engine: Engine, table_name: str) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(f'select count(*) from `{table_name}`')).scalar_one())


def _daily_summary(engine: Engine, table_name: str) -> dict[str, dict[str, int]]:
    query = text(
        f'select code, count(*) as row_count, min(date) as min_date, max(date) as max_date '
        f'from `{table_name}` group by code'
    )
    with engine.connect() as conn:
        return {
            str(row.code): {'rows': int(row.row_count), 'min': str(row.min_date), 'max': str(row.max_date)}
            for row in conn.execute(query)
        }


VERIFY_COLUMNS = {
    'stock_list': ('code', 'name', 'sse', 'ipo_date', 'out_date', 'status'),
    'stock_day': ('code', 'date', 'open', 'high', 'low', 'close', 'vol', 'amount'),
    'index_day': ('code', 'date', 'open', 'high', 'low', 'close', 'vol', 'amount'),
    'stock_realtime': ('code', 'date', 'price', 'open', 'high', 'low', 'pre_close', 'volume', 'amount'),
}
FLOAT_COLUMNS = {'open', 'high', 'low', 'close', 'vol', 'volume', 'amount', 'price', 'pre_close'}


def _compare_value(column: str, value: Any) -> Any:
    if value is None:
        return None
    if column in FLOAT_COLUMNS:
        return round(float(value), 6)
    if column in {'date', 'ipo_date', 'out_date'}:
        return str(value)[:10]
    return str(value)


def _verify_table_rows(mongo_db: Any, engine: Engine, table_name: str) -> bool:
    columns = VERIFY_COLUMNS[table_name]
    order = 'date' if 'date' in columns else 'id'
    select_sql = text(f"select {','.join(columns)} from `{table_name}` order by code, {order}")
    with engine.connect() as conn:
        mysql_rows = [
            tuple(_compare_value(column, value) for column, value in zip(columns, row, strict=True))
            for row in conn.execute(select_sql)
        ]

    mongo_rows = []
    for document in mongo_db[table_name].find({}, {'_id': 0}).sort('code', 1):
        try:
            normalized = NORMALIZERS[table_name](document)
        except Exception as exc:
            LOGGER.warning('校验跳过无效 %s 文档：%s', table_name, exc)
            continue
        mongo_rows.append(
            tuple(_compare_value(column, normalized.get(column)) for column in columns)
        )

    if mongo_rows != mysql_rows:
        mismatch = next(
            (
                (index, left, right)
                for index, (left, right) in enumerate(zip(mongo_rows, mysql_rows, strict=False))
                if left != right
            ),
            None,
        )
        LOGGER.error(
            '%s 行级校验不一致：Mongo=%s MySQL=%s 首个差异=%s',
            table_name,
            len(mongo_rows),
            len(mysql_rows),
            mismatch,
        )
        return False
    LOGGER.info('校验 %s 行级核心字段：%s条 通过', table_name, len(mongo_rows))
    return True


def verify_migration(mongo_db: Any, engine: Engine) -> bool:
    """校验数量和每个日线代码的区间摘要。"""
    passed = True
    for table_name in BUSINESS_COLLECTIONS:
        mongo_count = mongo_db[table_name].count_documents({})
        mysql_count = _table_count(engine, table_name)
        ok = mongo_count == mysql_count
        passed = passed and ok
        LOGGER.info('校验 %s：Mongo=%s MySQL=%s：%s', table_name, mongo_count, mysql_count, '通过' if ok else '不一致')

    for table_name in ('stock_day', 'index_day'):
        summaries = _daily_summary(engine, table_name)
        LOGGER.info('%s 代码区间数：%s', table_name, len(summaries))
        for code, summary in sorted(summaries.items()):
            LOGGER.debug('%s %s：%s', table_name, code, summary)

    for table_name in BUSINESS_COLLECTIONS:
        passed = _verify_table_rows(mongo_db, engine, table_name) and passed
    return passed


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mongo-uri', default='mongodb://127.0.0.1:27017', help='Mongo连接URI')
    parser.add_argument('--mongo-db', default='quantaxis', help='Mongo数据库名')
    parser.add_argument('--batch-size', type=int, default=500, help='每批写入MySQL的行数')
    parser.add_argument('--dry-run', action='store_true', help='只读取并校验Mongo数据，不写入MySQL')
    parser.add_argument('--verify', action='store_true', help='迁移后校验数量与代码区间')
    parser.add_argument('--verify-only', action='store_true', help='只校验已迁移数据，不再写入MySQL')
    parser.add_argument('--reject-log', default=None, help='无效文档JSONL日志路径')
    parser.add_argument('--verbose', action='store_true', help='输出DEBUG日志')
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format='%(asctime)s %(levelname)s %(message)s',
    )

    mongo_client = MongoClient(args.mongo_uri, serverSelectionTimeoutMS=5000)
    mongo_client.admin.command('ping')
    mongo_db = mongo_client[args.mongo_db]

    if args.verify_only:
        migration_engine: Engine = create_engine(build_sync_sqlalchemy_database_url(DataBaseConfig), future=True)
        return 0 if verify_migration(mongo_db, migration_engine) else 2

    if args.dry_run:
        for collection_name in BUSINESS_COLLECTIONS:
            count = mongo_db[collection_name].estimated_document_count()
            sample = mongo_db[collection_name].find_one({}, {'_id': 0})
            if sample is not None:
                try:
                    NORMALIZERS[collection_name](sample)
                    valid_sample = '样例字段可解析'
                except Exception as exc:
                    valid_sample = f'样例解析失败：{exc}'
            else:
                valid_sample = '集合为空'
            LOGGER.info('dry-run %s：%s条，%s', collection_name, count, valid_sample)
        return 0

    migration_engine: Engine = create_engine(build_sync_sqlalchemy_database_url(DataBaseConfig), future=True)
    Base.metadata.create_all(
        bind=migration_engine,
        tables=[mysql_table(name) for name in BUSINESS_COLLECTIONS],
    )

    totals: dict[str, tuple[int, int]] = {}
    for collection_name in BUSINESS_COLLECTIONS:
        totals[collection_name] = migrate_collection(
            mongo_db,
            migration_engine,
            collection_name,
            args.batch_size,
            args.reject_log,
        )

    LOGGER.info('迁移汇总：%s', totals)
    if args.verify:
        return 0 if verify_migration(mongo_db, migration_engine) else 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
