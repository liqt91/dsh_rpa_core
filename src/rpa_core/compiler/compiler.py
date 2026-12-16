import ast
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator

from rpa_core.catalog import CommandCatalog
from rpa_core.model.command import ReplayPolicy
from rpa_core.model.editor_caps import declared_capabilities

# 只借**语法定义**（``{{…}}`` 引用正则），不求值：
# 多处各写一份正则就会出现「菜单说这个变量能用、编译说不行」。
from rpa_core.model.element_value import SUBSTITUTED_PARAMS
from rpa_core.model.field_value import is_python_value, python_source
from rpa_core.model.inputs import (
    RESERVED_INPUT_NAMES as RESERVED_ALIAS_ROOTS,
)
from rpa_core.model.inputs import (
    InputDeclarationError,
    validate_declaration,
)
from rpa_core.model.references import INLINE_REFERENCE_RE as _INLINE
from rpa_core.model.references import METHOD_REFERENCE_RE as _METHOD_REFERENCE
from rpa_core.model.references import REFERENCE_RE as _REFERENCE
from rpa_core.model.references import REFERENCE_TOKEN_RE as _REFERENCE_TOKEN
from rpa_core.model.variable_types import method_declaration
from rpa_core.model.workflow import (
    ActionNode,
    BreakNode,
    ContinueNode,
    ForEachElementNode,
    ForEachNode,
    ForRangeNode,
    IfNode,
    ReturnNode,
    SequenceNode,
    TryNode,
    WhileNode,
    Workflow,
    WorkflowNode,
)

from .desugar import desugar_workflow
from .plan import ExecutionPlan

_CONTROL_TYPES = {
    "sequence",
    "if",
    "forEach",
    "forRange",
    "forEachElement",
    "while",
    "break",
    "continue",
    "try",
    "return",
}
_RESERVED_ALIAS_ROOTS = set(RESERVED_ALIAS_ROOTS)


class WorkflowCompileError(ValueError):
    """编译失败。

    ``node_id`` 是**这条错误能归到哪一个节点**时的节点 id。界面拿它把错误画到那张
    卡片上，而不是让用户拿一段英文去流程里找。没有单节点可归的错误（能力未授予、
    流程 inputs 声明非法）留 ``None`` —— 宁可不定位，也不猜一个节点糊上去。

    文本（``str(exc)``）仍是唯一的对外口径：CLI 原样打印，不因为多了属性而变形。
    """

    def __init__(self, message: str, *, node_id: str | None = None) -> None:
        super().__init__(message)
        self.node_id = node_id


