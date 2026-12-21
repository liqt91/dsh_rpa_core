"""Provider 协议与确定性测试替身。"""

import json
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Protocol

from .contracts import AgentState, GenerationRequest


class FakeModelError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class FakeReply:
    raw: Any = None
    error: Exception | None = None


class ModelProvider(Protocol):
    def generate(self, request: GenerationRequest) -> str:
        """返回原始文本；解析与校验由调用方负责。"""


class FakeModelProvider:
    """按 `(mode, goal)` 播放少量通用测试剧本，不做任何推理或校验。"""

    def __init__(self, scenarios: dict[tuple[str, str], list[FakeReply]]):
        self.scenarios = scenarios
        self.calls: list[GenerationRequest] = []

    def generate(self, request: GenerationRequest) -> str:
        self.calls.append(deepcopy(request))
        key = (request.mode, request.goal)
        if key not in self.scenarios:
            raise FakeModelError("UNKNOWN_SCENARIO")
        replies = self.scenarios[key]
        if request.repair_round >= len(replies):
            raise FakeModelError("UNEXPECTED_CALL")
        reply = replies[request.repair_round]
        if reply.error is not None:
            raise reply.error
        if isinstance(reply.raw, str):
            return reply.raw
        return json.dumps(reply.raw, ensure_ascii=False)


class FakeDecisionProvider:
    """按调用顺序返回通用动作数据；不推理、不执行，也不知道业务流程。"""

    def __init__(self, replies: list[Any]):
        self.replies = replies
        self.calls: list[AgentState] = []

    def decide(self, state: AgentState) -> Any:
        self.calls.append(deepcopy(state))
        # LangGraph 已先记决策预算时，用 checkpoint 中的计数做跨进程剧本游标；
        # 直接单测 Provider 时仍按本实例调用顺序播放。
        index = state.usage.decisions - 1 if state.usage.decisions else len(self.calls) - 1
        if index >= len(self.replies):
            raise FakeModelError("UNEXPECTED_CALL")
        reply = self.replies[index]
        if isinstance(reply, Exception):
            raise reply
        return deepcopy(reply)
