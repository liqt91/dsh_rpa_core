"""捕获后交互对齐影刀（元素编辑器报告 §5/§7）：快捷键、编辑快照、重捕/继续。

判据打在真实 ``ElementEditDialog`` 与 ``CaptureController`` 的方法上：
- F2 保存并继续 / F4 重新捕获 / F6 捕获相似元素 / F7 校验的分派与忙碌忽略；
- 组态屏蔽 F6、详情模式（无 on_save_continue）屏蔽 F2；
- ``edited_snapshot`` 把名字/定位/勾选快照带给捕获上下文（影刀 EditedSelector）。
"""

from __future__ import annotations

import sys
import types

import pytest

pytest.importorskip("win32con")

from rpa_core.capture_kit import edit_dialog as edition  # noqa: E402
from rpa_core.capture_kit.controller import CaptureController  # noqa: E402


def _dialog() -> edition.ElementEditDialog:
    dlg = edition.ElementEditDialog()
    dlg._name_edit = 1
    dlg._selector_edit = 2
    return dlg


def test_on_shortcut_dispatches_f2_f4_f6_f7(monkeypatch):
    dlg = _dialog()
    events: list[object] = []
    dlg._on_recapture = lambda: events.append("recapture")
    dlg._on_capture_similar = lambda: events.append("similar")
    dlg._on_save_continue = lambda n, s, e: None
    monkeypatch.setattr(
        dlg, "_try_save",
        lambda continue_capture=False: events.append(("save", continue_capture)),
    )
    monkeypatch.setattr(dlg, "_start_check", lambda hwnd: events.append("check"))

    dlg._on_shortcut(7, edition._VK_F4)
    dlg._on_shortcut(7, edition._VK_F6)
    dlg._on_shortcut(7, edition._VK_F7)
    dlg._on_shortcut(7, edition._VK_F2)

    assert events == ["recapture", "similar", "check", ("save", True)]


def test_shortcuts_are_ignored_while_checking(monkeypatch):
    """SpySession 忙碌时忽略 F2/F4/F6/F7（报告 §7），不能把正在跑的校验顶掉。"""
    dlg = _dialog()
    dlg._checking = True
    events: list[str] = []
    dlg._on_recapture = lambda: events.append("recapture")
    dlg._on_capture_similar = lambda: events.append("similar")
    dlg._on_save_continue = lambda n, s, e: None
    monkeypatch.setattr(dlg, "_try_save", lambda continue_capture=False: events.append("save"))
    monkeypatch.setattr(dlg, "_start_check", lambda hwnd: events.append("check"))

    for vk in (edition._VK_F2, edition._VK_F4, edition._VK_F6, edition._VK_F7):
        dlg._on_shortcut(7, vk)

    assert events == []


def test_shortcuts_are_ignored_while_minimized(monkeypatch):
    """窗口最小化时忽略快捷键（报告 §7），避免切走后残留按键触发弹窗动作。"""
    dlg = _dialog()
    events: list[str] = []
    dlg._on_recapture = lambda: events.append("recapture")
    dlg._on_capture_similar = lambda: events.append("similar")
    dlg._on_save_continue = lambda n, s, e: None
    monkeypatch.setattr(dlg, "_try_save", lambda continue_capture=False: events.append("save"))
    monkeypatch.setattr(dlg, "_start_check", lambda hwnd: events.append("check"))
    monkeypatch.setitem(sys.modules, "win32gui", types.SimpleNamespace(IsIconic=lambda _h: 1))

    for vk in (edition._VK_F2, edition._VK_F4, edition._VK_F6, edition._VK_F7):
        dlg._on_shortcut(7, vk)

    assert events == []


def test_group_ignores_f6_and_detail_ignores_f2(monkeypatch):
    dlg = _dialog()
    events: list[str] = []
    dlg._on_capture_similar = lambda: events.append("similar")
    dlg._on_save_continue = lambda n, s, e: None
    monkeypatch.setattr(dlg, "_try_save", lambda continue_capture=False: events.append("save"))

    dlg._group = True
    dlg._on_shortcut(7, edition._VK_F6)
    assert events == [], "组态（已是相似元素组）不该再走捕获相似元素"

    # 详情编辑（isEdit）不传 on_save_continue：F2 按影刀口径跳过，但 F4 重新捕获仍可用
    dlg._group = False
    dlg._on_save_continue = None
    dlg._on_recapture = lambda: events.append("recapture")
    dlg._on_shortcut(7, edition._VK_F4)
    assert events == ["recapture"], "详情编辑也要能重新捕获"
    dlg._on_shortcut(7, edition._VK_F2)
    assert events == ["recapture"], "编辑模式不该有保存并继续"


def test_edited_snapshot_carries_name_selector_and_edit_state(monkeypatch):
    dlg = _dialog()
    dlg._name = "旧名"
    dlg._selector = "div"
    dlg._levels = [{"tag": "div", "included": True}]
    monkeypatch.setitem(sys.modules, "win32gui", types.SimpleNamespace(
        GetWindowText=lambda _h: "搜索标题",
        SetWindowText=lambda *_a: None,
    ))
    monkeypatch.setattr(dlg, "_current_selector", lambda: "div > a")

    snap = dlg.edited_snapshot()

    assert snap == {
        "name": "搜索标题",
        "selector": "div > a",
        "editState": {"levels": dlg._levels},
    }


