"""Optional nbclient-backed batch notebook execution."""

from __future__ import annotations

import json
from typing import Any

import nbformat

from .utils import read_v4, validate_notebook


async def execute_notebook_batch(
    notebook: dict[str, Any],
    *,
    kernel_name: str | None = "python3",
    timeout: int | None = 120,
    allow_errors: bool = False,
    cwd: str | None = None,
) -> dict[str, Any]:
    """Execute a copied notebook with a dedicated nbclient-owned kernel.

    ``timeout`` is an integer number of seconds per cell, as required by nbclient.
    Pass kernel_name=None only for trusted input to select its embedded kernelspec.
    """
    try:
        from nbclient import NotebookClient
    except ImportError as exc:
        raise RuntimeError(
            "Batch execution requires the 'agent-jupyter-toolkit[batch]' extra"
        ) from exc

    node = read_v4(notebook)
    options: dict[str, Any] = {"timeout": timeout, "allow_errors": allow_errors}
    if kernel_name is not None:
        if not kernel_name.strip():
            raise ValueError("Pass a kernel name or None to use the embedded kernelspec")
        options["kernel_name"] = kernel_name
    if cwd:
        options["resources"] = {"metadata": {"path": cwd}}
    client = NotebookClient(node, **options)
    executed = await client.async_execute()
    validate_notebook(executed)
    return json.loads(nbformat.writes(executed, version=4, split_lines=False))
