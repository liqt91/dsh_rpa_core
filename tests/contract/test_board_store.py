"""board_store 契约：工作区级展示板的读写、版本与坏文件语义。

这里刻意钉住两条与 `data_table` 相反的约定：

1. **坏文件硬失败**（`BoardCorrupt`）。board 跨流程共享，按空表续跑会在下一次保存时
   覆盖掉别人的数据；所以文件坏了必须停，不能静默降级。
2. **未知列拒绝**（`BoardInputError`）。列由展示板声明，流程只填数据；静默丢字段
   在「采集→展示」这条链上等于丢证据。
"""

from __future__ import annotations

import json

import pytest

from rpa_core.workers import board_store as board


def _write_board(tmp_path, payload: dict, name: str = "customer") -> None:
    path = tmp_path / "boards" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _seed_board(tmp_path, *, columns=None, rows=None, revision=0) -> None:
    _write_board(
        tmp_path,
        {
            "schema_version": 1,
            "id": "customer",
            "title": "客户台账",
            "revision": revision,
            "columns": columns or [{"key": "name", "label": "姓名", "type": "text"}],
            "rows": rows or [],
            "updated_at": "2026-11-30T00:00:00+00:00",
        },
    )


def test_create_then_append_roundtrip(tmp_path):
    board.create_board(
        tmp_path,
        "customer",
        [{"key": "name", "type": "text"}, {"key": "age", "type": "number"}],
        title="客户台账",
    )
    first = board.append_row(tmp_path, "customer", {"name": "张三", "age": 30}, source="flowA")
    second = board.append_row(tmp_path, "customer", {"name": "李四", "age": 28}, source="flowB")

    assert first == {"index": 1, "rowCount": 1, "revision": 1}
    assert second == {"index": 2, "rowCount": 2, "revision": 2}

    obj = board.load_board(tmp_path, "customer")
    assert obj["revision"] == 2
    assert [row["name"] for row in obj["rows"]] == ["张三", "李四"]
    assert [row["_source"] for row in obj["rows"]] == ["flowA", "flowB"]
    assert all(row["_id"].startswith("r-") for row in obj["rows"])


def test_revision_increments_on_every_save(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    revisions = [
        board.append_row(tmp_path, "customer", {"name": f"第{i}行"})["revision"]
        for i in range(3)
    ]
    assert revisions == [1, 2, 3]
    assert board.load_board(tmp_path, "customer")["revision"] == 3


def test_invalid_board_id_is_rejected(tmp_path):
    for bad in ("", "../escape", "bad id!", "a" * 65):
        with pytest.raises(board.BoardInputError):
            board.board_file(tmp_path, bad)


def test_duplicate_column_key_is_rejected(tmp_path):
    with pytest.raises(board.BoardInputError, match="duplicate column key"):
        board.create_board(
            tmp_path,
            "customer",
            [{"key": "name", "type": "text"}, {"key": "name", "type": "text"}],
        )


def test_unknown_column_is_rejected_and_file_is_untouched(tmp_path):
    _seed_board(tmp_path)
    path = tmp_path / "boards" / "customer.json"
    before = path.read_bytes()

    with pytest.raises(board.BoardInputError, match="unknown column"):
        board.append_row(tmp_path, "customer", {"name": "张三", "age": 30})

    assert path.read_bytes() == before


def test_reserved_prefix_is_rejected(tmp_path):
    _seed_board(tmp_path)
    with pytest.raises(board.BoardInputError, match="reserved prefix"):
        board.append_row(tmp_path, "customer", {"_id": "r-hijack", "name": "张三"})


def test_corrupt_file_fails_closed(tmp_path):
    path = tmp_path / "boards" / "customer.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")

    with pytest.raises(board.BoardCorrupt):
        board.load_board(tmp_path, "customer")


def test_schema_mismatch_fails_closed(tmp_path):
    _seed_board(tmp_path)
    path = tmp_path / "boards" / "customer.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["schema_version"] = 99
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(board.BoardCorrupt, match="schema_version"):
        board.load_board(tmp_path, "customer")


def test_missing_board_raises_not_found(tmp_path):
    with pytest.raises(board.BoardNotFound):
        board.load_board(tmp_path, "customer")


def test_row_limit_is_enforced(tmp_path, monkeypatch):
    monkeypatch.setattr(board, "MAX_ROWS", 1)
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    board.append_row(tmp_path, "customer", {"name": "第一行"})

    with pytest.raises(board.BoardInputError, match="rows"):
        board.append_row(tmp_path, "customer", {"name": "第二行"})

    assert len(board.load_board(tmp_path, "customer")["rows"]) == 1


