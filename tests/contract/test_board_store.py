"""board_store 契约：工作区级展示板的读写、版本与坏文件语义。

这里刻意钉住两条与 `data_table` 相反的约定：

1. **坏文件硬失败**（`BoardCorrupt`）。board 跨流程共享，按空表续跑会在下一次保存时
   覆盖掉别人的数据；所以文件坏了必须停，不能静默降级。
2. **未知列拒绝**（`BoardInputError`）。列由展示板声明，流程只填数据；静默丢字段
   在「采集→展示」这条链上等于丢证据。
"""

from __future__ import annotations

import base64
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
            "schema_version": 2,
            "id": "customer",
            "title": "客户台账",
            "revision": revision,
            "columns": columns or [{"key": "name", "label": "姓名", "type": "text"}],
            "views": [
                {
                    "id": "all",
                    "name": "全部",
                    "filter": "",
                    "groupBy": None,
                    "hidden": [],
                    "sort": [],
                }
            ],
            "activeView": "all",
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


def test_board_title_accepts_chinese_but_rejects_empty(tmp_path):
    obj = board.create_board(
        tmp_path, "customer", [{"key": "name", "type": "text"}], title="  客户台账  "
    )
    assert obj["title"] == "客户台账"
    assert board.load_board(tmp_path, "customer")["title"] == "客户台账"
    for bad in ("", "   ", None, "x" * 121):
        with pytest.raises(board.BoardInputError, match="title"):
            board.validate_board_title(bad)


def test_next_board_id_increments_and_never_reuses(tmp_path):
    columns = [{"key": "content", "type": "text"}]
    first = board.next_board_id(tmp_path)
    assert first == "board-0001"
    board.create_board(tmp_path, first, columns)
    second = board.next_board_id(tmp_path)
    assert second == "board-0002"
    board.create_board(tmp_path, second, columns)
    board.create_board(tmp_path, "customer", columns)  # 手填 id 不参与序号
    assert board.next_board_id(tmp_path) == "board-0003"
    # 不复用已删掉的号：旧流程可能还引用 board-0002，回收会静默写错板。
    (tmp_path / "boards" / f"{second}.json").unlink()
    assert board.next_board_id(tmp_path) == "board-0004"


def test_next_board_id_falls_back_to_existing_files_when_counter_is_lost(tmp_path):
    board.create_board(tmp_path, "board-0007", [{"key": "content", "type": "text"}])
    assert board.next_board_id(tmp_path) == "board-0008"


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


def test_create_board_has_default_view(tmp_path):
    obj = board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    assert obj["schema_version"] == 2
    assert obj["views"] == [
        {
            "id": "all",
            "name": "全部",
            "filter": "",
            "groupBy": None,
            "hidden": [],
            "sort": [],
            # M122：视图多带一个 widths（列宽，含系统列）
            "widths": {},
        }
    ]
    assert obj["activeView"] == "all"
    assert board.load_board(tmp_path, "customer")["views"][0]["id"] == "all"


def test_schema_v1_fails_closed(tmp_path):
    _seed_board(tmp_path)
    path = tmp_path / "boards" / "customer.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["schema_version"] = 1
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(board.BoardCorrupt, match="schema_version"):
        board.load_board(tmp_path, "customer")


def test_view_references_unknown_column_are_rejected(tmp_path):
    _seed_board(tmp_path)
    view = {"id": "v", "name": "违规", "groupBy": "不存在"}
    with pytest.raises(board.BoardInputError, match="unknown column"):
        board.save_board_views(tmp_path, "customer", [view], "v")
    assert board.load_board(tmp_path, "customer")["views"][0]["id"] == "all"


def test_view_hidden_unknown_column_is_rejected(tmp_path):
    _seed_board(tmp_path)
    view = {"id": "v", "name": "隐藏不存在的列", "hidden": ["不存在"]}
    with pytest.raises(board.BoardInputError, match="unknown column"):
        board.save_board_views(tmp_path, "customer", [view], "v")
    assert board.load_board(tmp_path, "customer")["views"][0]["id"] == "all"


