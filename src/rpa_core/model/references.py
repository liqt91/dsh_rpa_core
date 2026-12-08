"""变量引用语法的**唯一事实源**：``{{名}}`` / ``{{名.子路径}}``。

为什么单独一个模块：这套语法有四类消费者，分处能力层两端——

* 运行期求值：``runtime/resolver.py``（整串引用保类型 / 混排拼文本）；
* 编译期校验：``compiler/compiler.py``（引用可见性 + 混排能力）；
* 改名联动：``model/ref_rename.py``；
* 编辑器胶囊：``apps/editor/gui/src/main.js`` 的 ``REF_SPLIT_RE``（同形正则）。

各写一份正则就是「菜单说能用、编译说不行」的经典漂移源，所以正则只有这一份。
放在 ``model`` 包而不是任何一侧，是为了避开 ``compiler → runtime`` 的循环导入
（``runtime/__init__`` 会拉起 orchestrator，而 orchestrator 依赖 compiler）。
本模块只依赖 ``re``，不引入任何上层包。

★★ 定界符为什么是 ``{{…}}``，而不是 ``${…}`` 或 ``[…]``（M127，别再改回去）：

* ``${…}`` 是**用户会手打**的形态（shell、JS 模板串、各种工具的插值）。参数框里
  手打的文字必须保持字面量——变量引用只能由「插入变量」产生，所以语法上必须有一个
  「只有插入器会写出来」的形态。``${…}`` 做不到：同一份字符串里，运行期无法区分
  「手打」与「插入」，除非再加一层转义。
* ``[…]`` 与 CSS 属性选择器（``a[title]``）、数组下标（``arr[0]``）撞车——120 个
  声明了 ``x-fx`` 的字段里有 21 个是 ``selector``，用户写一句 ``a[title]`` 就会被
  当成变量名。

手打 ``{{x}}`` 也算引用（它是显式语法，不是约定）；``${x}`` 则是纯文本，编辑器不碰、
运行期不解析，``executeScript`` 里的 JS 模板串因此天然安全。
"""

from __future__ import annotations

import re
from typing import Any

# 标识符段的事实源：`\w` 默认按 Unicode 解释（中文/日文等字母可入名），
# `[^\W\d]` = 字母或下划线、但不能以数字开头；点号留给引用路径分隔符。
# Python 侧一律从这里派生，别再各自写 `[A-Za-z_]\w*`（改名/校验会分叉）。
IDENTIFIER = r"[^\W\d]\w*"
_PATH = IDENTIFIER + r"(?:\." + IDENTIFIER + r")*"

# 整串即一个引用：这是「保留原类型」的唯一形态（array/object/integer 字段靠它）。
REFERENCE_PATTERN = r"\A\{\{(" + _PATH + r")\}\}\Z"
REFERENCE_RE = re.compile(REFERENCE_PATTERN)

# 文本里出现的引用：与上者同一份路径文法，只差锚定。混排拼接走这条。
INLINE_REFERENCE_PATTERN = r"\{\{(" + _PATH + r")\}\}"
INLINE_REFERENCE_RE = re.compile(INLINE_REFERENCE_PATTERN)

# 方法胶囊是独立文法：只允许「对象.零参方法()」。括号里放表达式、私有属性或
# 额外参数都不是引用；不应被当成普通变量路径静默放过。
_METHOD_REFERENCE_PATTERN = r"\{\{(" + _PATH + r")\.(" + IDENTIFIER + r")\(\)\}\}"
METHOD_REFERENCE_RE = re.compile(_METHOD_REFERENCE_PATTERN)
REFERENCE_TOKEN_RE = re.compile(
    r"\{\{(?:(?P<method>" + _PATH + r"\." + IDENTIFIER + r"\(\))|(?P<path>" + _PATH + r"))\}\}"
)


def has_refs(value: Any) -> bool:
    """文本里是否含引用（整串或混排都算）。

    编辑器用它决定「这格要不要按表达式存」，保存层用它决定「不做类型强转」；
    两边必须是同一份判据，否则会出现「界面显示是引用、存盘却按字面整型解析」。
    """
    if not isinstance(value, str) or (value.startswith("{{py:") and value.endswith("}}")):
        return False
    return REFERENCE_TOKEN_RE.search(value) is not None


def iter_refs(value: Any):
    """递归抽出一段输入里的全部引用名（``{{a.b}}`` → ``a.b``）。

    混排里的每一段都会抽出来：``"第 {{loop.index}} 项：{{row}}"`` → ``loop.index``、
    ``row``。编译期靠它做可见性校验。
    """
    if isinstance(value, str):
        if value.startswith("{{py:") and value.endswith("}}"):
            return
        for match in REFERENCE_TOKEN_RE.finditer(value):
            yield match.group("method") or match.group("path")
    elif isinstance(value, list):
        for item in value:
            yield from iter_refs(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from iter_refs(item)
