from fastapi import Request, Response
from fastapi.responses import StreamingResponse

from common.aspect.pre_auth import PreAuthDependency
from common.router import APIRouterPro
from module_agent.entity.vo.agent_vo import AgentChatModel
from module_agent.service.agent_service import AgentService
from utils.response_util import ResponseUtil

agent_controller = APIRouterPro(
    prefix='/agent', order_num=40, tags=['智能体管理-CASE-nanobot智能体'], dependencies=[PreAuthDependency()]
)


@agent_controller.get(
    '/category/list',
    summary='获取智能体分类清单接口',
    description='返回智能体分类（CASE-nanobot）及其下属智能体清单、就绪状态与运行状态',
)
async def get_agent_category_list(request: Request) -> Response:
    return ResponseUtil.success(data=AgentService.get_category_list())


@agent_controller.post(
    '/chat/{agent_key}',
    summary='智能体流式对话接口',
    description='按智能体标识调用对应 nanobot 智能体流式执行任务，SSE 事件：progress/tool_result/delta/done/error',
)
async def chat_with_agent(
    request: Request,
    agent_key: str,
    chat_model: AgentChatModel,
) -> StreamingResponse:
    return StreamingResponse(
        AgentService.chat(agent_key, chat_model.session_id, chat_model.message),
        media_type='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
            'Connection': 'keep-alive',
        },
    )
