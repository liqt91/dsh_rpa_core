"""流程表格 CSV 导出纯函数（运行期 data.table 与编辑器 flowstore 共用唯一实现）。"""

from __future__ import annotations

import csv
import io
import json
from typing import Any


def csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def rows_to_csv(columns: list, rows: list) -> bytes:
    """按 columns 顺序导出 CSV（utf-8-sig 带 BOM，便于 Excel 打开中文）。"""
    keys = [str(c.get("key", c.get("label", ""))) for c in columns]
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    if keys:
        writer.writerow([str(c.get("label", key)) for key, c in zip(keys, columns, strict=True)])
    for row in rows:
        writer.writerow([csv_cell(row.get(key)) for key in keys])
    return buffer.getvalue().encode("utf-8-sig")
