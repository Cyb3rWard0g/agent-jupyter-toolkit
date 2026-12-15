"""Small, history-free requests for Python kernels with IPython display support."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .session import Session


class PythonHelperError(RuntimeError):
    """The kernel reported an error while running a helper."""


# IPython evaluates user_expressions in the shell namespace after successful
# execution. Only the benign execute_request code is passed to source hooks.
# Keep imports and temporary data local to this request, including on failure.
_REPLY = """
import json as _json
from IPython.display import JSON as _JSON
_encoded = _json.dumps(result, allow_nan=False)
if len(_encoded) > 8 * 1024 * 1024:
    raise ValueError("Helper response exceeds 8 MiB")
_reply = _JSON({"value": _json.loads(_encoded)})
"""


async def run_python_helper(
    session: Session,
    source: str,
    *,
    inputs: dict[str, Any] | None = None,
    timeout: float | None = 120,
) -> Any:
    """Run a trusted helper and return its JSON result via the shell reply.

    The helper receives JSON inputs and an explicit reference to the notebook
    namespace. It must assign result. Do not print or display private data.
    Other clients with kernel execution rights still have access to its state.
    """
    data = json.dumps(inputs or {}, allow_nan=False, separators=(",", ":"))
    expression = (
        f"(lambda scope: (exec({source + _REPLY!r}, scope), scope['_reply'])[1])"
        f"({{'namespace': globals(), 'inputs': __import__('json').loads({data!r})}})"
    )
    reply = await session.execute(
        "pass",
        silent=True,
        store_history=False,
        stop_on_error=False,
        user_expressions={"helper": expression},
        timeout=timeout,
    )
    if getattr(reply, "timed_out", False) or getattr(reply, "outcome", None) == "unknown":
        raise RuntimeError("Kernel helper completion could not be confirmed")
    if reply.status != "ok":
        raise PythonHelperError(reply.stderr.strip() or "Kernel rejected helper request")
    item = (reply.user_expressions or {}).get("helper") or {}
    if item.get("status") == "error":
        # Tracebacks and exception messages may contain inputs.
        raise PythonHelperError(f"Python helper failed ({item.get('ename', 'unknown error')})")
    payload = (item.get("data") or {}).get("application/json")
    if item.get("status") != "ok" or not isinstance(payload, dict) or "value" not in payload:
        raise RuntimeError("Kernel did not return a JSON helper reply")
    return payload["value"]
