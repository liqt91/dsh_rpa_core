"""应用内定时任务（M118-S3）：文件存储 + 到期计算 + 单循环。

边界刻意收窄：
- 只有 ``每 N 分钟`` 与 ``每天 HH:MM``，不引入 cron；
- 运行入口由调用方注入（生产环境就是 ``start_run``），本模块不复制运行逻辑；
- 任一时刻只触发一个到期任务，后续任务留到下一轮，不批量起子进程；
- 忙碌记 ``skipped`` 并推进 nextRunAt，不排队，不补跑应用关闭期间错过的任务；
- 本地 ``datetime`` 算每天任务，epoch 秒算间隔任务；两个时间域不混用。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import datetime
from datetime import time as day_time
from pathlib import Path
from typing import Any

SCHEDULE_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
DAILY_TIME = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
POLL_SECONDS = 1.0


class ScheduleError(Exception):
    """任务输入或持久化契约错误；RPC 层映射为 SCHEDULE_INVALID。"""


class ScheduleNotFound(ScheduleError):
    """指定任务不存在。"""


class ScheduleConflict(ScheduleError):
    """界面基于过期 revision 保存，拒绝覆盖别的编辑。"""


def _now_iso(now: float) -> str:
    return datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds")


def _validate_flow(flow: Any) -> str:
    if not isinstance(flow, str) or not flow.strip() or "\\" in flow:
        raise ScheduleError("flow 必须是工作区内的相对流程路径")
    value = flow.strip()
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or value.endswith("/"):
        raise ScheduleError("flow 必须是工作区内的相对流程路径")
    return path.as_posix()


def _validate_trigger(trigger: Any) -> dict[str, Any]:
    if not isinstance(trigger, dict):
        raise ScheduleError("trigger 必须是对象")
    kind = trigger.get("kind")
    if kind == "interval":
        minutes = trigger.get("minutes")
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 10080:
            raise ScheduleError("每 N 分钟的 N 必须是 1..10080 的整数")
        return {"kind": kind, "minutes": minutes}
    if kind == "daily":
        at = trigger.get("at")
        if not isinstance(at, str) or not DAILY_TIME.fullmatch(at):
            raise ScheduleError("每天任务的时间必须是 HH:MM（00:00..23:59）")
        return {"kind": kind, "at": at}
    raise ScheduleError("trigger.kind 只支持 interval / daily")


def _validate_task(raw: Any, *, task_id: str | None = None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ScheduleError("任务文件必须是 JSON 对象")
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
        raise ScheduleError("任务名称不能为空，且最多 120 字")
    identifier = task_id or raw.get("id")
    if not isinstance(identifier, str) or not SCHEDULE_ID.fullmatch(identifier):
        raise ScheduleError("任务 id 必须英文开头，只含英文/数字/_/-，最多 64 字")
    if task_id is not None and raw.get("id") != task_id:
        raise ScheduleError("文件名与任务 id 不一致")
    revision = raw.get("revision", 0)
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ScheduleError("revision 必须是非负整数")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ScheduleError("enabled 必须是布尔值")
    allowed = {
        "id", "name", "flow", "trigger", "enabled", "revision", "createdAt", "updatedAt",
        "nextRunAt", "lastRunAt", "lastRunId", "lastStatus", "lastError",
    }
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ScheduleError(f"未知任务字段：{', '.join(unknown)}")
    return {
        "id": identifier,
        "name": name.strip(),
        "flow": _validate_flow(raw.get("flow")),
        "trigger": _validate_trigger(raw.get("trigger")),
        "enabled": enabled,
        "revision": revision,
        "createdAt": raw.get("createdAt"),
        "updatedAt": raw.get("updatedAt"),
        "nextRunAt": raw.get("nextRunAt"),
        "lastRunAt": raw.get("lastRunAt"),
        "lastRunId": raw.get("lastRunId"),
        "lastStatus": raw.get("lastStatus"),
        "lastError": raw.get("lastError"),
    }


def next_run_at(trigger: dict[str, Any], now: float) -> float:
    """从当前时刻算下一次触发；每天今天已过点就取明天，不补跑。"""
    checked = _validate_trigger(trigger)
    if checked["kind"] == "interval":
        return now + checked["minutes"] * 60
    hour, minute = (int(part) for part in checked["at"].split(":"))
    local = datetime.fromtimestamp(now).astimezone()
    candidate = datetime.combine(local.date(), day_time(hour, minute), tzinfo=local.tzinfo)
    if candidate.timestamp() <= now:
        from datetime import timedelta
        candidate += timedelta(days=1)
    return candidate.timestamp()


def _task_file(root: Path, task_id: str) -> Path:
    if not SCHEDULE_ID.fullmatch(task_id):
        raise ScheduleError("非法任务 id")
    return root / f"{task_id}.json"


def _write(path: Path, task: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(task, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".schedule-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class ScheduleScheduler:
    """文件契约的进程内调度器；所有可变状态经一把锁串行化。"""

    def __init__(
        self,
        workspace: str | Path,
        start_run: Callable[..., dict[str, Any]],
        *,
        now: Callable[[], float] = time.time,
        flow_exists: Callable[[str], bool] | None = None,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self.root = Path(workspace) / "schedules"
        self.start_run = start_run
        self.now = now
        self.flow_exists = flow_exists
        self.on_change = on_change
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._started = False

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            # 读列表是纯读：不在读路径写盘，也不在这里推进到期时间。
            tasks = []
            if self.root.is_dir():
                for path in sorted(self.root.glob("*.json")):
                    try:
                        task = self._read(path)
                        tasks.append(task)
                    except (OSError, ValueError, ScheduleError) as exc:
                        tasks.append({
                            "id": path.stem, "name": path.stem, "enabled": False,
                            "flow": "", "trigger": None, "error": str(exc),
                        })
            return sorted(tasks, key=lambda item: (str(item.get("name")), item["id"]))

    def create(self, payload: dict[str, Any], *, task_id: str) -> dict[str, Any]:
        with self._lock:
            path = _task_file(self.root, task_id)
            if path.exists():
                raise ScheduleError(f"任务已存在：{task_id}")
            now = self.now()
            task = _validate_task({**payload, "id": task_id, "revision": 0})
            self._require_flow(task["flow"])
            task["createdAt"] = task["updatedAt"] = _now_iso(now)
            task["nextRunAt"] = next_run_at(task["trigger"], now) if task["enabled"] else None
            _write(path, task)
            self._notify()
            return task

    def update(
        self, task_id: str, payload: dict[str, Any], *, base_revision: int
    ) -> dict[str, Any]:
        with self._lock:
            path = _task_file(self.root, task_id)
            current = self._read(path)
            if base_revision != current["revision"]:
                raise ScheduleConflict(
                    f"任务已被别处修改：你看到的是 {base_revision}，当前是 {current['revision']}"
                )
            # 显式编辑只认这几个字段：调度状态由调度器写，界面不能伪造 lastRunAt。
            patch = _validate_task({**current, **payload, "id": task_id})
            for key in (
                "createdAt", "updatedAt", "nextRunAt", "lastRunAt",
                "lastRunId", "lastStatus", "lastError",
            ):
                patch[key] = current.get(key)
            self._require_flow(patch["flow"])
            now = self.now()
            patch["revision"] = current["revision"] + 1
            patch["updatedAt"] = _now_iso(now)
            scheduling_changed = any(
                patch[key] != current[key] for key in ("flow", "trigger", "enabled")
            )
            if scheduling_changed:
                patch["nextRunAt"] = (
                    next_run_at(patch["trigger"], now) if patch["enabled"] else None
                )
            _write(path, patch)
            self._notify()
            return patch

    def delete(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            path = _task_file(self.root, task_id)
            current = self._read(path)
            path.unlink()
            self._notify()
            return current

    def run_now(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            current = self._read(_task_file(self.root, task_id))
            # 立即运行只跳过等待，不绕过 start_run 的 RUN_ACTIVE 闸。
            result = self.start_run(current["flow"], show_float=True)
            if not result.get("ok"):
                # RUN_ACTIVE 等失败要原样回到调用方，不能被 ok=True 的外壳吞掉。
                return result
            return self._record_started(current, result, self.now())

    def tick(self) -> dict[str, Any] | None:
        """供测试/诊断单步调用；正常生产由后台线程周期调用。"""
        with self._lock:
            return self._sync_due(self.now(), trigger=True)

    def start(self) -> None:
        with self._lock:
            self._started = True
            if self._thread is not None and self._thread.is_alive():
                return
            self._settle_stale(self.now())
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="rpa-schedules", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        thread = self._thread
        self._started = False
        self._stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)
        with self._lock:
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - 一个坏任务不能杀掉整个调度循环
                pass
            self._stop.wait(POLL_SECONDS)

    def _read(self, path: Path) -> dict[str, Any]:
        if not path.is_file():
            raise ScheduleNotFound(f"任务不存在：{path.stem}")
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ScheduleError(f"任务文件无法读取：{path.name}：{exc}") from exc
        return _validate_task(raw, task_id=path.stem)

    def _require_flow(self, flow: str) -> None:
        if self.flow_exists is not None and not self.flow_exists(flow):
            raise ScheduleError(f"流程不存在：{flow}")

    def _notify(self) -> None:
        if self.on_change is not None:
            self.on_change()

    def _due(self, task: dict[str, Any], now: float) -> bool:
        value = task.get("nextRunAt")
        return bool(task["enabled"] and isinstance(value, (int, float)) and value <= now)

    def _settle_stale(self, now: float) -> None:
        """启动时把过期/缺 nextRunAt 的启用任务迁到未来：关窗期间不补跑。"""
        if not self.root.is_dir():
            return
        for path in sorted(self.root.glob("*.json")):
            try:
                task = self._read(path)
            except ScheduleError:
                continue
            value = task.get("nextRunAt")
            if not task["enabled"] or (isinstance(value, (int, float)) and value > now):
                continue
            task["nextRunAt"] = next_run_at(task["trigger"], now)
            task["updatedAt"] = _now_iso(now)
            _write(path, task)

    def _sync_due(self, now: float, *, trigger: bool) -> dict[str, Any] | None:
        # 每次只处理一个：start_run 成功意味着本进程现在忙，余下到期项留到下一轮。
        tasks = []
        for path in sorted(self.root.glob("*.json")) if self.root.is_dir() else []:
            try:
                tasks.append((path, self._read(path)))
            except ScheduleError:
                continue
        for path, task in tasks:
            if not self._due(task, now):
                continue
            if not trigger or not self._started:
                # 诊断单步 / 调度未启动：只把过期时间迁到未来，不触发、不伪造 skipped。
                # 正常读列表不走这里（list() 是纯读），启动期的迁移由 _settle_stale 负责。
                task["nextRunAt"] = next_run_at(task["trigger"], now)
                task["updatedAt"] = _now_iso(now)
                _write(path, task)
                continue
            try:
                self._require_flow(task["flow"])
            except ScheduleError as exc:
                self._record_skipped(task, str(exc), now)
                return {"id": task["id"], "status": "skipped"}
            result = self.start_run(task["flow"], show_float=True)
            if not result.get("ok"):
                if result.get("code") == "RUN_ACTIVE":
                    # 运行忙不是流程失败；记跳过，等待下一个正常周期，不堆积。
                    self._record_skipped(task, "已有流程正在运行，本次不排队", now)
                    return {"id": task["id"], "status": "skipped"}
                self._record_skipped(
                    task,
                    str(result.get("error") or result.get("code") or "启动失败"),
                    now,
                )
                return {"id": task["id"], "status": "failed"}
            return self._record_started(task, result, now)
        return None

    def _record_started(
        self, task: dict[str, Any], result: dict[str, Any], now: float
    ) -> dict[str, Any]:
        task["lastRunAt"] = _now_iso(now)
        task["lastRunId"] = result.get("runId")
        task["lastStatus"] = "running"
        task["lastError"] = None
        task["nextRunAt"] = next_run_at(task["trigger"], now) if task["enabled"] else None
        task["updatedAt"] = _now_iso(now)
        _write(_task_file(self.root, task["id"]), task)
        self._notify()
        return task

    def _record_skipped(self, task: dict[str, Any], reason: str, now: float) -> None:
        task["lastRunAt"] = _now_iso(now)
        task["lastRunId"] = None
        task["lastStatus"] = "skipped"
        task["lastError"] = reason
        task["nextRunAt"] = next_run_at(task["trigger"], now) if task["enabled"] else None
        task["updatedAt"] = _now_iso(now)
        _write(_task_file(self.root, task["id"]), task)
