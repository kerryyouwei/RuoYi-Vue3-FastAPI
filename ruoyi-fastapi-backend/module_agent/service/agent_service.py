import asyncio
import importlib.util
import json
import os
import sys
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from utils.log_util import logger

# week09 nanobot 案例根目录（agent.py、config.json、skills、memory、sessions 均在原位置使用）
BACKEND_ROOT = Path(__file__).resolve().parents[2]
WEEK09_ROOT = BACKEND_ROOT / 'ai_stock_case' / 'week09'
NANOBOT_ROOT = WEEK09_ROOT / 'nanobot-main'

# 智能体分类 → 案例根目录映射。新增分类时在此登记目录即可，
# 该目录下每个智能体一个子目录，子目录内需有 agent.py（提供 build_bot()）与 config.json。
CATEGORIES: dict[str, Path] = {
    'CASE-nanobot': WEEK09_ROOT / 'CASE-nanobot使用',
    'CASE-DeepAgents': WEEK09_ROOT / 'CASE-DeepAgents',
}

TOOL_RESULT_MAX_LENGTH = 300
TOOL_DETAIL_MAX_LENGTH = 160
SQL_MAX_LENGTH = 4000

# 智能体清单：category 对应 CATEGORIES 的键，dir 为该分类目录下的子目录名
AGENT_DEFS: list[dict[str, Any]] = [
    {
        'key': 'content-builder',
        'name': '内容创作助手',
        'category': 'CASE-nanobot',
        'dir': 'content-builder',
        'desc': '基于 nanobot Skills 渐进式加载 + 联网搜索 + 文件工具，撰写科技博客、公众号文章等内容',
        'example': 'Write a short blog post (under 200 words) about AI agents',
    },
    {
        'key': 'deep-research',
        'name': '深度研究员',
        'category': 'CASE-nanobot',
        'dir': 'deep-research',
        'desc': '规划-搜索-反思-综合四步研究法，联网深度调研并输出带引用来源的研究报告',
        'example': 'List 2 trends in AI agents in one paragraph',
    },
    {
        'key': 'text-to-sql',
        'name': 'SQL查询助手',
        'category': 'CASE-nanobot',
        'dir': 'text-to-sql',
        'desc': '基于 Chinook 示例数据库，用自然语言生成并执行只读 SQL 查询，自动探索表结构',
        'example': 'How many customers are from Canada?',
    },
    {
        'key': 'text-to-sql-mysql',
        'name': 'MySQL查询助手',
        'category': 'CASE-nanobot',
        'dir': 'text-to-sql-mysql',
        'desc': '连接真实 MySQL 数据库（配置见该目录 .env），用自然语言执行只读 SQL（SELECT/SHOW/DESCRIBE/EXPLAIN 白名单）',
        'example': '数据库里有多少张表？分别是什么？',
        'needs_db_cfg': True,
    },
    {
        'key': 'weekly-report',
        'name': '周报生成助手',
        'category': 'CASE-DeepAgents',
        'dir': 'weekly-report',
        'desc': '根据本周工作要点生成结构化周报（本周进展/数据亮点/下周计划/风险），输出 Markdown',
        'example': '根据以下要点生成本周周报：完成智能体菜单集成；修复SQL工具阻塞事件循环问题；新增MySQL查询助手',
    },
    {
        'key': 'idea-brainstorm',
        'name': '创意脑暴助手',
        'category': 'CASE-DeepAgents',
        'dir': 'idea-brainstorm',
        'desc': '围绕给定主题快速产出多样化创意清单，并按可行性与影响力给出优先级建议',
        'example': '围绕"AI 提升股票研究效率"脑暴 10 个创意点子',
    },
]


def _sse(event: str, payload: dict) -> str:
    """构造 SSE 事件帧。"""
    return f'event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n'


def _parse_sql_table(text: str) -> dict | None:
    """
    将 query_db 工具的文本结果解析为表格结构。

    工具输出格式：首行列名用 ' | ' 连接，第二行为分隔线，其后为数据行；
    末尾可能带 '... (N total rows, showing first 50)' 截断说明。
    解析失败（非表格/报错文本）时返回 None。
    """
    if not text or text.startswith('SQL Error:') or text.startswith('Error:'):
        return None
    lines = [line for line in text.strip().split('\n') if line.strip()]
    note = ''
    if lines and lines[-1].startswith('...'):
        note = lines[-1]
        lines = lines[:-1]
    if len(lines) < 2:
        return None
    sep = lines[1].strip()
    if not sep or not set(sep) <= {'-'}:
        return None
    columns = [c.strip() for c in lines[0].split(' | ')]
    if not columns:
        return None
    rows = []
    for line in lines[2:]:
        values = [v.strip() for v in line.split(' | ')]
        values = (values + [''] * len(columns))[:len(columns)]
        rows.append(values)
    if not rows:
        return None
    return {'columns': columns, 'rows': rows, 'note': note}


