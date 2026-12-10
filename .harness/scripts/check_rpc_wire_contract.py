"""RPC 线上参数契约：main.js 里每一处 ``ppx.call('rpa.X', {...})`` 的参数键，
必须能按 api.py 的 handler 签名**绑定**（桥层 ``inspect.signature.bind`` 是严格匹配）。

2026-11-12 真机事故：前端发 ``{path, captureId}``，后端参数叫 ``capture_id``，
桥层回 INVALID_PARAMS ⇒ ``ppx.call`` 抛异常 ⇒ 前端轮询的 catch 静默收尾——
捕获明明已经 ``result_received`` 并暂存，用户却看不到编辑框、资产也没新增。
当时所有判据都绿：Python 测试用 snake_case 直连 handler、DOM shim 用假 ``ppx``——
**没有一条走「真实参数名」这条路**。本检查就是那道缺的闸：静态抽取
``ppx.call('字面量方法', {字面量对象})`` 的顶层键，与 AST 解析出的签名做
「键 ⊆ 参数 且 必填参数 ⊆ 键」的双向校验。动态方法/动态参数的调用单列计数、
不强判（它们的键在运行期才有意义）。
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "apps" / "editor" / "api" / "api.py"
MAIN = ROOT / "apps" / "editor" / "gui" / "src" / "main.js"
# M118 起编辑器不止一个前端入口：管理后台（console.js + console/*.js）与信息板
# （boards/panel.js）也发 RPC。只扫 main.js 的话，这些文件里参数键写错（camelCase /
# snake_case 漂移）会一路绿灯到运行时才炸——那正是本判据要拦的事。
FRONTEND_SOURCES = [
    MAIN,
    ROOT / "apps" / "editor" / "gui" / "src" / "console.js",
    *sorted((ROOT / "apps" / "editor" / "gui" / "src" / "console").glob("*.js")),
    *sorted((ROOT / "apps" / "editor" / "gui" / "src" / "boards").glob("*.js")),
]
XHS_BRIDGE = ROOT / "apps" / "xhs-workbench" / "src" / "ppx_bridge.py"
XHS_INDEX = ROOT / "apps" / "xhs-workbench" / "static" / "index.html"


def _func_signature(node: ast.FunctionDef) -> dict:
    args = node.args
    names = [a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs)]
    with_default: set[str] = set()
    if args.defaults:  # ★ args.args[-0:] 是全表不是空表，必须先判空
        with_default = {a.arg for a in args.args[-len(args.defaults):]}
    with_default |= {
        a.arg
        for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True)
        if d is not None
    }
    return {
        "params": set(names),
        "required": set(names) - with_default,
        "varkw": args.kwarg is not None,
    }


def _misplaced_decorators() -> list[str]:
    """@api_method 挂到了「不该是入口」的函数上：私有函数，或名字与方法对不上。

    2026-12-10 真机事故：在 ``@api_method("rpa.bootstrap")`` 与 ``def bootstrap`` 之间
    插入新的模块级函数后，装饰器被挂到了那个新函数上，``bootstrap`` 反而没注册。
    前端 ``ppx.call('rpa.bootstrap')`` 零参数 ⇒ 桥层 ``signature.bind`` 抛
    ``INVALID_PARAMS: missing a required argument``，编辑器起手就红。

    参数契约检查只在「调用方参数不够」时才报；真有调用方凑够参数时两侧都"对"，
    所以还要一条与调用点无关的结构判据：**RPC 方法尾段的 snake_case 必须落在函数名
    尾部**（``rpa.listRuns`` ↔ ``list_runs_rpc`` 这类 ``_rpc`` 后缀是既有惯例）。
    """
    tree = ast.parse(API.read_text(encoding="utf-8"))
    problems: list[str] = []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        for deco in node.decorator_list:
            if not (
                isinstance(deco, ast.Call)
                and isinstance(deco.func, ast.Name)
                and deco.func.id == "api_method"
                and deco.args
                and isinstance(deco.args[0], ast.Constant)
                and isinstance(deco.args[0].value, str)
            ):
                continue
            method = deco.args[0].value
            if node.name.startswith("_"):
                problems.append(f"{method} 挂在私有函数 {node.name} 上")
                continue
            tail = _snake(method.rsplit(".", 1)[-1])
            if not node.name.removesuffix("_rpc").endswith(tail):
                problems.append(
                    f"{method} 挂在 {node.name} 上（名字与方法尾段 {tail} 对不上）"
                )
    return problems


_CAMEL_BOUNDARY = re.compile(r"(?<!^)(?=[A-Z])")


def _snake(name: str) -> str:
    """``listRuns`` → ``list_runs``（比较用，不求完整命名风格转换）。"""
    return _CAMEL_BOUNDARY.sub("_", name).lower()


def _api_signatures() -> dict[str, dict]:
    """@api_method("rpa.X") / @api_method("studio.X") → {参数名集合, 必填集合, 有 **kwargs}。"""
    tree = ast.parse(API.read_text(encoding="utf-8"))
    table: dict[str, dict] = {}
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        for deco in node.decorator_list:
            if not (
                isinstance(deco, ast.Call)
                and isinstance(deco.func, ast.Name)
                and deco.func.id == "api_method"
                and deco.args
                and isinstance(deco.args[0], ast.Constant)
                and isinstance(deco.args[0].value, str)
            ):
                continue
            table[deco.args[0].value] = _func_signature(node)
    return table


def _xhs_signatures() -> dict[str, dict]:
    """从 apps/xhs-workbench/src/ppx_bridge.py 解析 xhs.* / studio.* 适配签名。"""
    if not XHS_BRIDGE.is_file():
        return {}
    tree = ast.parse(XHS_BRIDGE.read_text(encoding="utf-8"))
    funcs = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    xhs_fn = funcs.get("_xhs_methods")
    if xhs_fn is None:
        return {}
    table: dict[str, dict] = {}
    for node in ast.walk(xhs_fn):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values, strict=True):
                if (
                    isinstance(k, ast.Constant)
                    and isinstance(k.value, str)
                    and isinstance(v, ast.Name)
                    and v.id in funcs
                ):
                    table[k.value] = _func_signature(funcs[v.id])
    return table


# -- main.js 静态抽取（够用即可：字符串/模板/括号配平，不追求完整 JS 语法） ------

_WS = " \t\r\n"


def _skip_ws(text: str, i: int) -> int:
    while i < len(text) and text[i] in _WS:
        i += 1
    return i


def _skip_string(text: str, i: int) -> int:
    quote = text[i]
    i += 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == quote:
            return i + 1
        i += 1
    raise AssertionError(f"main.js 字符串没闭合（offset {i}）")


def _find_matching(text: str, open_pos: int) -> int:
    """从 ``{`` 位置找配平的 ``}``，返回 ``}`` 的**下一个**位置。"""
    depth = 0
    i = open_pos
    while i < len(text):
        c = text[i]
        if c in "'\"":
            i = _skip_string(text, i)
            continue
        if c == "`":
            i = _skip_template(text, i)
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise AssertionError(f"main.js 括号没配平（offset {open_pos}）")


def _skip_template(text: str, i: int) -> int:
    i += 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == "`":
            return i + 1
        if text.startswith("${", i):
            i = _find_matching(text, i + 1)
            continue
        i += 1
    raise AssertionError("main.js 模板字符串没闭合")


def _read_string(text: str, i: int) -> tuple[str, int]:
    end = _skip_string(text, i)
    return text[i + 1 : end - 1], end


def _read_object(text: str, i: int) -> tuple[str, int]:
    end = _find_matching(text, i)
    return text[i + 1 : end - 1], end


def _skip_value(body: str, i: int) -> int:
    """跳过一个值，停在顶层 ``,`` 或本层 ``}`` 前。"""
    depth = 0
    while i < len(body):
        c = body[i]
        if c in "'\"":
            i = _skip_string(body, i)
            continue
        if c == "`":
            i = _skip_template(body, i)
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                return i
            depth -= 1
        elif c == "," and depth == 0:
            return i
        i += 1
    return i


_KEY = re.compile(r"[A-Za-z_$][\w$]*")


def _top_keys(body: str) -> list[str] | None:
    """顶层键列表；遇 spread / 计算键 / 解析不了返回 None（该条放弃静态判定）。"""
    keys: list[str] = []
    i = 0
    while True:
        i = _skip_ws(body, i)
        if i >= len(body):
            return keys
        if body.startswith("...", i):
            return None
        if body[i] in "'\"":
            key, i = _read_string(body, i)
        else:
            match = _KEY.match(body, i)
            if match is None:
                return None
            key = match.group(0)
            i = match.end()
        keys.append(key)
        i = _skip_ws(body, i)
        if i < len(body) and body[i] == ":":
            i = _skip_value(body, i + 1)
        i = _skip_ws(body, i)
        if i < len(body) and body[i] == ",":
            i += 1
            continue
        return keys


def _js_calls(
    text: str, callee: str = "ppx.call("
) -> list[tuple[int, str | None, list[str] | None]]:
    """(行号, 字面量方法|None, 字面量顶层键|None)。动态方法/参数为 None。"""
    out: list[tuple[int, str | None, list[str] | None]] = []
    i = 0
    while True:
        j = text.find(callee, i)
        if j == -1:
            return out
        line = text.count("\n", 0, j) + 1
        k = _skip_ws(text, j + len(callee))
        method: str | None = None
        if k < len(text) and text[k] in "'\"":
            method, k = _read_string(text, k)
        keys: list[str] | None = None
        k = _skip_ws(text, k)
        if k < len(text) and text[k] == ")":
            keys = []
        elif k < len(text) and text[k] == ",":
            k = _skip_ws(text, k + 1)
            if k < len(text) and text[k] == "{":
                body, k = _read_object(text, k)
                keys = _top_keys(body)
        out.append((line, method, keys))
        i = max(k, j + 1)


def _check_call_site(
    label: str,
    line: int,
    method: str,
    keys: list[str],
    signatures: dict[str, dict],
    errors: list[str],
) -> None:
    signature = signatures.get(method)
    if signature is None:
        errors.append(f"{label}:{line} {method} 未注册（调用必 METHOD_NOT_FOUND）")
        return
    key_set = set(keys)
    unknown = key_set - signature["params"]
    if unknown and not signature["varkw"]:
        errors.append(
            f"{label}:{line} {method} 的参数键 {sorted(unknown)} 不在签名"
            f" {sorted(signature['params'])} 里——桥层严格绑定，键名必须与参数名"
            "逐字一致（仓内约定 snake_case）"
        )
    missing = signature["required"] - key_set
    if missing and not signature["varkw"]:
        errors.append(
            f"{label}:{line} {method} 少了必填参数 {sorted(missing)}（桥层 INVALID_PARAMS）"
        )


def main() -> int:
    signatures = _api_signatures()
    if not signatures:
        print("RPC WIRE CHECK FAILED: api.py 里没有解析到任何 @api_method 注册")
        return 1
    errors: list[str] = []
    for problem in _misplaced_decorators():
        errors.append(
            f"api.py 的 @api_method 挂错函数：{problem}——装饰器与目标函数之间多半"
            "插进了新函数，注册名指向了错的那个（真机表现：起手 "
            "INVALID_PARAMS: missing a required argument）"
        )
    checked = 0
    host_only = 0
    per_file: list[str] = []
    dynamic_by_file: dict[str, list[int]] = {}
    for source in FRONTEND_SOURCES:
        if not source.is_file():
            errors.append(f"前端源文件不存在：{source.relative_to(ROOT)}")
            continue
        text = source.read_text(encoding="utf-8")
        label = source.relative_to(ROOT / "apps" / "editor" / "gui" / "src").as_posix()
        file_checked = 0
        dynamic: list[int] = []
        for line, method, keys in _js_calls(text):
            if method is None or keys is None:
                dynamic.append(line)
                continue
            if not method.startswith(("rpa.", "studio.")):
                host_only += 1
                continue
            checked += 1
            file_checked += 1
            _check_call_site(label, line, method, keys, signatures, errors)
        per_file.append(f"{label}={file_checked}")
        if dynamic:
            dynamic_by_file[label] = dynamic

    xhs_checked = 0
    xhs_signatures = _xhs_signatures()
    if XHS_INDEX.is_file() and xhs_signatures:
        merged_xhs = {**signatures, **xhs_signatures}
        xhs_text = XHS_INDEX.read_text(encoding="utf-8")
        for line, method, keys in _js_calls(xhs_text, "ppxRpc("):
            if method is None or keys is None:
                continue
            if not method.startswith(("rpa.", "studio.", "xhs.")):
                continue
            xhs_checked += 1
            _check_call_site("xhs/index.html", line, method, keys, merged_xhs, errors)
    if errors:
        print("RPC WIRE CHECK FAILED")
        for item in errors:
            print("-", item)
        return 1
    print(
        f"RPC WIRE CHECK PASSED（api.py 注册 {len(signatures)} 个方法；"
        f"前端字面量调用校验 {checked} 处（{', '.join(per_file)}）、宿主方法 {host_only} 处、"
        f"xhs 校验 {xhs_checked} 处、动态方法/参数跳过 "
        f"{sum(len(v) for v in dynamic_by_file.values())} 处：{dynamic_by_file}）"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
