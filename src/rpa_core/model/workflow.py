from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from rpa_core.model.references import IDENTIFIER

# 用户变量名（循环项 / 错误对象 / 输出别名）与引用文法同源：Unicode 字母/下划线开头，
# 不含点号（点号是 {{...}} 的路径分隔符）。定义与引用必须同口径，否则「能定义引用不到」。
VAR_NAME_PATTERN = r"^" + IDENTIFIER + r"$"


class NodeBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    comment: str | None = Field(
        default=None,
        alias="_comment",
        max_length=500,
        description="节点级中文用途注释；仅供编辑器与诊断展示，不进入命令参数",
    )


class ActionNode(NodeBase):
    type: Literal["action"] = "action"
    command: str
    with_: dict[str, Any] = Field(default_factory=dict, alias="with")
    output_aliases: dict[str, str] = Field(
        default_factory=dict,
        description="输出字段别名，如 {\"sessionId\": \"web\"}，后续可用 {{web}} 引用",
    )
    timeout_seconds: float | None = Field(default=None, gt=0, le=3600)
    retry_count: int = Field(default=0, ge=0, le=10)
    retry_backoff_seconds: float = Field(default=0.1, ge=0, le=60)
    retry_backoff_max_seconds: float = Field(default=5, ge=0, le=300)
    element_refs: dict[str, str] | None = Field(
        default=None,
        alias="elementRefs",
        description=(
            "元素引用（M46/B1 引用模型，与影刀同构）：参数键 → 元素库元素名。"
            "M52 S6 起为**唯一真值源**：被引用的参数**不再在 `with` 里留值快照**，"
            "运行期从流程 elements/ 目录解析最新定位值；解析不到即 `ELEMENT_REF_MISSING` 硬失败"
        ),
    )

    @model_validator(mode="after")
    def _reject_snapshot_alongside_element_ref(self) -> "ActionNode":
        """M52 S6 硬切：被元素引用的参数**不允许**同时带值快照。

        早先每个元素参数是**双写**（值进 `with`、引用进 `elementRefs`，快照只为
        「元素缺失时回落」而留）。两份真值就是「选了元素、selector 却没落进节点」
        这类事故的土壤，故按维护者 2026-10-12 拍板去掉快照：**引用就是引用**。
        早于本切点的流程文件同时带两者，这里**直接报错**而不静默迁移（维护者选「硬切」）。
        """
        refs = self.element_refs or {}
        clashes = sorted(key for key in refs if key in self.with_)
        if clashes:
            names = "、".join(f"`{key}`" for key in clashes)
            raise ValueError(
                f"参数 {names} 同时有值快照与元素引用（旧版双写数据）；"
                "元素引用即唯一真值——请删掉该参数的值，或重新插入元素"
            )
        return self


class SequenceNode(NodeBase):
    type: Literal["sequence"] = "sequence"
    children: list["WorkflowNode"]


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["eq", "ne", "gt", "gte", "lt", "lte", "contains", "truthy"]
    left: Any
    right: Any = None


class IfNode(NodeBase):
    type: Literal["if"] = "if"
    condition: Condition
    then: list["WorkflowNode"]
    otherwise: list["WorkflowNode"] = Field(default_factory=list, alias="else")


class ForEachNode(NodeBase):
    type: Literal["forEach"] = "forEach"
    items: Any
    item_var: str = Field(default="item", pattern=VAR_NAME_PATTERN)
    children: list["WorkflowNode"]


class ForRangeNode(NodeBase):
    type: Literal["forRange"] = "forRange"
    start: Any = 0
    end: Any = 10
    step: Any = 1
    item_var: str = Field(default="i", pattern=VAR_NAME_PATTERN)
    children: list["WorkflowNode"] = Field(default_factory=list)


