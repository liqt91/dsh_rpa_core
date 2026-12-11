"""真机探针：编辑器预生成 uuid → 引擎 --run-id → 产物拍平 + 历史可读。

用一个只有 data.writeText 的临时流程（不开浏览器），走 start_run/run_poll/list_runs
全链路。跑完清理自己创建的流程目录与运行目录。
"""
import importlib.util
import json
import shutil
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FLOW_DIR = ROOT / "workflows" / "probeRunid"

stub = types.ModuleType("ppx_py")


class BridgeError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


stub.BridgeError = BridgeError
stub.api_method = lambda name: (lambda fn: fn)
sys.modules["ppx_py"] = stub
pkg = types.ModuleType("api")
pkg.__path__ = [str(ROOT / "apps/editor/api")]
sys.modules["api"] = pkg
spec = importlib.util.spec_from_file_location("api.api", ROOT / "apps/editor/api/api.py")
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)

FLOW_DIR.mkdir(parents=True, exist_ok=True)
(FLOW_DIR / "workflow.json").write_text(
    json.dumps({
        "id": "probeRunid",
        "name": "探针：运行目录拍平",
        "inputs": {},
        "root": {
            "type": "sequence", "id": "root", "children": [{
                "type": "action", "id": "w", "command": "data.writeText",
                "with": {"workspace": "run_artifacts", "path": "probe.txt", "text": "ok"},
            }],
        },
    }, ensure_ascii=False),
    encoding="utf-8",
)

run_id = None
try:
    res = api.start_run("workflows/probeRunid/workflow.json")
    assert res.get("ok"), res
    run_id = res["runId"]
    print("startRun runId:", run_id)
    assert len(run_id) == 36 and run_id.count("-") == 4, f"不是 uuid：{run_id}"
    assert "--run-id" in res["argv"], f"argv 没带 --run-id：{res['argv']}"

    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        poll = api.run_poll(run_id)
        assert poll.get("ok"), poll
        if not poll["running"]:
            break
        time.sleep(0.5)
    else:
        raise AssertionError("60s 还没跑完")

    result_path = api.RUNS / run_id / "result.json"
    if not result_path.is_file():
        print("POLL:", json.dumps(poll, ensure_ascii=False, default=str)[:1500])
        print("argv:", res["argv"])
        print("python:", res["python"])
        print("RUNS 下内容:", [p.name for p in api.RUNS.iterdir()][-4:])
        raise AssertionError(f"产物没在拍平位置：{result_path}")
    result = json.loads(result_path.read_text(encoding="utf-8"))
    print("status:", result["status"], "| run_id 一致:", result["run_id"] == run_id)
    assert result["status"] == "succeeded", result.get("error")
    assert result["run_id"] == run_id, "引擎没用编辑器预分配的 id"
    assert not (api.RUNS / run_id / "artifacts").exists(), "还有 artifacts 嵌套层"
    written = api.RUNS / run_id / "work" / "run_artifacts" / "probe.txt"
    assert written.read_text(encoding="utf-8") == "ok", "writeText 没落盘"

    from rpa_core import run_history
    ids = {r["runId"] for r in run_history.list_runs(api.RUNS, limit=0)}
    assert run_id in ids, "list_runs 读不到这次运行（历史回连还是断的）"
    print("list_runs 可读到本次运行 ✓")
    print("PROBE PASSED")
finally:
    if run_id:
        shutil.rmtree(api.RUNS / run_id, ignore_errors=True)
    shutil.rmtree(FLOW_DIR, ignore_errors=True)