def test_save_board_schema_adds_and_changes_column(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    board.append_row(tmp_path, "customer", {"name": "张三"})
    columns = [
        {"key": "name", "label": "姓名", "type": "text"},
        {"key": "stage", "label": "阶段", "type": "select", "options": ["新", "完成"]},
    ]
    result = board.save_board_schema(tmp_path, "customer", columns, base_revision=1)
    assert result["revision"] == 2
    obj = board.load_board(tmp_path, "customer")
    assert [column["key"] for column in obj["columns"]] == ["name", "stage"]
    assert obj["columns"][1]["options"] == ["新", "完成"]
    assert obj["rows"][0]["name"] == "张三", "改字段定义不能动数据"


def test_save_board_schema_refuses_rename_or_removal(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    with pytest.raises(board.BoardInputError, match="cannot be removed or renamed"):
        board.save_board_schema(tmp_path, "customer", [{"key": "姓名", "type": "text"}])
    assert [c["key"] for c in board.load_board(tmp_path, "customer")["columns"]] == ["name"]


def test_save_board_views_changes_only_view_not_rows(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    board.append_row(tmp_path, "customer", {"name": "张三"})
    views = [
        board.default_view(),
        {
            "id": "zhang",
            "name": "张三",
            "filter": "张",
            "groupBy": "name",
            "hidden": [],
            "sort": [{"field": "name", "dir": "asc"}],
        },
    ]
    result = board.save_board_views(tmp_path, "customer", views, "zhang", base_revision=1)
    assert result["revision"] == 2
    obj = board.load_board(tmp_path, "customer")
    assert obj["activeView"] == "zhang"
    assert [row["name"] for row in obj["rows"]] == ["张三"]


def test_schema_and_view_save_conflict_leaves_file_untouched(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    board.append_row(tmp_path, "customer", {"name": "张三"})  # revision=1
    path = tmp_path / "boards" / "customer.json"
    before = path.read_bytes()
    with pytest.raises(board.BoardConflict):
        board.save_board_schema(
            tmp_path, "customer", [{"key": "name", "type": "text"}], base_revision=0
        )
    with pytest.raises(board.BoardConflict):
        board.save_board_views(tmp_path, "customer", [board.default_view()], "all", base_revision=0)
    assert path.read_bytes() == before




# -- M120：多选列与图片资产 ---------------------------------------------------


def test_multiselect_column_keeps_options(tmp_path):
    """多选与单选一样带 options；选项是列声明的一部分，不随行数据走。"""
    board.create_board(
        tmp_path,
        "customer",
        [
            {"key": "tags", "label": "标签", "type": "multiselect", "options": ["重点", "跟进"]},
        ],
    )
    obj = board.load_board(tmp_path, "customer")
    assert obj["columns"][0]["type"] == "multiselect"
    assert obj["columns"][0]["options"] == ["重点", "跟进"]


def test_options_only_survive_on_option_columns(tmp_path):
    """options 只对单选/多选有意义：别的类型上留着没有消费者，落盘时丢掉。"""
    board.create_board(
        tmp_path,
        "customer",
        [
            {"key": "name", "type": "text", "options": ["a"]},
            {"key": "tags", "type": "multiselect", "options": ["a", "b"]},
        ],
    )
    columns = board.load_board(tmp_path, "customer")["columns"]
    assert "options" not in columns[0]
    assert columns[1]["options"] == ["a", "b"]


def test_options_must_be_string_list_on_option_columns(tmp_path):
    with pytest.raises(board.BoardInputError):
        board.create_board(
            tmp_path, "customer", [{"key": "tags", "type": "multiselect", "options": "a,b"}]
        )


def test_save_asset_writes_file_and_roundtrips_data_url(tmp_path):
    payload = b"\x89PNG\r\n\x1a\n" + b"0" * 32
    data_url = "data:image/png;base64," + base64.b64encode(payload).decode("ascii")
    saved = board.save_asset(tmp_path, "customer", data_url)

    assert saved["name"].endswith(".png")
    assert board.asset_path(tmp_path, "customer", saved["name"]).read_bytes() == payload
    assert board.asset_data_url(tmp_path, "customer", saved["name"]) == data_url


def test_save_asset_is_content_addressed(tmp_path):
    """同一张图粘两次只落一份：文件名由内容哈希派生。"""
    data_url = "data:image/png;base64," + base64.b64encode(b"same-bytes").decode("ascii")
    first = board.save_asset(tmp_path, "customer", data_url)
    second = board.save_asset(tmp_path, "customer", data_url)
    assert first == second
    assert len(list(board.assets_dir(tmp_path, "customer").iterdir())) == 1


@pytest.mark.parametrize(
    "bad",
    [
        "not-a-data-url",
        "data:image/png;base64,!!!",
        "data:image/png;base64,",
        None,
    ],
)
def test_save_asset_rejects_bad_payload(tmp_path, bad):
    """非 data URL / base64 坏了 / 空内容 / 非字符串，一律拒。

    注意 M121 起 `data:text/plain` 这类**非图片 MIME 是合法的**（文件列全收），
    所以这里不再把「text/plain」当坏负载——挡的是「根本不是图也不是文件的内容」，
    而那条规则只能由列类型在前端挡。
    """
    with pytest.raises(board.BoardInputError):
        board.save_asset(tmp_path, "customer", bad)


def test_asset_name_cannot_traverse(tmp_path):
    """格子里的值会被拼成路径段：非哈希名一律拒绝，不做「清洗后继续用」。"""
    for bad in ["../../etc/passwd", "assets/x.png", "abc.png"]:
        with pytest.raises(board.BoardInputError):
            board.asset_path(tmp_path, "customer", bad)


def test_read_asset_missing_returns_none(tmp_path):
    assert board.read_asset(tmp_path, "customer", "0123456789abcdef.png") is None
    assert board.asset_data_url(tmp_path, "customer", "0123456789abcdef.png") is None


# -- M121：文件列与多附件 -----------------------------------------------------


def test_file_column_and_multi_attachment_rows(tmp_path):
    """文件列是合法类型；一格多个附件（数组）原样保存，不被拼成字符串。"""
    board.create_board(
        tmp_path,
        "customer",
        [{"key": "doc", "label": "合同", "type": "file"}],
    )
    names = ["0123456789abcdef.pdf", "1111111111111111.xlsx"]
    board.append_row(tmp_path, "customer", {"doc": names})
    obj = board.load_board(tmp_path, "customer")
    assert obj["rows"][0]["doc"] == names


def test_save_asset_keeps_extension_for_non_image(tmp_path):
    """PDF / xlsx 不在 MIME 表里：扩展名从原名借，读回来 MIME 是 octet-stream。"""
    payload = b"%PDF-1.4\n"
    data_url = "data:application/pdf;base64," + base64.b64encode(payload).decode("ascii")
    saved = board.save_asset(tmp_path, "customer", data_url, filename="合同.PDF")
    assert saved["name"].endswith(".pdf")
    assert board.asset_data_url(tmp_path, "customer", saved["name"]).startswith(
        "data:application/octet-stream;base64,"
    )


def test_save_asset_without_recognizable_extension_falls_back_to_bin(tmp_path):
    data_url = "data:application/pdf;base64," + base64.b64encode(b"x").decode("ascii")
    saved = board.save_asset(tmp_path, "customer", data_url, filename="奇怪的名字.扩展名")
    assert saved["name"].endswith(".bin")


def test_asset_name_rejects_bad_extension_and_missing_hash(tmp_path):
    bad_names = [
        "0123456789abcdef.png.exe",
        "0123456789abcdef.",
        "x.png",
        "../0123456789abcdef.png",
    ]
    for bad in bad_names:
        with pytest.raises(board.BoardInputError):
            board.validate_asset_name(bad)
    # 非图片后缀也是合法资产名（文件列）
    assert board.validate_asset_name("0123456789abcdef.pdf") == "0123456789abcdef.pdf"


# -- M122：系统列与视图里的列宽 ----------------------------------------------


def test_view_can_hide_and_sort_system_columns(tmp_path):
    """来源/添加时间是「每块板都有的默认列」：不在 board.columns，但视图能引用。"""
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    board.append_row(tmp_path, "customer", {"name": "张三"}, source="flowA")
    views = [
        {
            "id": "all",
            "name": "全部",
            "filter": "",
            "groupBy": None,
            "hidden": ["_at"],
            "sort": [{"field": "_source", "dir": "asc"}],
        }
    ]
    result = board.save_board_views(tmp_path, "customer", views, "all", base_revision=1)
    assert result["views"][0]["hidden"] == ["_at"]
    assert result["views"][0]["widths"] == {}


def test_view_widths_for_system_columns(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    views = [dict(board.default_view(), widths={"_source": 200, "name": 180})]
    result = board.save_board_views(tmp_path, "customer", views, "all", base_revision=0)
    assert result["views"][0]["widths"] == {"_source": 200, "name": 180}


def test_view_widths_reject_unknown_or_bad_values(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    # 未知列的宽度静默丢弃（视图里残留已删列的宽度不该让整板读不出来）
    views = [dict(board.default_view(), widths={"ghost": 100})]
    result = board.save_board_views(tmp_path, "customer", views, "all", base_revision=0)
    assert result["views"][0]["widths"] == {}
    for bad in [{"name": 0}, {"name": -5}, {"name": "abc"}]:
        with pytest.raises(board.BoardInputError):
            board.save_board_views(
                tmp_path,
                "customer",
                [dict(board.default_view(), widths=bad)],
                "all",
                base_revision=1,
            )


# -- M124：board.update（修改单元格） ------------------------------------------


def test_update_cells_changes_only_specified_columns(tmp_path):
    """只动指定列，其他列原样保留；系统列（_source/_at）不许被流程改。"""
    board.create_board(
        tmp_path,
        "customer",
        [{"key": "name", "type": "text"}, {"key": "state", "type": "text"}],
    )
    board.append_row(tmp_path, "customer", {"name": "张三", "state": "新客"}, source="flowA")
    obj = board.load_board(tmp_path, "customer")
    row_id = obj["rows"][0]["_id"]

    board.update_cells(tmp_path, "customer", row_id, {"state": "老客"}, base_revision=1)
    updated = board.load_board(tmp_path, "customer")["rows"][0]
    assert updated["name"] == "张三"
    assert updated["state"] == "老客"
    assert updated["_source"] == "flowA"  # 来源没被冲掉


def test_update_cells_rejects_unknown_column(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    board.append_row(tmp_path, "customer", {"name": "张三"})
    row_id = board.load_board(tmp_path, "customer")["rows"][0]["_id"]
    with pytest.raises(board.BoardInputError, match="unknown column"):
        board.update_cells(tmp_path, "customer", row_id, {"ghost": "x"}, base_revision=1)


def test_update_cells_rejects_system_column(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    board.append_row(tmp_path, "customer", {"name": "张三"})
    row_id = board.load_board(tmp_path, "customer")["rows"][0]["_id"]
    with pytest.raises(board.BoardInputError, match="reserved prefix"):
        board.update_cells(tmp_path, "customer", row_id, {"_source": "fake"}, base_revision=1)


def test_update_cells_missing_row(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    with pytest.raises(board.BoardInputError, match="not found"):
        board.update_cells(tmp_path, "customer", "r-999", {"name": "x"}, base_revision=0)


def test_update_cells_conflict_leaves_file_untouched(tmp_path):
    board.create_board(tmp_path, "customer", [{"key": "name", "type": "text"}])
    board.append_row(tmp_path, "customer", {"name": "张三"})
    row_id = board.load_board(tmp_path, "customer")["rows"][0]["_id"]
    path = tmp_path / "boards" / "customer.json"
    before = path.read_bytes()
    with pytest.raises(board.BoardConflict):
        board.update_cells(tmp_path, "customer", row_id, {"name": "赵六"}, base_revision=0)
    assert path.read_bytes() == before
