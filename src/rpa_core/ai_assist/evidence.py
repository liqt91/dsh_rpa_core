"""S3：运行证据元数据链路——按 sessionId+tabId 绑定，携带流程/节点/元素名，URL 脱敏。

本模块只描述数据与收集逻辑，不 import build/runtime，避免循环依赖。
扩展横幅与截图证据的实际显示属后续 GUI/运行时接线；此处先冻结离线契约。
"""

import re
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field

_SECRET_KEYS = ("api_key", "apikey", "token", "secret", "password", "authorization")
_QUERY_SECRET = re.compile(
    rf"(?i)([?&](?:{'|'.join(_SECRET_KEYS)})=)[^&]+"
)


class EvidenceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def redact_url(url: str | None) -> str:
    """只保留 scheme://netloc/path，丢弃 query/fragment（其中可能含 key/token）。"""
    if not url:
        return ""
    parsed = urlparse(url)
    clean = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    # 即便 path 里误写了疑似密钥片段也遮盖。
    return _QUERY_SECRET.sub(r"\1***", clean)


class ExecutionEvidence(EvidenceModel):
    session_id: str
    tab_id: int
    url: str = ""
    flow: str = ""
    node: str = ""
    element: str = ""
    action: str
    ok: bool = True
    screenshot_ref: str | None = None


class EvidenceLog(EvidenceModel):
    session_id: str
    tab_id: int
    entries: list[ExecutionEvidence] = Field(default_factory=list)

    def record(self, entry: ExecutionEvidence) -> None:
        if entry.session_id != self.session_id or entry.tab_id != self.tab_id:
            raise ValueError("EVIDENCE_SCOPE_MISMATCH")
        self.entries.append(entry)

    def for_tab(self, tab_id: int) -> list[ExecutionEvidence]:
        return [e for e in self.entries if e.tab_id == tab_id]

    def failures(self) -> list[ExecutionEvidence]:
        return [e for e in self.entries if not e.ok]

    def screenshots(self) -> list[ExecutionEvidence]:
        return [e for e in self.entries if e.screenshot_ref is not None]

    def summary(self) -> dict:
        """摘要只含计数与标签，不含原始 URL 或密钥。"""
        return {
            "session_id": self.session_id,
            "tab_id": self.tab_id,
            "total": len(self.entries),
            "failures": len(self.failures()),
            "screenshots": len(self.screenshots()),
            "elements": sorted({e.element for e in self.entries if e.element}),
        }
