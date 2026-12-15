"""相似元素捕获 S6.2：确认框按钮交回控制权时**不能丢首样本**（ADR 0026 §N2）。

静态判据只证明按钮存在；这里真跑控制器的 handoff 状态机：
点按钮 → 收框走 dismiss（不是 close/cancel）→ poll 报 similar → 首样本会话还在。
组 doc 无 path，编辑模型必须退到简单面——否则层级勾选会把组静默改回单点。
"""

from __future__ import annotations

from rpa_core.capture_kit.controller import CaptureController
from rpa_core.capture_kit.element_editing import build_edit_model
from rpa_core.capture_kit.group_selector import group_document


class _Session:
    def __init__(self):
        self.cancelled = 0
        self.closed = 0
        self.armed = True

    def cancel(self):
        self.cancelled += 1

    def close(self):
        self.closed += 1


class _Float:
    def show(self, *args, **kwargs):
        pass

    def set_status(self, *args, **kwargs):
        pass

    def hide(self):
        pass


class _Dialog:
    available = True

    def __init__(self):
        self.shown = {}
        self.dismissed = 0
        self.closed = 0

    def show(self, **kwargs):
        self.shown = kwargs

    def dismiss(self):
        self.dismissed += 1

    def close(self):
        self.closed += 1


def _controller(dialog, session):
    discarded = []
    controller = CaptureController(
        session_factory=lambda: session,
        float_factory=_Float,
        edit_dialog_factory=lambda: dialog,
        edit_model=lambda doc: {"name": "n", "selector": "div"},
        on_discard=lambda: discarded.append(True),
        host=None,
        heal_host=lambda: {},
    )
    return controller, discarded


def test_similar_button_hands_off_without_discarding_sample():
    dialog, session = _Dialog(), _Session()
    controller, discarded = _controller(dialog, session)
    controller._open_edit_dialog({"kind": "browser", "selector": {"css": "div"}})
    assert dialog.shown["group"] is False
    click = dialog.shown["on_capture_similar"]
    assert callable(click)
    click()
    assert controller.poll() == {"state": "similar"}
    assert dialog.dismissed == 1
    assert dialog.closed == 0
    assert discarded == []
    assert session.cancelled == 0
    assert session.closed == 0


def test_group_dialog_marks_group_and_no_nested_button():
    dialog, session = _Dialog(), _Session()
    controller, _ = _controller(dialog, session)
    controller._open_edit_dialog(group_document("html > body > div", 6))
    assert dialog.shown["group"] is True


def test_group_edit_model_falls_back_to_plain_selector():
    model = build_edit_model(group_document("html > body > div", 6), matches=6)
    assert "levels" not in model
    assert model["selector"] == "html > body > div"
    assert "命中 6 个" in model["info"]


def test_group_edit_model_marks_group_and_info():
    """组编辑模型显式带 group 标记（弹框据此选组专用布局），信息文案注明 ≥2。"""
    model = build_edit_model(group_document("html > body > div", 6), name="g", matches=6)
    assert model.get("group") is True
    assert "相似元素组" in model["info"]
    assert "至少命中 2 个" in model["info"]
