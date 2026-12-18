"""通用响应、旧接口的请求字段校验和版本控制。"""

from typing import Any, ClassVar

from pydantic import (
    BaseModel,
    ConfigDict,
    SkipValidation,
    StrictInt,
    ValidationError,
    model_validator,
)


class ErrorResponse(BaseModel):
    error: str


class RequestStatus(BaseModel):
    request_id: str
    action: str
    status: str
    timed_out: bool
    queue_ms: float
    elapsed_ms: float


class RequestError(RequestStatus, ErrorResponse):
    pass


# 给 OpenAPI 标明业务字段的预期类型。实际值留给控制线程校验，保留原错误消息和顺序。
Text = SkipValidation[str]
Number = SkipValidation[int]
Object = SkipValidation[dict[str, Any]]


class Payload(BaseModel):
    """只校验原接口要求的字段，原样传递值，区分未提供的字段和显式 null。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    field_error: ClassVar[str]

    @model_validator(mode="wrap")
    @classmethod
    def check_fields(cls, data, handler):
        """
        执行请求模型校验，将字段校验异常转换为模型约定的错误提示。
        Args:
            data (dict): 客户端提交的原始字段。
            handler (Callable): Pydantic 提供的下一阶段校验函数。
        Returns:
            Payload: 通过校验的请求模型。
        """
        try:
            return handler(data)
        except ValidationError as exc:
            raise ValueError(cls.field_error) from exc

    def fields(self):
        """
        提取客户端明确提交的字段，保留显式传入的空值。
        Args:
            无。
        Returns:
            dict: 原始字段名与对应值的映射。
        """
        return {name: getattr(self, name) for name in self.model_fields_set}


class Control(Payload):
    field_error = "Unsupported control fields"
    actor: Text | None = None
    expected_version: StrictInt

    @model_validator(mode="wrap")
    @classmethod
    def require_version(cls, data, handler):
        # 历史接口优先报告版本错误，包括同时提交了多余字段的情况。
        """
        优先检查控制版本是否为整数，再执行其他字段校验。
        Args:
            data (dict): 控制请求的原始字段。
            handler (Callable): Pydantic 提供的下一阶段校验函数。
        Returns:
            Control: 包含有效预期版本的控制请求模型。
        """
        if type(data.get("expected_version")) is not int:
            raise ValueError("expected_version is required")
        return handler(data)
