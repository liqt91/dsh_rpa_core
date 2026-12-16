"""编辑期校验（影刀 §5 主动校验的本地复刻）的契约。

三条要守住的：结构错要**本地短路**（不许跨进程去报「未找到」）、成功口径对齐
影刀 ValidateResult（**至少命中 1 个**，elementCount > 0，不要求唯一）、只读（不改描述符）。
"""

from __future__ import annotations

import copy

import pytest

from rpa_core.capture_kit import edit_check as ec

DESKTOP_DOC = {
    "kind": "desktop",
    "selector": {"locator": {"backend": "uia", "controlType": "Button"}},
    "metadata": {"windowHandle": 1234},
}
DESKTOP_SEL = {"locator": {"backend": "uia", "controlType": "Button"}}


class _FakeVerifier:
    """桌面活体校验替身：只记录被调了几次、最后一次吃到的 locator。"""

    def __init__(self, reply):
        self.reply = reply
        self.calls = 0
        self.seen = []

    def verify(self, locator, *, want_shot=False):
        self.calls += 1
        self.seen.append(locator)
        reply = dict(self.reply)
        if want_shot:
            reply.setdefault("shot", {"dataUrl": "data:image/png;base64,AA"})
        return reply


@pytest.mark.parametrize(
    "css",
    ["div.a > b.c", "div[a='b]c']", "#id .cls:nth-child(2)"],
)
def test_browser_structure_accepts_sane_selectors(css):
    assert ec.check_structure("browser", {"css": css}) is None


@pytest.mark.parametrize(
    ("css", "needle"),
    [
        ("", "不能为空"),
        ("a\nb", "只能是一行"),
        ("div(", "括号不配对"),
        ("div]", "方括号不配对"),
        ('div[title="', "引号没有闭合"),
        ("div[title=]", "缺少值"),
        ("div.a >", "后面还缺一层"),
        ("div.a,", "后面还缺一层"),
    ],
)
def test_browser_structure_rejects_malformed(css, needle):
    error = ec.check_structure("browser", {"css": css})
    assert error is not None and needle in error, error


def test_browser_flash_does_not_request_shot(monkeypatch):
    """browser 校验要走 WAAPI 闪烁；want_shot 会切到 700ms 静态截图框，闪烁被掐掉。"""
    import rpa_core.capture.verification as verification

    seen: list[dict] = []

    def fake_verify(_draft, **kwargs):
        seen.append(kwargs)
        return verification.VerificationResult(count=1)

    monkeypatch.setattr(verification, "verify_element", fake_verify)

    browser = ec.check_draft({"kind": "browser"}, "div.result > a", kind="browser")
    assert browser.success is True
    ec.check_draft(DESKTOP_DOC, DESKTOP_SEL)

    # 桌面腿仍要截图预览，不能顺手一起关掉。
    assert [kw["want_shot"] for kw in seen] == [False, True]


def test_desktop_structure_uses_the_model_as_authority():
    # 空 locator / 缺身份字段都被模型挡下，报错应是中文而不抛异常
    assert "空的" in ec.check_structure("desktop", {"locator": {}})
    empty_identity = ec.check_structure(
        "desktop", {"locator": {"backend": "uia"}}
    )
    assert empty_identity is not None and "身份字段" in empty_identity
    assert ec.check_structure("desktop", {"locator": None}) is not None
    assert ec.check_structure("desktop", "not-a-dict") is not None
    assert ec.check_structure("desktop", DESKTOP_SEL) is None


def test_structure_error_short_circuits_without_touching_the_target():
    """结构错必须本地拦下：活体替身一次都不该被调用。

    否则语法错误会被报成「未找到元素」，用户会去改一个其实写对了的地方。
    """
    verifier = _FakeVerifier({"count": 1})
    result = ec.check_draft(
        DESKTOP_DOC, {"locator": {"backend": "uia"}}, verifier=verifier
    )
    assert verifier.calls == 0
    assert result.success is False
    assert result.error_code == "syntax"
    assert "身份字段" in result.message


