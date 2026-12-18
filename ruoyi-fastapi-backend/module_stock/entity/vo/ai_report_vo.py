from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class AiReportAskModel(BaseModel):
    """
    智能研报流式问答请求模型
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, str_strip_whitespace=True)

    session_id: str = Field(min_length=8, max_length=64, description='会话ID，前端生成UUID，用于维持多轮对话上下文')
    question: str = Field(min_length=1, max_length=2000, description='提问内容')