class ForEachElementNode(NodeBase):
    """相似元素循环（ADR 0026 / S3、§P，对标影刀 ``web.element.foreach_element``）。

    ★ 新形态（§P）：节点**自带** ``selector``——对标影刀「先选相似元素选择器、进循环
    查命中集逐项给 loop_item」，一张卡就是完整语义，不再手工前置一个 getElements。
    编译期由 ``compiler/desugar.py`` 展开成
    ``sequence(getElements(selector) → 本节点(items=输出))``；编排器/运行时拿到的是
    展开后的树，无需 import executors（避免 COM 初始化）。

    selector 二选一（与 ActionNode 的 ref-only 契约同款）：
    * ``selector``：字面 CSS 串或整格 ``{{引用}}``；
    * ``element_refs["selector"]``：元素资产名——**唯一真值源**，此时 with 侧不留值。

    每轮的 ``{{loop.<item_var>}}`` 是 ElementValue（见 ``model/element_value.py``），
    可整格喂给 ``browser.click`` / ``browser.getText`` 的 ``element`` 参数。

    ``items`` 是**降糖内部字段**：用户不写，编译期填入
    ``{{steps.<generated>.outputs.elements}}``。手写只有 items、没有 selector 的旧节点
    由模型硬拒（开发期硬切、不做前向兼容）。

    ★ 刻意**没有** ``operation`` 开关：影刀的 element/text/value/href/html/attr 是同一个
    指令上的"取什么"，但我们的 getElements 只产 `elements`（元素对象），文本读取由
    ``queryAll`` / ``getText`` 承担。留一个没有产出源的枚举＝假开关（勾了不生效），
    所以这里把契约写硬：**items 必须是元素对象列表，混入非元素项即硬失败**。
    想遍历文本列表用 ``forEach``——那是另一条积分明、已有上游的路。
    """

    type: Literal["forEachElement"] = "forEachElement"
    selector: str = ""
    element_refs: dict[str, str] | None = Field(
        default=None,
        alias="elementRefs",
        description="元素资产引用（selector → 元素名）；ref-only，与 selector 字面串二选一",
    )
    items: Any = None
    item_var: str = Field(default="el", pattern=VAR_NAME_PATTERN)
    # ADR 0026 / S7.4：对标影刀循环相似元素高级参数——0 基、含结束位置、-1 末项。
    # 用 Any 而不是 int：和 ForRangeNode 的 start/end 一样允许整格引用（如 {{steps.n.count}}）。
    start_index: Any = 0
    end_index: Any = -1
    children: list["WorkflowNode"] = Field(default_factory=list)

    # ★ 空 selector 的合法性与「二选一」在**编译期**校验（desugar），不在模型层：
    # 编辑器插入节点时 selector 本来就空（用户还没填），模型层硬拒会让空白卡片
    # 无法落盘。「能编译」才要求 selector，与「能编辑」是两件事。


class WhileNode(NodeBase):
    type: Literal["while"] = "while"
    condition: Condition
    max_iterations: int = Field(default=1000, ge=1, le=100000)
    children: list["WorkflowNode"] = Field(default_factory=list)


class BreakNode(NodeBase):
    type: Literal["break"] = "break"


class ContinueNode(NodeBase):
    type: Literal["continue"] = "continue"


class TryNode(NodeBase):
    type: Literal["try"] = "try"
    children: list["WorkflowNode"]
    catch: list["WorkflowNode"] = Field(default_factory=list)
    error_var: str = Field(default="error", pattern=VAR_NAME_PATTERN)


class ReturnNode(NodeBase):
    type: Literal["return"] = "return"
    value: Any = None


type WorkflowNode = Annotated[
    ActionNode
    | SequenceNode
    | IfNode
    | ForEachNode
    | ForRangeNode
    | ForEachElementNode
    | WhileNode
    | BreakNode
    | ContinueNode
    | TryNode
    | ReturnNode,
    Field(discriminator="type"),
]


def _aliased_field_names() -> dict[str, str]:
    """收集「Python 字段名 → JSON 别名」不一致的键（含子类，按类树遍历不写死）。"""
    found: dict[str, str] = {}
    todo = [NodeBase]
    while todo:
        cls = todo.pop()
        todo.extend(cls.__subclasses__())
        for name, field in cls.model_fields.items():
            if field.alias and field.alias != name:
                found[name] = field.alias
    return found


# 手写流程最容易踩的坑：JSON 里写成 Python 字段名（`with_` / `element_refs`
# / `otherwise`）。pydantic 的 JSON 快路径会把这些键当「已知但可忽略」丢掉（详见
# `cli._load_workflow`），所以加载侧改走 dict 校验 + 用这张表把正确别名写进报错。
ALIASED_FIELD_NAMES: dict[str, str] = _aliased_field_names()


class Workflow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
    name: str
    inputs: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: float = Field(default=3600, gt=0, le=86400)
    root: WorkflowNode


SequenceNode.model_rebuild()
IfNode.model_rebuild()
ForEachNode.model_rebuild()
ForRangeNode.model_rebuild()
ForEachElementNode.model_rebuild()
WhileNode.model_rebuild()
TryNode.model_rebuild()
Workflow.model_rebuild()