@pytest.mark.parametrize(
    ("reply", "success", "needle"),
    [
        ({"count": 1, "windowHandle": 1234}, True, "已找到 1 个元素"),
        # 影刀 ValidateResult.IsSuccess = elementCount > 0：多命中仍是「成功」的提示，
        # 不是失败；用户可再收窄，但不拦保存（报告 §6.2）。
        ({"count": 3}, True, "已找到 3 个元素"),
        ({"count": 0}, False, "未找到元素"),
        ({"count": 0, "hint": "tree-missing"}, False, "无障碍树"),
        ({"error": "desktop-verifier-unavailable"}, False, "无法校验"),
    ],
)
def test_success_means_at_least_one_match(reply, success, needle):
    verifier = _FakeVerifier(reply)
    result = ec.check_draft(DESKTOP_DOC, DESKTOP_SEL, verifier=verifier)
    assert verifier.calls == 1
    assert result.success is success
    assert needle in result.message


def test_draft_carries_window_handle_and_shot_back():
    verifier = _FakeVerifier({"count": 1, "windowHandle": 1234})
    result = ec.check_draft(DESKTOP_DOC, DESKTOP_SEL, verifier=verifier)
    assert result.window_handle == 1234
    assert isinstance(result.shot, dict)


def test_draft_carries_metadata_into_verification(monkeypatch):
    """窗口句柄必须跟着 draft 走：桌面腿靠它限定查找范围（快且不会误命中）。"""
    import rpa_core.capture.verification as verification

    captured: dict = {}

    def fake_verify(draft, **_kwargs):
        captured.update(draft)
        return verification.VerificationResult(count=1, windowHandle=1234)

    monkeypatch.setattr(verification, "verify_element", fake_verify)
    ec.check_draft(DESKTOP_DOC, DESKTOP_SEL)
    assert captured["kind"] == "desktop"
    assert captured["metadata"] == {"windowHandle": 1234}
    assert captured["selector"] == DESKTOP_SEL


def test_semantic_and_unknown_types_are_reported_not_faked():
    assert ec.check_draft(DESKTOP_DOC, DESKTOP_SEL, validate_type="semantic").error_code == (
        "unsupported"
    )
    assert ec.check_draft(DESKTOP_DOC, DESKTOP_SEL, validate_type="bogus").error_code == (
        "unsupported-type"
    )


def test_structure_only_type_never_goes_live():
    verifier = _FakeVerifier({"count": 1})
    result = ec.check_draft(
        DESKTOP_DOC, DESKTOP_SEL, validate_type="structure", verifier=verifier
    )
    assert verifier.calls == 0
    assert result.success is True


def test_check_draft_is_read_only():
    """只读：跑完一遍，描述符与选择器一个字都不该变。"""
    doc_before = copy.deepcopy(DESKTOP_DOC)
    sel_before = copy.deepcopy(DESKTOP_SEL)
    ec.check_draft(DESKTOP_DOC, DESKTOP_SEL, verifier=_FakeVerifier({"count": 1}))
    assert DESKTOP_DOC == doc_before
    assert DESKTOP_SEL == sel_before


GROUP_DOC = {
    "kind": "browser",
    "elementKind": "group",
    "selector": {"css": "div.result > a"},
    "verifyCount": 3,
}


@pytest.mark.parametrize(
    ("count", "success", "needle"),
    [
        (5, True, "已找到 5 个元素"),
        (2, True, "已找到 2 个元素"),
        (1, True, "已找到 1 个元素"),
        (0, False, "未找到相似元素"),
    ],
)
def test_group_success_is_any_match_like_yingdao(monkeypatch, count, success, needle):
    """相似元素组校验口径对标影刀：`isSuccess = elementCount > 0`，命中 1 个也放行。"""
    import rpa_core.capture.verification as verification

    calls = []

    def fake_verify(draft, **_kwargs):
        calls.append(draft)
        return verification.VerificationResult(count=count)

    monkeypatch.setattr(verification, "verify_element", fake_verify)
    result = ec.check_draft(GROUP_DOC, "div.result > a", kind="browser")
    assert result.success is success
    assert result.count == count
    assert needle in result.message
    assert calls == [{"kind": "browser", "selector": {"css": "div.result > a"}}]