def _find_agent_def(agent_key: str) -> dict[str, str] | None:
    for agent_def in AGENT_DEFS:
        if agent_def['key'] == agent_key:
            return agent_def
    return None


class _StreamBridgeHook:
    """
    将 nanobot AgentHook 事件桥接为 SSE 事件的钩子。

    nanobot 依赖 loguru 等第三方库，为避免影响后端启动，在首次构建时才导入。
    """

    def __init__(self, emit: Any) -> None:
        self._emit = emit

    def build(self) -> Any:
        from nanobot.agent.hook import AgentHook

        outer = self

        class _InnerHook(AgentHook):
            def wants_streaming(self) -> bool:
                return True

            async def on_stream(self, context: Any, delta: str) -> None:
                if delta:
                    outer._emit('delta', {'text': delta})

            async def before_execute_tools(self, context: Any) -> None:
                for tool_call in context.tool_calls:
                    name = tool_call.name
                    arguments = tool_call.arguments
                    sql_text = ''
                    if isinstance(arguments, dict):
                        sql_text = str(arguments.get('sql') or '')
                    if name == 'query_db' and sql_text:
                        # SQL 工具：完整输出 SQL（专用事件供前端展示，过程列表只提示）
                        if len(sql_text) > SQL_MAX_LENGTH:
                            sql_text = sql_text[:SQL_MAX_LENGTH] + '...'
                        outer._emit('progress', {'tool': name, 'detail': '执行 SQL 查询', 'isSql': True})
                        outer._emit('sql', {'sql': sql_text})
                    else:
                        detail = str(arguments)[:TOOL_DETAIL_MAX_LENGTH]
                        outer._emit('progress', {'tool': name, 'detail': detail, 'isSql': False})

            async def after_iteration(self, context: Any) -> None:
                tool_calls = context.tool_calls or []
                tool_results = context.tool_results or []
                for idx, tool_result in enumerate(tool_results):
                    text = str(tool_result)
                    # SQL 工具的结果解析为表格结构，供前端渲染统计表格
                    if idx < len(tool_calls) and tool_calls[idx].name == 'query_db':
                        table = _parse_sql_table(text)
                        if table:
                            outer._emit('table', table)
                    if len(text) > TOOL_RESULT_MAX_LENGTH:
                        text = text[:TOOL_RESULT_MAX_LENGTH] + '...'
                    if text:
                        outer._emit('tool_result', {'content': text})

        return _InnerHook()


