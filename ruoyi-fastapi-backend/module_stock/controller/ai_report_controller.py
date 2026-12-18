from fastapi import Request, Response
from fastapi.responses import StreamingResponse

from common.aspect.pre_auth import PreAuthDependency
from common.router import APIRouterPro
from module_stock.entity.vo.ai_report_vo import AiReportAskModel
from module_stock.service.ai_report_service import AiReportService
from utils.response_util import ResponseUtil

ai_report_controller = APIRouterPro(
    prefix='/stock/aiReport', order_num=30, tags=['股票管理-智能研报生成'], dependencies=[PreAuthDependency()]
)


@ai_report_controller.get(
    '/status',
    summary='获取智能研报可用状态接口',
    description='用于检查 DASHSCOPE_API_KEY 配置与本地向量库是否就绪',
)
async def get_ai_report_status(request: Request) -> Response:
    return ResponseUtil.success(data=AiReportService.get_status())


@ai_report_controller.post(
    '/ask',
    summary='智能研报流式问答接口',
    description='基于 Charles 投研 Agent（DeepAgents）流式生成研报，SSE 事件：progress/tool_result/delta/done/error',
)
async def ask_ai_report(
    request: Request,
    ask_model: AiReportAskModel,
) -> StreamingResponse:
    return StreamingResponse(
        AiReportService.ask(ask_model.session_id, ask_model.question),
        media_type='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
            'Connection': 'keep-alive',
        },
    )
