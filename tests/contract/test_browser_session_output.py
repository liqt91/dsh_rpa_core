"""网页对象（sessionId）只有一个产出点：打开网页 / 获取已打开网页对象。

对标口径（影刀）：`打开网页` 的输出参数里才有「保存网页对象到」，其余浏览器命令
只是**引用**这个对象，不在自己的输出里再回带一份实例句柄。

为什么值得一条判据：`x-outputs` 里多一个 `sessionId`，前端「输出变量」列就多一行
可命名的输入框；用户一命名，流程里就会多一个指向同一 tab 的别名。等哪天真的开了
第二个标签页，这些别名会各自指错 tab，而编译器不会报错——**能跑但抓错页**。

刻意**不**管的：运行期 `outputs["sessionId"]` 仍会回带（内部链路与既有测试拿它串
会话）。判据约束的是「对外声明的可命名输出」，不是运行时字典。
"""

from __future__ import annotations

from pathlib import Path

from rpa_core.catalog import load_catalog

COMMANDS = Path(__file__).resolve().parents[2] / "commands"

# 只有这三个是「产出网页对象」的命令：两个浏览器侧（打开 / 接管），一个桌面侧（窗口）。
PRODUCERS = {"browser.navigate", "browser.attach", "desktop.attachWindow"}


def _catalog():
    return load_catalog(COMMANDS)


def test_only_producers_declare_session_output() -> None:
    declared = {
        cid
        for cid, manifest in _catalog().items()
        if "sessionId" in (manifest.x_outputs or {})
    }
    assert declared == PRODUCERS, (
        "又多了一个声明 sessionId 输出的命令："
        f"{sorted(declared - PRODUCERS)}；网页对象只应由打开/接管类命令产出"
    )


def test_producer_output_is_primary_and_named_as_web_object() -> None:
    for cid in sorted(PRODUCERS):
        entry = (_catalog().get(cid).x_outputs or {})["sessionId"]
        assert entry.get("primary") is True, f"{cid} 的网页对象不是主输出，面板里会被排到后面"
    # 浏览器腿的口径是「保存网页对象到」；桌面腿是「窗口实例」，不硬套同一个词。
    for cid in ("browser.navigate", "browser.attach"):
        label = str(((_catalog().get(cid).x_outputs or {})["sessionId"]).get("label") or "")
        assert "网页对象" in label, f"{cid} 的标签不是「保存网页对象到」口径：{label}"


def test_side_effect_commands_do_not_advertise_it() -> None:
    """副作用类命令逐条点名：这些是最容易被「顺手补全」的候选。"""
    side_effects = [
        "browser.click",
        "browser.input",
        "browser.executeScript",
        "browser.hover",
        "browser.select",
        "browser.drag",
        "browser.upload",
        "browser.dataScraping",
        "browser.cookieRemove",
        "browser.getDetails",
        "browser.getResponses",
        "browser.startMonitorNetwork",
        "browser.stopMonitorNetwork",
    ]
    catalog = _catalog()
    offenders = [
        cid
        for cid in side_effects
        if "sessionId" in ((catalog.get(cid).x_outputs if catalog.get(cid) else None) or {})
    ]
    assert not offenders, f"副作用类命令又声明了网页对象输出：{offenders}"
