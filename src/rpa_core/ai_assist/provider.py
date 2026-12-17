"""Provider 协议与确定性测试替身。"""

import json
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Protocol

from .contracts import GenerationRequest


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