def test_group_flag_overrides_element_kind_descriptor(monkeypatch):
    """编辑框只带 group 标记（描述符来自旧捕获/简式）时也走影刀口径（命中 ≥1 即过）。"""
    import rpa_core.capture.verification as verification

    monkeypatch.setattr(
        verification,
        "verify_element",
        lambda draft, **_kwargs: verification.VerificationResult(count=3),
    )
    result = ec.check_draft({"kind": "browser"}, "div.result > a", kind="browser", group=True)
    assert result.success is True
    assert "已找到 3 个元素" in result.message


# ---- 命中框展示期：闪烁期间编辑器先藏着，闪完再回 ----------------------------
def test_flashed_true_only_when_a_box_is_actually_drawn():
    hit = ec.EditCheckResult(success=True, count=2, message="已找到 2 个元素")
    assert ec.flashed(hit, kind="browser") is True
    # 桌面：拿到命中矩形才画红框（DesktopElementVerifier._flash 只在 rect 非空时调）
    assert ec.flashed(hit, kind="desktop") is False
    with_rect = ec.EditCheckResult(
        success=True, count=1, rect={"left": 0, "top": 0, "width": 10, "height": 10}
    )
    assert ec.flashed(with_rect, kind="desktop") is True
    # 没命中 / 报错 / 取消都没有框可闪
    assert ec.flashed(ec.EditCheckResult(success=False, count=0), kind="browser") is False
    assert ec.flashed(
        ec.EditCheckResult(success=False, count=1, error_code="verify-timeout"), kind="browser"
    ) is False
    assert ec.flashed(
        ec.EditCheckResult(success=True, count=1, cancelled=True), kind="browser"
    ) is False


def test_wait_flash_done_holds_until_blink_finishes():
    """网页腿回包快、黄框还在闪：要把剩余展示期等完，编辑器才能回来。"""
    import time

    slept: list[float] = []
    result = ec.EditCheckResult(success=True, count=2, message="已找到 2 个元素")
    ec.wait_flash_done(time.monotonic() - 0.5, result, kind="browser", sleep=slept.append)
    assert len(slept) == 1
    assert 1.5 < slept[0] <= ec.FLASH_HOLD_SECONDS, slept


@pytest.mark.parametrize(
    ("result", "kind", "elapsed"),
    [
        (ec.EditCheckResult(success=False, count=0), "browser", 0.0),
        (ec.EditCheckResult(success=False, count=1, error_code="verify-timeout"), "browser", 0.0),
        (ec.EditCheckResult(success=True, count=1), "desktop", 0.0),  # 桌面无 rect 不画框
        (ec.EditCheckResult(success=True, count=1), "browser", 5.0),  # 展示期早已走完
    ],
)
def test_wait_flash_done_returns_immediately_without_a_flash(
    result, kind, elapsed, monkeypatch
):
    """无框可闪（0 命中 / 报错 / 桌面无 rect）或已经过了展示期：一秒都不白等。"""
    import types

    slept: list[float] = []
    monkeypatch.setattr(ec, "time", types.SimpleNamespace(monotonic=lambda: 100.0 + elapsed))
    ec.wait_flash_done(100.0, result, kind=kind, sleep=slept.append)
    assert slept == []


def test_desktop_flash_blink_is_blocking_so_wait_does_no_double_hold(monkeypatch):
    """桌面红框本身就是同步阻塞到闪完（flash_rect 2.3s）：剩余 ≈ 0，不能叠加成 4.6s。"""
    import types

    slept: list[float] = []
    result = ec.EditCheckResult(
        success=True, count=1, rect={"left": 0, "top": 0, "width": 10, "height": 10}
    )
    # started 是 3s 前（桌面高亮已阻塞 >2.3s），wait 应立即返回
    monkeypatch.setattr(ec, "time", types.SimpleNamespace(monotonic=lambda: 103.0))
    ec.wait_flash_done(100.0, result, kind="desktop", sleep=slept.append)
    assert slept == []
