from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class AgentChatModel(BaseModel):
    """
    智能体流式对话请求模型
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, str_strip_whitespace=True)

    session_id: str = Field(min_length=8, max_length=64, description='会话ID，前端生成UUID，同一智能体多轮对话共用')
    message: str = Field(min_length=1, max_length=8000, description='发给智能体的任务/消息内容')
