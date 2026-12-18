import asyncio
import importlib.util
import json
import os
import sys
import threading
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from utils.log_util import logger

# CASE-智能研报生成 目录（agent.py 与 data/vector_store、skills 均在原位置使用）
CASE_ROOT = (
    Path(__file__).resolve().parents[2]
    / 'ai_stock_case'
    / 'week08'
    / 'CASE-智能研报生成'
)
AGENT_ENTRY = CASE_ROOT / 'agent.py'
AGENT_MODULE_NAME = 'charles_ai_report_agent'

TOOL_RESULT_MAX_LENGTH = 300
TOOL_DETAIL_MAX_LENGTH = 200


def _extract_message_text(content: Any) -> str:
    """提取 LLM 消息文本内容，兼容 str 与 chunk 列表两种形态。"""
    if content is None:
        return ''
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get('text') or item.get('content') or ''
                if text:
                    parts.append(str(text))
        return ''.join(parts)
    return str(content)


def _sse(event: str, payload: dict) -> str:
    """构造 SSE 事件帧。"""
    return f'event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n'


def _handle_stream_message(msg: Any, emit: Any) -> str:
    """处理单条流式消息：转发工具进度/结果与AI文本增量，返回文本增量。"""
    if hasattr(msg, 'tool_calls') and msg.tool_calls:
        for tool_call in msg.tool_calls:
            name = str(tool_call.get('name') or '')
            args = tool_call.get('args') or {}
            if name == 'execute':
                detail = args.get('command', '')
            elif name == 'read_file':
                detail = args.get('path') or args.get('file_path') or ''
            else:
                detail = str(args)[:160]
            emit('progress', {'tool': name, 'detail': str(detail)[:TOOL_DETAIL_MAX_LENGTH]})
        return ''

    msg_type = getattr(msg, 'type', '')
    if msg_type == 'tool':
        content = _extract_message_text(getattr(msg, 'content', ''))
        if len(content) > TOOL_RESULT_MAX_LENGTH:
            content = content[:TOOL_RESULT_MAX_LENGTH] + '...'
        if content:
            emit('tool_result', {'content': content})
        return ''

    if msg_type == 'ai' and not (hasattr(msg, 'tool_calls') and msg.tool_calls):
        return _extract_message_text(getattr(msg, 'content', ''))

    return ''


class AiReportService:
    """
    智能研报生成服务

    封装 week08 CASE 目录的 Charles 投研 Agent（DeepAgents + 六工具 + 五步法研报提示词），
    以 sessionId 作为 thread_id 维持多轮会话，通过线程池运行阻塞流，
    经 asyncio.Queue 桥接为 SSE 事件流输出。
    """

    _agent: Any = None
    _init_lock = asyncio.Lock()
    _agent_lock = threading.Lock()
    _active_sessions: set[str] = set()

    # ------------------------------------------------------------------
    # Agent 懒加载（首次调用时在执行器线程中完成，避免阻塞事件循环）
    # ------------------------------------------------------------------
    @classmethod
    def _get_agent_sync(cls) -> Any:
        with cls._agent_lock:
            if cls._agent is None:
                if not AGENT_ENTRY.exists():
                    raise RuntimeError(f'未找到智能研报 Agent 入口文件: {AGENT_ENTRY}')
                logger.info(f'开始加载智能研报 Agent: {AGENT_ENTRY}')
                spec = importlib.util.spec_from_file_location(AGENT_MODULE_NAME, AGENT_ENTRY)
                module = importlib.util.module_from_spec(spec)
                sys.modules[AGENT_MODULE_NAME] = module
                spec.loader.exec_module(module)
                cls._agent = module.create_charles_agent()
                logger.info('智能研报 Agent 加载完成')
            return cls._agent

    @classmethod
    async def _get_agent(cls) -> Any:
        async with cls._init_lock:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(None, cls._get_agent_sync)

    # ------------------------------------------------------------------
    # 流式执行（在线程池中运行阻塞 agent.stream，事件推入 asyncio.Queue）
    # ------------------------------------------------------------------
    @classmethod
    def _stream_worker(cls, agent: Any, question: str, thread_id: str, loop: Any, queue: asyncio.Queue, stop_event: threading.Event) -> None:
        def _emit(event: str, payload: dict) -> None:
            if stop_event.is_set():
                return
            try:
                loop.call_soon_threadsafe(queue.put_nowait, (event, payload))
            except RuntimeError:
                # 事件循环已关闭（客户端断开），静默退出
                pass

        try:
            config = {'configurable': {'thread_id': thread_id}}
            final_text = ''
            for msg, _metadata in agent.stream(
                {'messages': [{'role': 'user', 'content': question}]},
                config=config,
                stream_mode='messages',
            ):
                if stop_event.is_set():
                    _emit('error', {'message': '已停止生成'})
                    return
                delta_text = _handle_stream_message(msg, _emit)
                if delta_text:
                    final_text += delta_text
                    _emit('delta', {'text': delta_text})

            _emit('done', {'content': final_text})
        except Exception as exc:
            logger.error(f'智能研报 Agent 执行失败: {exc}')
            _emit('error', {'message': f'{type(exc).__name__}: {exc}'})

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------
    @classmethod
    async def ask(cls, session_id: str, question: str) -> AsyncGenerator[str, None]:
        """
        流式问答：SSE 事件类型为 progress(工具调用) / tool_result(工具结果摘要) / delta(文本增量) / done / error。
        """
        if session_id in cls._active_sessions:
            yield _sse('error', {'message': '当前会话正在生成研报，请等待完成或先停止后再提问'})
            return

        cls._active_sessions.add(session_id)
        stop_event = threading.Event()
        queue: asyncio.Queue = asyncio.Queue()
        executor_task = None
        try:
            try:
                agent = await cls._get_agent()
            except Exception as exc:
                logger.error(f'智能研报 Agent 初始化失败: {exc}')
                yield _sse('error', {'message': f'智能研报 Agent 初始化失败: {exc}'})
                return

            loop = asyncio.get_running_loop()
            executor_task = loop.run_in_executor(
                None, cls._stream_worker, agent, question, session_id, loop, queue, stop_event
            )
            while True:
                event, payload = await queue.get()
                yield _sse(event, payload)
                if event in ('done', 'error'):
                    break
        finally:
            # 客户端断开（生成器被关闭/取消）时通知后台线程尽快停止
            stop_event.set()
            if executor_task is not None and not executor_task.done():
                try:
                    await asyncio.wait_for(asyncio.shield(executor_task), timeout=1.0)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    pass
            cls._active_sessions.discard(session_id)

    @classmethod
    def get_status(cls) -> dict:
        """返回智能研报模块可用状态。"""
        return {
            'apiKeyConfigured': bool(os.getenv('DASHSCOPE_API_KEY')),
            'vectorStoreReady': (CASE_ROOT / 'data' / 'vector_store').exists(),
            'caseDir': str(CASE_ROOT),
            'agentReady': cls._agent is not None,
        }