def _iter_references(value: Any):
    """抽出一个值里的全部引用名；写坏的引用当场变成编译错。

    ★ 混排里的每一段也算引用（``"第 {{loop.index}} 项"``）。M127 之前这里只认整串，
    混排要靠 `iter_tags` 另扫一遍方括号，于是「两套语法、两套正则、两处口径」；
    现在语法只有 ``{{…}}`` 一种，扫描也就只有这一处。
    ★ 出现 ``{{`` 却拼不出一个合法路径 ⇒ 报错。这类写法只可能来自手滑（``{{a-b}}``、
    ``{{ }}``），静默当字面量会让人以为引用生效了。
    """
    if is_python_value(value):
        # Py 正文不是引用路径，后续走 AST 的变量/赋值分析，不进 {{}} 扫描。
        return
    if isinstance(value, str):
        match = _REFERENCE.fullmatch(value)
        if match:
            yield match.group(1)
            return
        found = _INLINE.findall(value)
        if found:
            yield from found
            return
        if "{{" in value:
            raise WorkflowCompileError(f"Invalid reference syntax: {value}")
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_references(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_references(item)


def _iter_all_strings(value: Any):
    """连 Py 值也扫出来；普通 `_iter_strings` 刻意跳过 Py 正文。"""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_all_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_all_strings(item)


def _iter_strings(value: Any):
    """展平出一段参数值里的全部字符串（与 `_iter_references` 同一套递归口径）。"""
    if is_python_value(value):
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_strings(item)


def _validate_node_inputs(node: ActionNode, manifest: Any) -> None:
    """编译期校验节点参数的**键集合**，与运行期同口径。

    ★ 为什么要有这条：运行期 `orchestrator` 在取执行器**之前**用
    `Draft202012Validator` 全量校验节点参数（`additionalProperties: false`），
    而编译期过去只 `check_schema`（校验 schema 自身合法），**从不看节点参数**——
    于是「编译通过、第一个节点就 INVALID_INPUT」这种漂移能一路走到运行期。
    `examples/baidu-news-top10` / `search-and-save` 正是这样坏了却没人发现：
    它们的 `browser.navigate` 带 `headless` / `userAgent` / `transport` 三个
    manifest 没声明的键，又缺 required 的 `browserType`。

    ★★ 只查键、**不查值**（类型/枚举/范围留给运行期），这是有意划的界，不是没做完：
    运行期校验的是 `resolve_with_modes` 求值 + python 字段子进程求值**之后**的值，
    静态看到的是另一种东西——
    ① `"{{steps.x.outputs.items}}"` 静态是个字符串，运行期才是 array
       （`examples/windows-desktop` 就靠这个）；
    ② `expr_modes[key] == "python"` 的字段里存的是**Python 源码**（`len(rows)`），
       拿它去对 `integer` 判类型必然误伤（M57 python 模式）；
    ③ 运行期 `INVALID_INPUT` 的错误码/上下文契约要靠「能走到运行期」才验得了。
    「键集合」没有这三处歧义：它不依赖求值，所以静态结论与运行期必然一致。

    ★ required 要**扣掉 `elementRefs` 里的键**：引用模型（M52 S6 / ADR-002）下
    被引用的参数**有意不写进 `with`**，运行期由 `resolve_element_refs` 在 schema 校验
    **之前**换入元素库的路由值（`workflows/xiaohongshu` 的 `browser.input.selector`
    就是这样：`with` 里没有，`elementRefs` 里有）。漏了这条，所有元素引用流程全编译红。
    """
    schema = dict(manifest.input_schema or {})
    properties = dict(schema.get("properties") or {})
    extra_schema = schema.get("additionalProperties")

    unknown = sorted(set(node.with_) - set(properties))
    if unknown and extra_schema is False:
        raise WorkflowCompileError(
            f"Unknown parameter(s) {', '.join(unknown)} for command {manifest.id} "
            f"(node {node.id}): not declared in input_schema"
        )

    provided = set(node.with_) | set(node.element_refs or {})
    required = set(schema.get("required") or ())
    # ADR 0026 S4：`element` 是 `selector` 的替代定位入口（二选一）。被替代的参数**仍留在
    # required 里**——编译期 `missing-required`、卡片摘要、元素引用对账都靠它；这里只是
    # 承认「给了替代者也算满足」，与运行期 `expand_element_inputs` 读同一份声明。
    # 只对 manifest **真的声明了**替代者属性的命令生效（没声明就没入口，不许放行）。
    covered = set(provided)
    for key, alternative in SUBSTITUTED_PARAMS.items():
        if key in required and alternative in properties and alternative in provided:
            covered.add(key)
    missing = sorted(required - covered)
    if missing:
        raise WorkflowCompileError(
            f"Missing required parameter(s) {', '.join(missing)} for command {manifest.id} "
            f"(node {node.id})"
        )


def _iter_action_nodes(node: WorkflowNode):
    """按流程顺序遍历所有 ActionNode（用于别名声明顺序与查重）。"""
    if isinstance(node, ActionNode):
        yield node
        return
    if isinstance(node, SequenceNode | ForEachNode | ForRangeNode | WhileNode):
        for child in node.children:
            yield from _iter_action_nodes(child)
    elif isinstance(node, IfNode):
        for child in node.then + node.otherwise:
            yield from _iter_action_nodes(child)
    elif isinstance(node, TryNode):
        for child in node.children + node.catch:
            yield from _iter_action_nodes(child)
    # BreakNode / ContinueNode / ReturnNode 无子节点


def _validate_alias_declarations(root: WorkflowNode, catalog: CommandCatalog) -> None:
    """校验别名声明本身：保留名占用与重复声明。

    别名存储在扁平作用域 scopes["variables"] 中，后写覆盖前写，因此：
    - 别名占用内置作用域根名（inputs/steps/loop）会静默遮蔽整个作用域；
    - 两个节点声明同名别名会导致先声明者被静默覆盖。
    两者都必须在编译期拦截，避免"能跑但结果错"。

    例外：变量写入命令（manifest x-var-write，如 data.setVar）语义就是"赋值"，
    允许覆盖同名变量（定义 → 修改 → 再读），不参与重复拦截。
    """
    seen: dict[str, str] = {}  # alias -> 首次声明的 node id
    for node in _iter_action_nodes(root):
        if _is_var_write_node(node, catalog):
            # 赋值命令允许同名覆盖；但其 varName 字面量若占用保留名仍属危险。
            manifest = catalog.get(node.command)
            name_field = (manifest.x_var_write or {}).get("field") if manifest else None
            target = node.with_.get(name_field) if name_field else None
            if isinstance(target, str) and target in _RESERVED_ALIAS_ROOTS:
                raise WorkflowCompileError(
                    f"Reserved alias name: {target!r} is a built-in scope root "
                    f"(assigned by node {node.id})"
                )
            continue
        for alias in (node.output_aliases or {}).values():
            if alias in _RESERVED_ALIAS_ROOTS:
                raise WorkflowCompileError(
                    f"Reserved alias name: {alias!r} is a built-in scope root "
                    f"(declared by node {node.id})"
                )
            previous = seen.get(alias)
            if previous is not None:
                raise WorkflowCompileError(
                    f"Duplicate alias: {alias!r} declared by node {previous} and node {node.id}"
                )
            seen[alias] = node.id


def _is_var_write_node(node: ActionNode, catalog: CommandCatalog) -> bool:
    """判断节点是否为变量写入命令（manifest 声明 x-var-write）。"""
    manifest = catalog.get(node.command)
    return bool(manifest and manifest.x_var_write)


def _target_names(target: ast.expr) -> list[str]:
    """赋值目标里的变量名（含解包 ``a, b = ...``）。属性/下标赋值不算声明新变量。"""
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, ast.Tuple | ast.List):
        names: list[str] = []
        for element in target.elts:
            names.extend(_target_names(element))
        return names
    return []


