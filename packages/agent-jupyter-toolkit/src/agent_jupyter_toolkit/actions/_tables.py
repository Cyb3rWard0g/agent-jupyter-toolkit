"""Bounded, retry-safe DataFrame imports into a live Python kernel."""

from __future__ import annotations

import hashlib
import json
import keyword
from typing import Any

from ..kernel import Session as KernelSession
from ..kernel.python_helper import PythonHelperError, run_python_helper

_MAX_IMPORT_BYTES = 512 * 1024
_RECEIPT_PREFIX = "_ajt_table_import_"

# The private exec namespace keeps decoded rows out of kernel globals. The only
# successful namespace mutation installs both the frame and its receipt.
_IMPORT = """
import weakref

name, key, fingerprint = inputs["name"], inputs["key"], inputs["fingerprint"]

def apply():
    saved = namespace.get(key)
    if saved is not None:
        saved_fingerprint, saved_frame, receipt = saved
        if saved_fingerprint != fingerprint:
            return {"ok": False, "error_code": "operation_conflict"}
        if name not in namespace or namespace[name] is not saved_frame():
            return {"ok": False, "error_code": "table_unavailable"}
    elif name in namespace:
        return {"ok": False, "error_code": "name_conflict"}

    try:
        from pandas import DataFrame
    except ImportError:
        return {"ok": False, "error_code": "pandas_required"}

    table = inputs["table"]
    frame = DataFrame.from_records(table["rows"], columns=table["columns"])
    frame.attrs["notebook_import"] = table["metadata"]
    if saved is not None:
        current = namespace[name]
        if (not frame.equals(current)
                or current.attrs.get("notebook_import") != table["metadata"]):
            return {"ok": False, "error_code": "table_unavailable"}
        return receipt
    receipt = {
        "ok": True, "table": name, "row_count": len(frame),
        "column_count": len(table["columns"]),
    }
    namespace.update({name: frame, key: (fingerprint, weakref.ref(frame), receipt)})
    return receipt

result = apply()
"""


async def import_table(
    kernel: KernelSession,
    notebook_key: str,
    operation_id: str,
    name: str,
    columns: list[str],
    rows: list[list[Any]],
    metadata: dict[str, Any] | None,
) -> dict[str, Any]:
    """Execute an import and return its receipt, without persisting data in a cell."""
    if not operation_id.strip() or len(operation_id) > 256:
        return {"ok": False, "error_code": "invalid_operation_id"}
    if (
        len(name) > 128
        or not name.isascii()
        or not name.isidentifier()
        or keyword.iskeyword(name)
        or name.startswith(_RECEIPT_PREFIX)
    ):
        return {"ok": False, "error_code": "invalid_table_name"}
    if (
        len(columns) > 256
        or len(set(columns)) != len(columns)
        or any(not column or len(column) > 256 for column in columns)
        or len(rows) > 10_000
        or any(len(row) != len(columns) for row in rows)
        or (rows and not columns)
    ):
        return {"ok": False, "error_code": "invalid_table_shape"}
    try:
        body = json.dumps(
            {"columns": columns, "rows": rows, "metadata": metadata or {}},
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        return {"ok": False, "error_code": "invalid_table_data"}
    if len(body) > _MAX_IMPORT_BYTES:
        return {"ok": False, "error_code": "table_too_large"}

    operation = json.dumps([notebook_key, operation_id]).encode("utf-8")
    key = _RECEIPT_PREFIX + hashlib.sha256(operation).hexdigest()
    fingerprint = hashlib.sha256(name.encode("utf-8") + b"\0" + body).hexdigest()
    try:
        receipt = await run_python_helper(
            kernel,
            _IMPORT,
            inputs={
                "name": name,
                "key": key,
                "fingerprint": fingerprint,
                "table": json.loads(body),
            },
            timeout=45,
        )
    except PythonHelperError:
        return {"ok": False, "error_code": "execution_failed"}
    except Exception:
        return {"ok": False, "error_code": "execution_unconfirmed"}
    expected = {"ok": True, "table": name, "row_count": len(rows), "column_count": len(columns)}
    if receipt == expected:
        return {**expected, "operation_id": operation_id}
    if isinstance(receipt, dict) and receipt.get("ok") is False:
        error_code = receipt.get("error_code")
        if error_code in (
            "operation_conflict",
            "table_unavailable",
            "name_conflict",
            "pandas_required",
        ):
            return {"ok": False, "error_code": error_code}
    return {"ok": False, "error_code": "execution_unconfirmed"}