def test_atomic_write_leaves_no_temp_files(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    board.append_row(tmp_path, "customer", {"name": "张三"})

    leftovers = list((tmp_path / "boards").glob(".board-*.tmp"))
    assert leftovers == []


def test_create_refuses_overwrite_by_default(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    with pytest.raises(board.BoardInputError, match="already exists"):
        board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])


def test_list_boards_empty_workspace(tmp_path):
    assert board.list_boards(tmp_path) == []


def test_list_boards_summarizes_and_sorts(tmp_path):
    board.create_board(tmp_path, "orders", [{"key": "no", "type": "text"}], title="订单")
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}], title="客户台账")
    board.append_row(tmp_path, "customer", {"name": "张三"})

    items = board.list_boards(tmp_path)
    assert [item["id"] for item in items] == ["customer", "orders"], "应按 id 排序"
    customer = items[0]
    assert customer["title"] == "客户台账"
    assert customer["rowCount"] == 1
    assert customer["columnCount"] == 1
    assert customer["revision"] == 1
    assert customer["error"] is None


def test_list_boards_keeps_going_when_one_file_is_corrupt(tmp_path):
    """面板要能打开：坏板只让自己那条带 error，不连带整栏消失。"""
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    (tmp_path / "boards" / "broken.json").write_text("{not json", encoding="utf-8")

    items = {item["id"]: item for item in board.list_boards(tmp_path)}
    assert set(items) == {"customer", "broken"}
    assert items["customer"]["error"] is None
    assert items["broken"]["error"] and "not valid JSON" in items["broken"]["error"]
    assert items["broken"]["rowCount"] is None


def test_replace_rows_keeps_trace_fields_and_adds_new_rows(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    board.append_row(tmp_path, "customer", {"name": "张三"}, source="flowA")
    first = board.load_board(tmp_path, "customer")["rows"][0]

    result = board.replace_rows(
        tmp_path,
        "customer",
        [
            {
                "_id": first["_id"],
                "_source": first["_source"],
                "_at": first["_at"],
                "name": "张三丰",
            },
            {"name": "李四"},
        ],
        base_revision=1,
    )

    assert result == {"rowCount": 2, "revision": 2}
    rows = board.load_board(tmp_path, "customer")["rows"]
    assert rows[0]["_id"] == first["_id"], "老行的 id 必须留住（界面是按 id 认行的）"
    assert rows[0]["_source"] == "flowA", "溯源被改写成 manual 就查不出是谁写的"
    assert rows[0]["name"] == "张三丰"
    assert rows[1]["_id"].startswith("r-") and rows[1]["_source"] == "manual"


def test_replace_rows_can_delete_rows(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    board.append_row(tmp_path, "customer", {"name": "张三"})
    board.append_row(tmp_path, "customer", {"name": "李四"})
    rows = board.load_board(tmp_path, "customer")["rows"]

    board.replace_rows(tmp_path, "customer", [rows[1]], base_revision=2)
    assert [r["name"] for r in board.load_board(tmp_path, "customer")["rows"]] == ["李四"]


def test_replace_rows_rejects_stale_revision_and_leaves_file_untouched(tmp_path):
    """乐观锁：界面基于旧版保存时必须报冲突，且**一个字节都不许写**。"""
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    board.append_row(tmp_path, "customer", {"name": "张三"})  # revision=1
    path = tmp_path / "boards" / "customer.json"
    before = path.read_bytes()

    with pytest.raises(board.BoardConflict) as info:
        board.replace_rows(tmp_path, "customer", [{"name": "被覆盖"}], base_revision=0)

    assert info.value.expected == 0 and info.value.actual == 1
    assert path.read_bytes() == before, "冲突时写了盘：别人的行已经被覆盖掉"
    assert [r["name"] for r in board.load_board(tmp_path, "customer")["rows"]] == ["张三"]


def test_replace_rows_rejects_unknown_column(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    with pytest.raises(board.BoardInputError, match="unknown column"):
        board.replace_rows(tmp_path, "customer", [{"name": "张三", "age": 30}])


def test_replace_rows_rejects_duplicate_row_id(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    with pytest.raises(board.BoardInputError, match="duplicate row id"):
        board.replace_rows(
            tmp_path,
            "customer",
            [{"_id": "r-same", "name": "甲"}, {"_id": "r-same", "name": "乙"}],
        )