def _python_assigned_names(source: str) -> list[str]:
    """python 模式字段源码里**会被写回流程变量**的名字。

    运行期 ``_evaluate_python_fields`` 把 worker 回传的 ``assignedVariables`` 合并进
    ``scopes.variables``，所以「py 字段里写 ``total = sum(nums)``」等价于该节点声明了
    变量 ``total``，后面的 x-fx 字段可以 ``{{total}}`` 引用（``tests/unit/test_python_expr.py``
    就是这么用的）。

    编译器过去完全不知道这条通道：``_iter_references`` 只认整串引用，混排里的名字
    不校验。现在两种形态都扫，就必须把这条声明也认进来——否则会把**正确工作**的流程
    判红（假红比假绿更消耗信任）。

    只解析不执行（``ast``，不违反 ``FORBIDDEN_CALLS``）。语法错返回空表：运行期会报
    ``SCRIPT_FAILED``，编译期不抢那个错。
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                names.extend(_target_names(target))
        elif isinstance(node, ast.AnnAssign | ast.AugAssign | ast.NamedExpr):
            names.extend(_target_names(node.target))
    return names


def _declared_names(node: ActionNode, catalog: CommandCatalog) -> list[str]:
    """**单个节点自己**声明的变量名，按声明顺序：output_aliases + x-var-write 目标 +
    python 模式字段的赋值目标。

    动态变量名（varName 是引用）静态无法确定，与前向引用判定同口径地跳过。
    """
    names = [alias for alias in (node.output_aliases or {}).values() if alias]
    manifest = catalog.get(node.command)
    var_write = manifest.x_var_write if manifest else None
    if var_write and var_write.get("field"):
        target = node.with_.get(var_write["field"])
        if isinstance(target, str) and target and _INLINE.search(target) is None:
            names.append(target)
    for value in node.with_.values():
        if is_python_value(value) and python_source(value):
            names.extend(_python_assigned_names(python_source(value)))
    return names


# 「网页对象」在模型层没有独立的类型，它就是会话句柄字符串，唯一产出字段名叫这个。
# 判它是不是对象只能看**声明**：只认这一个字段 + `primary`。
SESSION_OUTPUT_FIELD = "sessionId"


def _webpage_aliases(node: ActionNode, catalog: CommandCatalog) -> list[str]:
    """该节点声明的别名里，哪些绑的是**网页对象**。

    三条同时成立才算，每一条在判据里都有反例钉着：

    1. 命令在 ``browser.*`` 命名空间——桌面 ``desktop.attachWindow`` 也产出
       ``sessionId``，但那是**窗口实例**，混进网页对象下拉会让用户选到一个
       浏览器命令根本操作不了的东西；
    2. 该命令声明了 ``x-outputs.sessionId`` 且 ``primary``——只有产出点会这么声明，
       引用类命令连这个字段都没有（2026-12-07 已撤掉 13 条副作用命令的回带）；
    3. 用户给这个字段起了别名——没起名就没有可选的引用；``steps.x.outputs.sessionId``
       自动路径不进下拉，与 ``variableScopes`` 同口径。
    """
    if not str(node.command).startswith("browser."):
        return []
    manifest = catalog.get(node.command)
    if manifest is None:
        return []
    declared = (manifest.x_outputs or {}).get(SESSION_OUTPUT_FIELD) or {}
    if not declared.get("primary") or declared.get("resourceType") != "webPage":
        return []
    alias = (node.output_aliases or {}).get(SESSION_OUTPUT_FIELD) or ""
    return [alias] if alias else []


@dataclass(frozen=True)
class VisibleScope:
    """某个节点上「可引用」的作用域（用户变量 + 词法可见的循环/错误变量）。

    ``variables`` 是**严格在该节点之前**声明的用户变量名（声明顺序、去重）；
    它**不含**该节点自身声明的名字——这正是编译器的口径：``walk()`` 先
    ``validate_refs(node.with_, …)``、之后才登记本节点的别名。

    ``sources`` 是 ``(变量名, 声明它的节点 id)``，只为**界面展示来源**而存在
    （「alpha · 来自 n3」）。它不参与任何判定：可见性只由前三组决定——多一个
    来源条目不会让一个不可见的变量变可见，少一个也不会让它消失。

    ``webpages`` 是 ``variables`` 里那部分**确实是网页对象**的名字，供参数面板把
    `sessionId` 渲染成下拉（影刀口径：网页对象只能选、不能手打）。它同样不是
    独立判定，而是 ``variables`` 的**子集**——判据里有一条钉住这一点，否则会出现
    「下拉里有、编译期说不存在」的分裂。
    """

    variables: tuple[str, ...]
    loop_vars: tuple[str, ...]
    error_vars: tuple[str, ...]
    sources: tuple[tuple[str, str], ...] = ()
    webpages: tuple[str, ...] = ()


def visible_scope(root: WorkflowNode, catalog: CommandCatalog, node_id: str) -> VisibleScope | None:
    """算出 ``node_id`` 这个节点上可见的作用域；节点不存在时返回 ``None``。

    遍历顺序必须与 :meth:`WorkflowCompiler.compile` 的 ``walk()`` **逐条对齐**
    （sequence 顺序 / if 的 then→else / forEach 的 children / try 的 body→catch），
    否则菜单会给出一份「编译器并不这么认为」的可见集。这条约束由
    ``tests/contract/test_variable_scope_visibility.py`` 用编译器当**裁判**逐格钉住
    （能过 = 可见，不能过 = 不可见），实现一旦漂移即红。Web 侧另有一份 JS 实现，
    由 ``scripts/check_scope_visibility.mjs`` 拿**同一张用例表**（
    ``tests/contract/data/scope_visibility_cases.json``）两头对齐。

    ★ 已知的编译器口径（不是本函数的缺陷，是照抄）：then 里声明的变量在 **else** 里
    可见、try 体里声明的在 **catch** 里可见。菜单与它**同口径**，因为维护者
    2026-10-14 拍板「菜单 ⊆ 编译通过，两端口径必须一致」。
    """
    seen: list[str] = []
    sources: list[tuple[str, str]] = []
    webpages: list[str] = []
    hit: VisibleScope | None = None

    def visit(node: WorkflowNode, loop_vars: set[str], error_vars: set[str]) -> None:
        nonlocal hit
        if hit is not None:
            return
        if node.id == node_id:
            ordered = list(dict.fromkeys(seen))
            hit = VisibleScope(
                tuple(ordered),
                tuple(dict.fromkeys(loop_vars)),
                tuple(dict.fromkeys(error_vars)),
                tuple(dict.fromkeys(sources)),
                tuple(dict.fromkeys(webpages)),
            )
            return
        if isinstance(node, ActionNode):
            for name in _declared_names(node, catalog):
                seen.append(name)
                sources.append((name, node.id))
            webpages.extend(_webpage_aliases(node, catalog))
            return
        if isinstance(node, SequenceNode | WhileNode):
            for child in node.children:
                visit(child, loop_vars, error_vars)
        elif isinstance(node, IfNode):
            for child in node.then:
                visit(child, loop_vars, error_vars)
            for child in node.otherwise:
                visit(child, loop_vars, error_vars)
        elif isinstance(node, ForEachNode | ForRangeNode | ForEachElementNode):
            child_vars = loop_vars | {node.item_var}
            for child in node.children:
                visit(child, child_vars, error_vars)
        elif isinstance(node, TryNode):
            for child in node.children:
                visit(child, loop_vars, error_vars)
            catch_vars = error_vars | {node.error_var}
            for child in node.catch:
                visit(child, loop_vars, catch_vars)
        # BreakNode / ContinueNode / ReturnNode 无子节点

    visit(root, set(), set())
    return hit


def _collect_output_aliases(node: WorkflowNode, catalog: CommandCatalog) -> set[str]:
    """遍历整棵 workflow 树，收集所有声明的变量名（供前向引用判定）。

    包含两类：output_aliases 的别名值，以及变量写入命令（x-var-write）中
    varName 为字面量时声明的变量名。动态变量名（varName 为引用）无法静态确定。
    """
    found: set[str] = set()

    def visit(n: WorkflowNode) -> None:
        if isinstance(n, ActionNode):
            found.update(_declared_names(n, catalog))
        elif isinstance(n, SequenceNode | ForEachNode | ForRangeNode | WhileNode):
            for child in n.children:
                visit(child)
        elif isinstance(n, IfNode):
            for child in n.then + n.otherwise:
                visit(child)
        elif isinstance(n, TryNode):
            for child in n.children + n.catch:
                visit(child)
        # BreakNode / ContinueNode / ReturnNode 无子节点

    visit(node)
    return found


class WorkflowCompiler:
    def __init__(self, catalog: CommandCatalog):
        self.catalog = catalog

    def compile(self, workflow: Workflow, granted_capabilities: set[str]) -> ExecutionPlan:
        # ★ 编译期降糖（ADR 0026 §P）：用户态单卡 → sequence(getElements + 遍历)。
        # 必须在所有校验之前——walk 看到展开后的树，生成的查询节点、其 selector 引用、
        # 以及 items → steps.<gen>.outputs.elements 都走同一套既有校验，零特例。
        # 磁盘上的 workflow 不变；只有 ExecutionPlan.workflow 是展开后的内存树。
        try:
            workflow = desugar_workflow(workflow)
        except ValueError as exc:
            # 降糖期的 selector 校验错误带「节点 id」，转成编译错让 UI 能画到卡片上。
            raise WorkflowCompileError(str(exc)) from exc
        node_ids: set[str] = set()
        step_ids: set[str] = set()
        output_aliases: set[str] = set()  # 前序已声明的 output_aliases（全局顺序收集）
        all_output_aliases = set(_collect_output_aliases(workflow.root, self.catalog))
        required: set[str] = set()
        checked_schemas: set[str] = set()

        # 别名声明本身先校验（保留名 / 重复），失败即拒绝整份 workflow。
        _validate_alias_declarations(workflow.root, self.catalog)

        # 流程 inputs 声明本身也要校验（M26 S1）：名字必须能被 {{inputs.<名>}} 引用，
        # 且不得占用内置作用域根名——否则声明在册但永远引用不上，属「能跑但结果错」。
        # 放在引用校验之前：先保证声明合法，再看引用是否落在声明里。
        try:
            validate_declaration(workflow.inputs)
        except InputDeclarationError as exc:
            raise WorkflowCompileError(f"Invalid workflow inputs declaration: {exc}") from exc

        def check_reference(
            reference: str,
            loop_vars: set[str],
            error_vars: set[str],
            own_names: set[str],
            *,
            in_loop: bool = False,
        ) -> None:
            """校验**一个**引用路径。``own_names`` = 当前节点自己声明的变量名。

            判定次序（改动前请先读 `visible_scope` 的说明）：
            已可见 → **自身声明** → 更靠后声明 → 词法可见的 error_var → 不可用。
            「自身声明」必须排在「更靠后声明」**之前**，否则自引用会报成
            「declared later」（文案误导）；又必须排在「已可见」**之后**，
            否则 ``v = {{v}}``（读自己写入目标的旧值）这类合法写法会被误判。

            ★ 整串引用 ``{{x}}`` 与混排里的 ``{{x}}`` 共用本函数：语法只有一种，作用域
            口径也就只有一份；否则「混排能编译过、整串不能」这种事没有道理可讲。
            """
            method_match = _METHOD_REFERENCE.fullmatch("{{" + reference + "}}")
            if method_match:
                owner, method = method_match.groups()
                # 编译期不知道变量类型（引用不校验类型），只看「这套方法有没有在任何类型上声明过」；
                # 类型不匹配留到运行期（`string.len` 传非字符串会明确报错）。
                if (
                    method_declaration("webPage", method) is None
                    and method_declaration("string", method) is None
                ):
                    raise WorkflowCompileError(f"Unsupported reference method: {method}")
                reference = owner
            root, *parts = reference.split(".")
            if root == "inputs":
                if not parts or parts[0] not in workflow.inputs:
                    raise WorkflowCompileError(f"Unknown workflow input reference: {reference}")
            elif root == "steps":
                # 运行期 scopes["steps"][id] = {value, outputs, effects, diagnostics}，
                # 用户输出一律在 outputs 一层下；简写 steps.<id>.<键> 编译放行会到运行期
                # 才炸 INVALID_REFERENCE，所以形状在这里收严。
                if len(parts) < 3 or parts[1] != "outputs":
                    raise WorkflowCompileError(
                        "Step references must use steps.<id>.outputs.<key>: "
                        f"{reference}"
                    )
                if parts[0] not in step_ids:
                    raise WorkflowCompileError(f"Unknown or forward step reference: {reference}")
            elif root == "loop":
                if not parts or (
                    parts[0] not in loop_vars and not (in_loop and parts[0] == "index")
                ):
                    raise WorkflowCompileError(f"Unknown loop reference: {reference}")
            elif root in output_aliases:
                # {{alias}} 或 {{alias.field}} — 前序已声明的 output_alias 变量
                pass
            elif root in own_names:
                # 变量就由**当前节点自己**声明 → 引用它必然取不到（赋值还没发生）
                raise WorkflowCompileError(
                    f"Self variable reference (declared by this node): {reference}"
                )
            elif root in all_output_aliases:
                # 变量在流程更靠后节点才声明 → 前向引用
                raise WorkflowCompileError(
                    f"Forward variable reference (declared later): {reference}"
                )
            elif root in error_vars:
                # 词法可见的 catch error_var：{{err}} 或 {{err.field}}
                pass
            else:
                # 作用域外的裸变量名 / error_var 越界 / 未声明变量 / 未知根
                raise WorkflowCompileError(f"Unsupported reference root: {reference}")

        def validate_refs(
            value: Any,
            loop_vars: set[str],
            error_vars: set[str],
            own_names: set[str],
            *,
            in_loop: bool = False,
        ) -> None:
            """校验表达式位（条件 / items / return / forRange）里的引用。

            这些位置没有胶囊，能写的就是**整格一个引用**或一个字面值：混排在这里会
            原样输出字面量（运行期 `resolve` 只认整串），所以直接报错，不留静默口子。
            """
            for text in _iter_strings(value):
                if (
                    _REFERENCE.fullmatch(text) is None
                    and _METHOD_REFERENCE.fullmatch(text) is None
                    and _REFERENCE_TOKEN.search(text)
                ):
                    raise WorkflowCompileError(
                        f"这里只支持整格引用，不能与文本混排：{text}"
                    )
            for reference in _iter_references(value):
                check_reference(reference, loop_vars, error_vars, own_names, in_loop=in_loop)

        def validate_field_refs(
            node: ActionNode,
            manifest: Any,
            loop_vars: set[str],
            error_vars: set[str],
            own_names: set[str],
            *,
            in_loop: bool = False,
        ) -> None:
            """参数值的引用校验：整串引用任何字段都能写，混排只允许 ``x-fx`` 字段。

            ★ 非 x-fx 字段的混排过去是**静默按字面**——`browser.navigate.url` 里拼一句
            查询参数，编得过、跑起来发出去的却是字面量，用户只能靠抓包发现。``{{…}}``
            只可能由「插入变量」写出来，出现就说明他确实想引用 ⇒ 这里直接报编译错。
            ★ 错误里带**字段名与节点 id**：引用类错误来自 `check_reference` 深处，那里
            拿不到字段，不兜一层就只能看到一句「Unsupported reference root」。
            """
            properties = dict((manifest.input_schema or {}).get("properties") or {})
            for key, value in node.with_.items():
                declared = declared_capabilities(dict(properties.get(key) or {}))
                caps = declared
                for text in _iter_all_strings(value):
                    if is_python_value(text):
                        if not caps["x-python"]:
                            raise WorkflowCompileError(
                                f"参数 `{key}`（节点 {node.id}）的控件不支持 Python 表达式"
                            )
                        try:
                            ast.parse(python_source(text))
                        except SyntaxError as exc:
                            raise WorkflowCompileError(
                                f"参数 `{key}`（节点 {node.id}）的 Python 表达式语法错：{exc.msg}"
                            ) from exc
                        continue
                    whole = _REFERENCE.fullmatch(text) or _METHOD_REFERENCE.fullmatch(text)
                    if whole:
                        try:
                            check_reference(
                                whole.group(1), loop_vars, error_vars, own_names, in_loop=in_loop
                            )
                        except WorkflowCompileError as exc:
                            raise WorkflowCompileError(
                                f"参数 `{key}`（节点 {node.id}）：{exc}"
                            ) from exc
                        continue
                    found = [
                        match.group("method") or match.group("path")
                        for match in _REFERENCE_TOKEN.finditer(text)
                    ]
                    if not found:
                        if "{{" in text:
                            raise WorkflowCompileError(
                                f"参数 `{key}`（节点 {node.id}）的引用写法不对：{text}"
                            )
                        continue
                    if not declared.get("x-fx"):
                        raise WorkflowCompileError(
                            f"参数 `{key}`（节点 {node.id}）不支持变量与文本混排："
                            "要么整格只填一个引用，要么换到声明了 x-fx 的字段"
                        )
                    for reference in found:
                        try:
                            check_reference(
                                reference, loop_vars, error_vars, own_names, in_loop=in_loop
                            )
                        except WorkflowCompileError as exc:
                            raise WorkflowCompileError(
                                f"参数 `{key}`（节点 {node.id}）：{exc}"
                            ) from exc

        def walk(
            node: WorkflowNode,
            loop_vars: set[str],
            error_vars: set[str] | None = None,
            in_loop: bool = False,
        ) -> None:
            """遍历校验，顺手给错误补上**归属节点**。

            引用类错误从 `check_reference` 深处抛出，那里拿不到 node —— 与其给 5 处
            raise 逐个加参数，不如在遍历上下文兜一层：「错误发生在谁的子树里就归谁」。
            下层已归好（非 None）的不覆盖，所以递归时归到的是最深的那个节点。
            这条是界面「错误画到卡片上」的唯一来源，别在别处再拼一份节点名文本。
            """
            try:
                _walk(node, loop_vars, error_vars, in_loop)
            except WorkflowCompileError as exc:
                if exc.node_id is None:
                    exc.node_id = node.id
                raise

        def _walk(
            node: WorkflowNode,
            loop_vars: set[str],
            error_vars: set[str] | None = None,
            in_loop: bool = False,
        ) -> None:
            error_vars = error_vars or set()
            if node.id in node_ids:
                raise WorkflowCompileError(f"Duplicate node id: {node.id}")
            node_ids.add(node.id)

            if isinstance(node, ActionNode):
                if node.command in _CONTROL_TYPES:
                    raise WorkflowCompileError(f"Control flow cannot be a command: {node.command}")
                manifest = self.catalog.get(node.command)
                if manifest is None:
                    raise WorkflowCompileError(f"Unknown command: {node.command}")
                own_names = set(_declared_names(node, self.catalog))
                validate_field_refs(
                    node, manifest, loop_vars, error_vars, own_names, in_loop=in_loop
                )
                if node.retry_count > 0 and manifest.effect.replay == ReplayPolicy.UNSAFE:
                    raise WorkflowCompileError(
                        f"Unsafe replay command cannot be retried: {manifest.id}"
                    )
                if node.command not in checked_schemas:
                    Draft202012Validator(manifest.input_schema).check_schema(manifest.input_schema)
                    checked_schemas.add(node.command)
                # schema 自身合法之后，再看节点参数的**键集合**是否满足它。
                # 值不在这里判：运行期校验的是求值后的结果，静态看不到（见函数 docstring）。
                _validate_node_inputs(node, manifest)
                required.update(manifest.capabilities)
                step_ids.add(node.id)
                # 本节点声明的变量：output_aliases + 变量写入命令的字面量 varName
                # （varName 是引用时静态无法确定，跳过）。**唯一来源是
                # `_declared_names`**——`validate_refs` 的「自身声明」判定与
                # `visible_scope` 的可见集都读它，三处不得各写一份。
                output_aliases.update(_declared_names(node, self.catalog))
                return

            if isinstance(node, SequenceNode):
                for child in node.children:
                    walk(child, loop_vars, error_vars, in_loop)
            elif isinstance(node, IfNode):
                validate_refs(
                    node.condition.model_dump(), loop_vars, error_vars, set(), in_loop=in_loop
                )
                for child in node.then:
                    walk(child, loop_vars, error_vars, in_loop)
                for child in node.otherwise:
                    walk(child, loop_vars, error_vars, in_loop)
            elif isinstance(node, ForEachNode):
                validate_refs(node.items, loop_vars, error_vars, set(), in_loop=in_loop)
                child_vars = loop_vars | {node.item_var}
                for child in node.children:
                    walk(child, child_vars, error_vars, True)
            elif isinstance(node, ForEachElementNode):
                # 相似元素循环：items 整格引用前置 getElements.elements（ADR 0026 S3）。
                # 和其它表达式位一样只认整格/字面，混排会静默变字面量 ⇒ 立即报错。
                validate_refs(node.items, loop_vars, error_vars, set(), in_loop=in_loop)
                # ADR 0026 / S7.4：起止索引也允许整格引用（如列表长度），同口径校验。
                validate_refs(node.start_index, loop_vars, error_vars, set(), in_loop=in_loop)
                validate_refs(node.end_index, loop_vars, error_vars, set(), in_loop=in_loop)
                child_vars = loop_vars | {node.item_var}
                for child in node.children:
                    walk(child, child_vars, error_vars, True)
            elif isinstance(node, ForRangeNode):
                for bound in (node.start, node.end, node.step):
                    validate_refs(bound, loop_vars, error_vars, set(), in_loop=in_loop)
                child_vars = loop_vars | {node.item_var}
                for child in node.children:
                    walk(child, child_vars, error_vars, True)
            elif isinstance(node, WhileNode):
                validate_refs(
                    node.condition.model_dump(), loop_vars, error_vars, set(), in_loop=in_loop
                )
                for child in node.children:
                    walk(child, loop_vars, error_vars, True)
            elif isinstance(node, BreakNode | ContinueNode):
                if not in_loop:
                    raise WorkflowCompileError(
                        f"{node.type} node {node.id} must be inside a loop"
                    )
            elif isinstance(node, TryNode):
                for child in node.children:
                    walk(child, loop_vars, error_vars, in_loop)
                catch_error_vars = error_vars | {node.error_var}
                for child in node.catch:
                    walk(child, loop_vars, catch_error_vars, in_loop)
            elif isinstance(node, ReturnNode):
                validate_refs(node.value, loop_vars, error_vars, set(), in_loop=in_loop)

        walk(workflow.root, set(), set())
        denied = required - granted_capabilities
        if denied:
            raise WorkflowCompileError(f"Missing capabilities: {', '.join(sorted(denied))}")
        return ExecutionPlan(
            workflow=workflow,
            catalog_digest=self.catalog.digest,
            required_capabilities=frozenset(required),
        )
