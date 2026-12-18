#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Text-to-SQL Agent (MySQL) -- nanobot 版

基于 text-to-sql (SQLite/Chinook) 版本改造，数据源换成 MySQL。
连接配置从本目录 .env 读取（MYSQL_HOST/PORT/USER/PASSWORD/DATABASE），
使用 PyMySQL 执行只读 SQL。

运行: python agent.py "数据库里有多少张表？"
"""

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

if sys.platform == "win32":
    os.environ.setdefault("PYTHONUTF8", "1")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

WORKSPACE = Path(__file__).resolve().parent
NANOBOT_ROOT = WORKSPACE.parent.parent / "nanobot-main"
if str(NANOBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(NANOBOT_ROOT))

# 从本目录 .env 加载环境变量（不覆盖已有进程环境变量）
from dotenv import load_dotenv

load_dotenv(WORKSPACE / ".env")

import pymysql

from nanobot.agent.hook import AgentHook, AgentHookContext
from nanobot.agent.loop import AgentLoop
from nanobot.agent.tools.base import Tool
from nanobot.bus.queue import MessageBus
from nanobot.config.loader import load_config
from nanobot.nanobot import Nanobot, _make_provider

# 只读白名单：仅允许这些语句开头
READONLY_PREFIXES = ("SELECT", "SHOW", "DESCRIBE", "DESC", "EXPLAIN")


class MysqlQueryTool(Tool):
    """SQL 查询工具 -- 在 MySQL 数据库上执行只读 SQL"""

    def __init__(self, host: str, port: int, user: str, password: str, database: str):
        self._conn_kwargs = dict(
            host=host,
            port=port,
            user=user,
            password=password,
            database=database,
            charset="utf8mb4",
            connect_timeout=10,
            read_timeout=30,
            write_timeout=10,
        )

    @property
    def name(self) -> str:
        return "query_db"

    @property
    def description(self) -> str:
        return (
            "Execute a read-only SQL query against the MySQL database. "
            "Returns query results as formatted text. "
            "Only SELECT / SHOW / DESCRIBE / EXPLAIN statements are allowed. "
            "Always use LIMIT for large tables."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "sql": {
                    "type": "string",
                    "description": "The SQL query to execute (read-only)"
                }
            },
            "required": ["sql"]
        }

    @property
    def read_only(self) -> bool:
        return True

    async def execute(self, **kwargs: Any) -> str:
        sql = kwargs.get("sql", "").strip()
        if not sql:
            return "Error: empty SQL query"
        # 去掉注释后检查语句类型
        stripped = sql.lstrip()
        while stripped.startswith("--"):
            stripped = stripped.split("\n", 1)[1].lstrip() if "\n" in stripped else ""
        if not stripped or not stripped.upper().startswith(READONLY_PREFIXES):
            allowed = ", ".join(READONLY_PREFIXES)
            return f"Error: only read-only statements ({allowed}) are allowed"

        # pymysql 为同步阻塞调用，放入线程池执行，避免卡住后端事件循环
        return await asyncio.to_thread(self._run_query, sql)

    def _run_query(self, sql: str) -> str:
        try:
            conn = pymysql.connect(**self._conn_kwargs)
            try:
                with conn.cursor() as cursor:
                    cursor.execute(sql)
                    columns = [desc[0] for desc in cursor.description] if cursor.description else []
                    rows = cursor.fetchall()
            finally:
                conn.close()

            if not rows:
                return "Query returned 0 rows."

            lines = [" | ".join(str(c) for c in columns)]
            lines.append("-" * len(lines[0]))
            for row in rows[:50]:
                lines.append(" | ".join(str(v) for v in row))
            if len(rows) > 50:
                lines.append(f"... ({len(rows)} total rows, showing first 50)")

            return "\n".join(lines)
        except Exception as e:
            return f"SQL Error: {e}"


def _extract_sql(arguments: Any) -> str:
    """从工具调用参数中提取 SQL 语句"""
    if isinstance(arguments, dict):
        return str(arguments.get("sql", ""))
    if isinstance(arguments, str):
        try:
            data = json.loads(arguments)
            if isinstance(data, dict):
                return str(data.get("sql", ""))
        except (json.JSONDecodeError, ValueError):
            pass
    return ""


class PrintHook(AgentHook):
    """打印每轮工具调用的完整 SQL，并记录全部已执行 SQL"""

    def __init__(self):
        self.executed_sqls: list[str] = []

    async def before_execute_tools(self, ctx: AgentHookContext) -> None:
        for tc in ctx.tool_calls:
            sql = _extract_sql(tc.arguments)
            if tc.name == "query_db" and sql:
                self.executed_sqls.append(sql)
                print(f"  >> query_db [{len(self.executed_sqls)}] SQL:")
                for line in sql.splitlines():
                    print(f"      {line}")
            else:
                print(f"  >> {tc.name}: {str(tc.arguments)[:200]}")


def get_db_config() -> dict:
    """从环境变量读取 MySQL 连接配置"""
    required = {
        "host": os.environ.get("MYSQL_HOST", ""),
        "user": os.environ.get("MYSQL_USER", ""),
        "password": os.environ.get("MYSQL_PASSWORD", ""),
        "database": os.environ.get("MYSQL_DATABASE", ""),
    }
    missing = [k for k, v in required.items() if not v]
    if missing:
        print(f"[Error] 缺少 MySQL 配置项: {', '.join(missing)}")
        print("请在 .env 文件中配置 MYSQL_HOST/MYSQL_USER/MYSQL_PASSWORD/MYSQL_DATABASE")
        sys.exit(1)

    try:
        required["port"] = int(os.environ.get("MYSQL_PORT", "3306"))
    except ValueError:
        print("[Error] MYSQL_PORT 必须是整数")
        sys.exit(1)

    return required


def test_connection(db_cfg: dict):
    """启动时测试连接，打印版本和表数量"""
    try:
        conn = pymysql.connect(**MysqlQueryTool(**db_cfg)._conn_kwargs)
        try:
            with conn.cursor() as cursor:
                cursor.execute("SELECT VERSION()")
                version = cursor.fetchone()[0]
                cursor.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = %s",
                               (db_cfg["database"],))
                table_count = cursor.fetchone()[0]
            print(f"MySQL 连接成功: {db_cfg['host']}:{db_cfg['port']}/{db_cfg['database']} "
                  f"(版本 {version}, {table_count} 张表)")
        finally:
            conn.close()
    except Exception as e:
        print(f"[Error] MySQL 连接失败: {e}")
        print("请检查 .env 中的连接配置和网络连通性")
        sys.exit(1)


def build_bot(db_cfg: dict) -> Nanobot:
    dashscope_key = os.environ.get("DASHSCOPE_API_KEY", "")
    if not dashscope_key:
        print("[Error] DASHSCOPE_API_KEY not set")
        print("请在 .env 或环境变量中设置 DASHSCOPE_API_KEY")
        sys.exit(1)

    config = load_config(WORKSPACE / "config.json")
    config.providers.dashscope.api_key = dashscope_key
    config.agents.defaults.workspace = str(WORKSPACE)

    provider = _make_provider(config)
    defaults = config.agents.defaults

    loop = AgentLoop(
        bus=MessageBus(),
        provider=provider,
        workspace=WORKSPACE,
        model=defaults.model,
        max_iterations=defaults.max_tool_iterations,
        context_window_tokens=defaults.context_window_tokens,
        max_tool_result_chars=defaults.max_tool_result_chars,
        web_config=config.tools.web,
        exec_config=config.tools.exec,
        restrict_to_workspace=False,
        timezone=defaults.timezone,
    )

    # 注册自定义 MySQL 查询工具
    loop.tools.register(MysqlQueryTool(
        host=db_cfg["host"], port=db_cfg["port"],
        user=db_cfg["user"], password=db_cfg["password"],
        database=db_cfg["database"],
    ))

    return Nanobot(loop)


async def main():
    question = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else "数据库里有多少张表？分别是什么？"

    db_cfg = get_db_config()
    test_connection(db_cfg)

    print(f"\nText-to-SQL Agent (MySQL)")
    print(f"Question: {question}\n")

    bot = build_bot(db_cfg)
    hook = PrintHook()
    result = await bot.run(question, session_key="sql-mysql:run", hooks=[hook])

    print(f"\n{'='*60}")
    print(f"Answer: {result.content}")
    if hook.executed_sqls:
        print(f"\n{'-'*60}")
        print("本次执行的全部 SQL（最后一条为最终统计查询）:")
        for i, sql in enumerate(hook.executed_sqls, 1):
            print(f"\n[{i}]")
            print(sql)
    print(f"{'='*60}")


if __name__ == "__main__":
    asyncio.run(main())
