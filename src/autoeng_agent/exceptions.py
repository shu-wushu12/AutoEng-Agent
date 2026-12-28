"""按错误来源分类。只有工具名和工具参数错误会反馈给模型。"""


class AutoEngError(Exception):
    """应用层异常的公共基类。"""


class ToolError(AutoEngError):
    """工具调用失败。"""


class ToolNotFoundError(ToolError):
    """请求的工具未注册。"""


class ToolArgumentError(ToolError):
    """参数格式、名称或工程取值不合法。"""


class ToolExecutionError(ToolError):
    """工具内部执行失败，保留原始异常供开发者排查。"""


class ModelError(AutoEngError):
    """模型服务调用失败。"""


class ModelConnectionError(ModelError):
    """连接模型服务失败或超时。"""


class ModelResponseError(ModelError):
    """服务返回 HTTP 错误或响应结构不合法。"""


class AgentError(AutoEngError):
    """智能体达到运行限制。"""


class MaxRoundsExceededError(AgentError):
    """模型调用轮数耗尽。"""


class RetryLimitExceededError(AgentError):
    """工具纠错次数耗尽。"""