class _Float:
    def show(self, *args, **kwargs):
        pass

    def set_status(self, *args, **kwargs):
        pass

    def hide(self):
        pass


class _FakeDialog:
    available = True

    def __init__(self, snapshot=None):
        self.shown: dict = {}
        self.dismissed = 0
        self.closed = 0
        self._snapshot = snapshot

    def show(self, **kwargs):
        self.shown = kwargs

    def dismiss(self):
        self.dismissed += 1

    def close(self):
        self.closed += 1

    def edited_snapshot(self):
        return self._snapshot


def _controller(dialog):
    committed: list[tuple] = []
    controller = CaptureController(
        session_factory=lambda: type("S", (), {
            "armed": True, "cancel": lambda self: None, "close": lambda self: None,
        })(),
        float_factory=_Float,
        edit_dialog_factory=lambda: dialog,
        edit_model=lambda doc: {"name": "n", "selector": "div"},
        on_commit=lambda name, selector, edit_state=None:
            committed.append((name, selector)) or None,
        host=None,
        heal_host=lambda: {},
    )
    return controller, committed


def test_controller_hands_edited_snapshot_on_recapture_and_similar():
    snap = {"name": "搜索标题", "selector": "ul > li > a", "editState": None}
    dialog = _FakeDialog(snap)
    controller, _ = _controller(dialog)
    controller._open_edit_dialog({"kind": "browser", "selector": {"css": "div"}})
    assert dialog.shown["on_recapture"] is not None
    assert dialog.shown["on_save_continue"] is not None

    dialog.shown["on_recapture"]()
    assert controller.poll() == {"state": "recapture", "edited": snap}
    assert dialog.dismissed == 1 and dialog.closed == 0

    dialog2 = _FakeDialog(snap)
    controller2, _ = _controller(dialog2)
    controller2._open_edit_dialog({"kind": "browser", "selector": {"css": "div"}})
    dialog2.shown["on_capture_similar"]()
    assert controller2.poll() == {"state": "similar", "edited": snap}


def test_controller_save_and_continue_marks_commit_state():
    dialog = _FakeDialog()
    controller, committed = _controller(dialog)
    controller._open_edit_dialog({"kind": "browser", "selector": {"css": "div"}})
    error = dialog.shown["on_save_continue"]("搜索框", "#q", None)
    assert error is None
    assert committed == [("搜索框", "#q")]
    assert controller.poll() == {
        "state": "committed", "name": "搜索框", "continue": True,
    }


def test_check_worker_holds_result_until_flash_finishes(monkeypatch):
    """命中框还在闪（~2.3s）：win32 编辑框的 worker 等闪完才交结果回主线程。

    否则主线程一收到结果就把编辑框放回来，正好盖住刚闪的命中框。
    """
    dlg = _dialog()
    dlg._kind = "browser"
    dlg._group = False
    dlg._hwnd = 0
    held: list[str | None] = []
    monkeypatch.setattr(
        edition,
        "check_draft",
        lambda _doc, _sel, kind=None, group=False: edition.EditCheckResult(
            success=True, count=2, message="已找到 2 个元素"
        ),
    )
    monkeypatch.setattr(
        edition,
        "wait_flash_done",
        lambda started, result, kind=None: held.append(kind),
    )
    dlg._check_seq = 1
    dlg._check_worker("div.x", 1)
    assert held == ["browser"], "worker 没等命中框闪完就交结果（编辑框会盖住它）"
    payload = dlg._pending_result
    assert payload is not None and payload[0] == 1 and payload[1].count == 2


def test_reopen_edit_dialog_passes_note_and_leaves_editing():
    """相似成组失败重开首样本框：原因随 note 进框，状态从 similar 回到 editing。"""
    dialog = _FakeDialog({})
    controller, _ = _controller(dialog)
    with controller._lock:
        controller._result = {"state": "similar"}
        controller._editing = False
    doc = {"kind": "browser", "selector": {"css": "div.a"}}
    assert controller.reopen_edit_dialog(doc, note="这两个元素不像同一类") is True
    assert dialog.shown["note"] == "这两个元素不像同一类"
    assert controller.poll() == {"state": "editing"}
    assert dialog.shown["descriptor"] == doc


def test_reopen_edit_dialog_no_native_dialog_returns_false():
    """没有原生框工厂（非 Windows）：返回 False，让宿主走页面框兜底。"""
    controller = CaptureController(
        session_factory=lambda: type("S", (), {"armed": True})(),
        float_factory=_Float,
        edit_dialog_factory=lambda: None,
        edit_model=lambda doc: {},
    )
    assert controller.reopen_edit_dialog({"kind": "browser"}, note="x") is False


def test_show_note_is_applied_to_result_static(monkeypatch):
    """初始 note 走 F7 同款结果条：窗口一开就显示，不等浮窗一闪而过。"""
    dlg = edition.ElementEditDialog()
    dlg._initial_note = "这两个元素不像同一类"
    dlg._result_static = 42
    seen: list[tuple[str, tuple]] = []
    monkeypatch.setattr(dlg, "_set_result", lambda text, color: seen.append((text, color)))
    dlg._apply_initial_note()
    assert len(seen) == 1 and "不像同一类" in seen[0][0]
    assert seen[0][1] == edition._COLOR_ERROR
