"""探针：编译错误的**可定位性**——每条错误能不能落到某个 node id 上。

目的：决定「编译错误画到卡片上」是改返回结构就够，还是要动编译器契约。
只读，不改任何产品文件。

不 import `apps/editor/api/api.py`：它依赖 `ppx_py`（只在 PPX 自己的环境里）。
这里直接用能力层的 loader + compiler，拿到的是同一个异常对象。
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from rpa_core.catalog import load_catalog  # noqa: E402
from rpa_core.compiler import WorkflowCompileError, WorkflowCompiler  # noqa: E402
from rpa_core.model import Workflow  # noqa: E402

CATALOG = load_catalog(ROOT / "commands")
CAPS = {cap for m in CATALOG.values() for cap in (getattr(m, "capabilities", ()) or ())}


def flow(children, **extra):
    doc = {
        "schema_version": "1.0",
        "id": "probe",
        "name": "probe",
        "inputs": {},
        "root": {"type": "sequence", "id": "root", "children": children},
    }
    doc.update(extra)
    return doc


CASES = {
    "missing_required": flow(
        [
            {
                "type": "action",
                "id": "n7",
                "command": "browser.click",
                "with": {"sessionId": "s1"},
            }
        ]
    ),
    "unknown_param": flow(
        [
            {
                "type": "action",
                "id": "n8",
                "command": "browser.navigate",
                "with": {"url": "http://x", "browserType": "msedge", "headless": True},
            }
        ]
    ),
    "bad_reference": flow(
        [
            {
                "type": "action",
                "id": "n9",
                "command": "data.log",
                "with": {"message": "${steps.nope.outputs.x}"},
            }
        ]
    ),
    "break_outside_loop": flow([{"type": "break", "id": "b1"}]),
    "unknown_command": flow(
        [{"type": "action", "id": "n10", "command": "nope.nope", "with": {}}]
    ),
    "fx_bad_tag": flow(
        [
            {
                "type": "action",
                "id": "n11",
                "command": "data.log",
                "with": {"message": "hello [nope]"},
                "_exprModes": {"message": "fx"},
            }
        ]
    ),
    "duplicate_id": flow(
        [
            {"type": "action", "id": "dup", "command": "data.log", "with": {"message": "a"}},
            {"type": "action", "id": "dup", "command": "data.log", "with": {"message": "b"}},
        ]
    ),
}

NODE_HINT = re.compile(r"node[ :=]+([A-Za-z0-9_]+)")


def probe(doc):
    try:
        workflow = Workflow.model_validate(doc)
        WorkflowCompiler(CATALOG).compile(workflow, CAPS)
    except WorkflowCompileError as exc:
        return "COMPILE", str(exc), exc.node_id or ""
    except Exception as exc:  # noqa: BLE001 - 模型校验也算一类结论
        return type(exc).__name__, str(exc).replace("\n", " ⏎ "), ""
    return "OK", "", ""


def main() -> int:
    print(f"{'case':20} {'kind':16} {'node_id':10} error")
    located = 0
    for name, doc in CASES.items():
        kind, text, node_id = probe(doc)
        located += bool(node_id)
        print(f"{name:20} {kind:16} {node_id or '-':10} {text}")
    print(f"\nnode_id 可定位 {located}/{len(CASES)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
