"""相似元素组第二样本：arm 消息携带首样本定位信息（ADR 0026 对齐影刀 V2）。

扩展侧要用真实 DOM 查询做贪心收缩，必须先拿到首样本元素身份；这条线从
`api.start_capture(group_from=...)` 生成 `group_sample`，经 `build_hybrid_session`
→ `ExtensionCaptureSession._arm_message()` 下发。普通捕获消息形状不允许多出 `group`
字段（旧协议兼容 + 现有门禁逐字断言）。
"""

from __future__ import annotations

import pytest

from rpa_core.capture.extension import ExtensionCaptureSession
from rpa_core.capture_kit import engine


def test_arm_message_without_group_keeps_legacy_shape():
    session = ExtensionCaptureSession()
    assert session._arm_message() == {
        "type": "capture_arm",
        "sessionId": session._session_id,
    }


def test_arm_message_with_group_sample_includes_payload():
    sample = {"css": "#app > a", "fullPath": "html > body > #app > a"}
    session = ExtensionCaptureSession(group_sample=sample)
    message = session._arm_message()
    assert message["group"] == sample
    assert message["type"] == "capture_arm"


def test_invalid_group_sample_is_ignored():
    session = ExtensionCaptureSession(group_sample="not-a-dict")  # type: ignore[arg-type]
    assert "group" not in session._arm_message()


def test_build_hybrid_session_forwards_group_sample(monkeypatch):
    monkeypatch.setattr(engine, "DesktopCaptureSession", lambda **_kw: object())
    sample = {"css": "a.t", "fullPath": "#list > li > a.t"}
    session = engine.build_hybrid_session(group_sample=sample)
    assert session._extension._arm_message()["group"] == sample
    plain = engine.build_hybrid_session()
    assert "group" not in plain._extension._arm_message()


def test_arm_message_rejects_non_dict_group_sample():
    # 列表也是 object 但扩展只认对象；能力层入口显式过滤成 None。
    session = ExtensionCaptureSession(group_sample=["x"])  # type: ignore[arg-type]
    assert session._group_sample is None


@pytest.mark.parametrize("sample", [{}, None])
def test_empty_or_none_group_sample_omitted(sample):
    session = ExtensionCaptureSession(group_sample=sample)
    assert "group" not in session._arm_message()
