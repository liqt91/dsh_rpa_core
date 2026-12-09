"""参数面板的「网页对象」下拉：哪些变量能被选出来。

对标口径（影刀）：网页对象只能从「之前通过【打开网页】或【获取已打开的网页对象】指令
创建的」里选，不能手打。我方把它做成 `sessionId` 字段的 `x-enum-source: webpages`，
选项由 `visible_scope` 现算。

这组判据钉的是**判定口径**，不是渲染（渲染在 `scripts/check_param_form_ui.mjs`）：

1. `webpages` 必须是 `variables` 的**子集**——两处独立收集的话，迟早出现「下拉里能选、
   编译期说不存在」的分裂，而用户看到的是「选了就红」；
2. 只有 `browser.*` 的、`x-outputs.sessionId.primary` 的、被用户起了名的输出才算。
   桌面 `desktop.attachWindow` 同样产出 `sessionId`，但那是**窗口实例**，浏览器命令
   操作不了它；
3. 时序与 `variables` 同口径：本节点自己声明的不算，更靠后的更不算。

另有三条钉 manifest 的配套声明（少了它们，下拉永远只有空选项）：
浏览器侧的 `sessionId` 必须声明 `x-enum-source: webpages` 且**不再**声明 `x-fx`
（一个字段一个入口），桌面侧的 `sessionId` 不得声明这个源。
"""

from __future__ import annotations

from pathlib import Path

from rpa_core.catalog import load_catalog
from rpa_core.compiler.compiler import visible_scope
from rpa_core.model.workflow import Workflow

COMMANDS = Path(__file__).resolve().parents[2] / "commands"
WORKFLOW = Path(__file__).resolve().parents[2] / "workflows/xhs-modal-lazy/workflow.json"

SOURCE = "webpages"


def _catalog():
    return load_catalog(COMMANDS)


def _wf(children: list[dict], inputs: dict | None = None) -> Workflow:
    return Workflow.model_validate(
        {
            "schema_version": "1.0",
            "id": "probe-webpage",
            "name": "probe",
            "inputs": inputs or {},
            "root": {"type": "sequence", "id": "root", "children": children},
        }
    )


def _navigate(node_id: str, aliases: dict[str, str]) -> dict:
    return {
        "type": "action",
        "id": node_id,
        "command": "browser.navigate",
        "with": {"browserType": "chrome", "url": "https://example.com", "action": "goto"},
        "output_aliases": aliases,
    }


def _probe(node_id: str = "probe") -> dict:
    return {"type": "action", "id": node_id, "command": "data.log", "with": {"message": "x"}}


def _ids(node, out: list[str]) -> list[str]:
    if isinstance(node, dict):
        if node.get("type") == "action" and node.get("id"):
            out.append(node["id"])
        for key in ("children", "then", "otherwise", "catch"):
            for child in node.get(key) or []:
                _ids(child, out)
    return out


def test_webpages_is_subset_of_variables() -> None:
    """真实流程每个节点上：webpages ⊆ variables，且两者都不含自身声明。"""
    workflow = Workflow.model_validate_json(WORKFLOW.read_text(encoding="utf-8"))
    catalog = _catalog()
    checked = 0
    for node_id in _ids(workflow.root.model_dump(by_alias=True), []):
        scope = visible_scope(workflow.root, catalog, node_id)
        assert scope is not None, node_id
        leaked = set(scope.webpages) - set(scope.variables)
        assert not leaked, f"{node_id}: webpages 里有不在 variables 的名字 {sorted(leaked)}"
        checked += 1
    assert checked > 30, f"只检查到 {checked} 个节点，流程结构可能变了导致判据空转"


def test_only_browser_producer_alias_counts() -> None:
    """一个流程里同时放四种「疑似网页对象」，只有浏览器产出点那个别名能进下拉。"""
    workflow = _wf(
        [
            # ① 浏览器产出点，sessionId 与 url 都起了名
            _navigate("b1", {"sessionId": "web", "url": "siteUrl"}),
            # ② 桌面窗口实例：字段名也叫 sessionId，但对象是窗口
            {
                "type": "action",
                "id": "d1",
                "command": "desktop.attachWindow",
                "with": {},
                "output_aliases": {"sessionId": "win"},
            },
            # ③ 变量写入目标（不是输出别名，但也在同一份可见集里）
            {
                "type": "action",
                "id": "v1",
                "command": "data.setVar",
                "with": {"varName": "counter", "value": "1"},
            },
            _probe(),
        ]
    )
    scope = visible_scope(workflow.root, _catalog(), "probe")
    assert scope is not None
    assert set(scope.variables) == {"web", "siteUrl", "win", "counter"}, scope.variables
    assert scope.webpages == ("web",), (
        "网页对象下拉混进了别的东西："
        f"{scope.webpages}（窗口实例、url 别名、变量写入目标都不该进来）"
    )