class AgentService:
    """
    CASE-nanobot 智能体服务

    懒加载 week09/CASE-nanobot使用 下的 3 个 nanobot 智能体（content-builder / deep-research / text-to-sql），
    复用各目录 agent.py 的 build_bot() 构建 Nanobot 实例，以 sessionKey 维持多轮会话，
    通过 AgentHook + asyncio.Queue 桥接为 SSE 事件流输出。
    """

    _bots: dict[str, Any] = {}
    _init_lock = asyncio.Lock()
    _agent_locks: dict[str, asyncio.Lock] = {}
    _active_sessions: set[str] = set()

    # ------------------------------------------------------------------
    # Bot 懒加载（复用各案例目录 agent.py 的 build_bot，保持独立 workspace）
    # ------------------------------------------------------------------
    @classmethod
    def _load_bot_sync(cls, agent_def: dict[str, Any]) -> Any:
        if NANOBOT_ROOT not in sys.path:
            sys.path.insert(0, str(NANOBOT_ROOT))

        if not os.environ.get('DASHSCOPE_API_KEY'):
            raise RuntimeError('未配置 DASHSCOPE_API_KEY，请在后端 .env.dev 或系统环境变量中配置后重启服务')

        category_root = CATEGORIES.get(agent_def.get('category', ''))
        if category_root is None:
            raise RuntimeError(f'未登记的智能体分类: {agent_def.get("category")}，请先在 CATEGORIES 中登记目录')

        agent_entry = category_root / agent_def['dir'] / 'agent.py'
        if not agent_entry.exists():
            raise RuntimeError(f'未找到智能体入口文件: {agent_entry}')

        module_name = f'nanobot_case_agent_{agent_def["key"].replace("-", "_")}'
        spec = importlib.util.spec_from_file_location(module_name, agent_entry)
        if spec is None or spec.loader is None:
            raise RuntimeError(f'无法加载智能体模块: {agent_entry}')
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)

        if not hasattr(module, 'build_bot'):
            raise RuntimeError(f'{agent_entry} 未提供 build_bot() 方法')

        # 部分智能体（如 text-to-sql-mysql）的 build_bot 需要 db_cfg 参数
        if agent_def.get('needs_db_cfg'):
            if not hasattr(module, 'get_db_config'):
                raise RuntimeError(f'{agent_entry} 未提供 get_db_config() 方法')
            try:
                db_cfg = module.get_db_config()
            except SystemExit:
                raise RuntimeError(
                    f'{agent_def["dir"]} 缺少 MySQL 连接配置，请在该目录 .env 中配置 '
                    'MYSQL_HOST/MYSQL_USER/MYSQL_PASSWORD/MYSQL_DATABASE'
                )
            bot = module.build_bot(db_cfg)
        else:
            bot = module.build_bot()
        logger.info(f'智能体 {agent_def["key"]} 加载完成')
        return bot

    @classmethod
    async def _get_bot(cls, agent_def: dict[str, str]) -> Any:
        agent_key = agent_def['key']
        async with cls._init_lock:
            if agent_key not in cls._bots:
                loop = asyncio.get_running_loop()
                cls._bots[agent_key] = await loop.run_in_executor(None, cls._load_bot_sync, agent_def)
            return cls._bots[agent_key]

    @classmethod
    def _get_agent_lock(cls, agent_key: str) -> asyncio.Lock:
        if agent_key not in cls._agent_locks:
            cls._agent_locks[agent_key] = asyncio.Lock()
        return cls._agent_locks[agent_key]

    # ------------------------------------------------------------------
    # 流式对话
    # ------------------------------------------------------------------
    @classmethod
    async def chat(cls, agent_key: str, session_id: str, message: str) -> AsyncGenerator[str, None]:
        """
        流式对话：SSE 事件类型为 progress(工具调用) / tool_result(工具结果摘要) / delta(文本增量) / done / error。
        """
        agent_def = _find_agent_def(agent_key)
        if agent_def is None:
            yield _sse('error', {'message': f'未知的智能体: {agent_key}'})
            return

        active_key = f'{agent_key}:{session_id}'
        if active_key in cls._active_sessions:
            yield _sse('error', {'message': '当前会话正在生成回复，请等待完成或先停止后再提问'})
            return

        agent_lock = cls._get_agent_lock(agent_key)
        if agent_lock.locked():
            yield _sse('error', {'message': f'智能体 [{agent_def["name"]}] 正在执行其他任务，请稍后再试'})
            return

        cls._active_sessions.add(active_key)
        queue: asyncio.Queue = asyncio.Queue()
        run_task = None
        try:
            async with agent_lock:
                try:
                    bot = await cls._get_bot(agent_def)
                except Exception as exc:
                    logger.error(f'智能体 {agent_key} 初始化失败: {exc}')
                    yield _sse('error', {'message': f'智能体初始化失败: {exc}'})
                    return

                def _emit(event: str, payload: dict) -> None:
                    queue.put_nowait((event, payload))

                hook = _StreamBridgeHook(_emit).build()
                session_key = f'web:{agent_key}:{session_id}'

                async def _runner() -> None:
                    try:
                        result = await bot.run(message, session_key=session_key, hooks=[hook])
                        _emit('done', {'content': (result.content if result else '') or ''})
                    except asyncio.CancelledError:
                        _emit('error', {'message': '已停止生成'})
                    except Exception as exc:
                        logger.error(f'智能体 {agent_key} 执行失败: {exc}')
                        _emit('error', {'message': f'{type(exc).__name__}: {exc}'})

                run_task = asyncio.create_task(_runner())
                while True:
                    event, payload = await queue.get()
                    yield _sse(event, payload)
                    if event in ('done', 'error'):
                        break
        finally:
            if run_task is not None and not run_task.done():
                run_task.cancel()
                try:
                    await run_task
                except (asyncio.CancelledError, Exception):
                    pass
            cls._active_sessions.discard(active_key)

    # ------------------------------------------------------------------
    # 分类与状态查询
    # ------------------------------------------------------------------
    @classmethod
    def get_category_list(cls) -> dict:
        """返回智能体分类清单与运行状态（按分类分组）。"""
        grouped: dict[str, list] = {name: [] for name in CATEGORIES}
        for agent_def in AGENT_DEFS:
            category = agent_def.get('category')
            if category not in grouped:
                grouped[category] = []
            category_root = CATEGORIES.get(category)
            grouped[category].append(
                {
                    'key': agent_def['key'],
                    'name': agent_def['name'],
                    'description': agent_def['desc'],
                    'example': agent_def['example'],
                    'model': 'qwen-plus',
                    'ready': agent_def['key'] in cls._bots,
                    'busy': cls._get_agent_lock(agent_def['key']).locked(),
                    'caseDir': str(category_root / agent_def['dir']) if category_root else '',
                }
            )
        return {
            'apiKeyConfigured': bool(os.environ.get('DASHSCOPE_API_KEY')),
            'categories': [{'key': key, 'name': key, 'agents': agents} for key, agents in grouped.items()],
        }