def test_ordering_matches_variables() -> None:
    """产出点自己与更靠后的节点都取不到——与 `{{web}}` 的编译期口径一致。"""
    workflow = _wf([_probe("before"), _navigate("b1", {"sessionId": "web"}), _probe("after")])
    catalog = _catalog()

    before = visible_scope(workflow.root, catalog, "before")
    assert before is not None and before.webpages == (), "产出点之前的节点就能选到网页对象了"

    own = visible_scope(workflow.root, catalog, "b1")
    assert own is not None and own.webpages == (), "产出点自身不该把自己算进选项（赋值还没发生）"

    after = visible_scope(workflow.root, catalog, "after")
    assert after is not None and after.webpages == ("web",), after.webpages


def test_unnamed_producer_yields_no_option() -> None:
    """没起名的产出点不进下拉。

    `steps.b1.outputs.sessionId` 这类自动路径同样不列（与 `variableScopes` 同口径）。
    """
    workflow = _wf([_navigate("b1", {}), _probe()])
    scope = visible_scope(workflow.root, _catalog(), "probe")
    assert scope is not None
    assert scope.webpages == (), f"没起别名却出现在网页对象清单里：{scope.webpages}"


def test_browser_session_field_is_enum_source_not_fx() -> None:
    """manifest 配套：浏览器的 sessionId 是下拉，不再挂 fx（一个字段一个入口）。"""
    offenders = []
    checked = 0
    for cid, manifest in _catalog().items():
        if not cid.startswith("browser."):
            continue
        declared = getattr(manifest, "input_schema", None) or {}
        field = (declared.get("properties") or {}).get("sessionId")
        if field is None:
            continue
        checked += 1
        if field.get("x-enum-source") != SOURCE:
            offenders.append(f"{cid}: 缺 x-enum-source={SOURCE}")
        if field.get("x-fx"):
            offenders.append(f"{cid}: 还挂着 x-fx（下拉与 fx 是两个入口）")
    # 非空下限：字段读不到（manifest 结构改了、键名换了）时下面的循环一条都不跑，
    # 那时「没有 offenders」等于什么都没验——这正是最容易出现的假绿灯。
    #
    # 下限跟着命令面现算，不写死数字：M128 把 desktop 的 uia/win32 两份 manifest
    # 合并成统一面后，桌面命令从 32 掉到 19，写死的 30 当场失真（判据过期，不是代码坏，
    # 但一样得修）。这里的两条例外是不消费会话的：navigate 产出会话、closeBrowser 关掉就没了。
    browser_ids = [cid for cid in _catalog() if cid.startswith("browser.")]
    assert checked >= len(browser_ids) * 0.75, (
        f"只检查到 {checked} 个 browser sessionId 字段（命令面 {len(browser_ids)}），判据可能空转"
    )
    assert not offenders, "浏览器 sessionId 的入口声明不对：\n" + "\n".join(offenders)


def test_desktop_session_field_stays_fx() -> None:
    """桌面窗口实例不是网页对象：不许被顺手铺成同一个源。"""
    offenders = []
    checked = 0
    for cid, manifest in _catalog().items():
        if cid.startswith("browser.") or not cid.startswith("desktop"):
            continue
        declared = getattr(manifest, "input_schema", None) or {}
        field = (declared.get("properties") or {}).get("sessionId")
        if field is None:
            continue
        checked += 1
        if field.get("x-enum-source") == SOURCE:
            offenders.append(cid)
    # 同上的现算下限（不写死 30，理由见上一条）。桌面命令面 20 条里 17 条接会话，
    # 三条例外都不是「漏读」：attachWindow / getWindowList 只在 output_schema 声明
    # sessionId（产出会话），desktop.imageLocate 是纯屏幕图像定位、不需要窗口会话。
    # 取 3/4 作哨兵而不是等值：键名或 schema 结构漂移会让 checked 掉到 0 立刻红，
    # 而命令面正常增删自动跟随。
    desktop_ids = [cid for cid in _catalog() if cid.startswith("desktop")]
    assert checked >= len(desktop_ids) * 0.75, (
        f"只检查到 {checked} 个 desktop sessionId 字段（命令面 {len(desktop_ids)}），判据可能空转"
    )
    assert not offenders, (
        f"桌面命令的 sessionId 声明成了网页对象源：{offenders}（窗口实例不能塞进网页下拉）"
    )
