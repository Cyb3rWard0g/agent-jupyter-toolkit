import json

import nbformat
import pytest

from agent_jupyter_toolkit.notebook import execute_notebook_batch

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("options", [{}, {"timeout": 30}])
async def test_nbclient_batch_execution_preserves_clear_and_display_updates(options):
    pytest.importorskip("nbclient")
    notebook = {
        "cells": [
            {
                "cell_type": "code",
                "execution_count": None,
                "id": "batch-cell",
                "metadata": {},
                "outputs": [],
                "source": (
                    "from IPython.display import display\n"
                    "handle = display('before', display_id=True)\n"
                    "handle.update('after')"
                ),
            }
        ],
        "metadata": {},
        "nbformat": 4,
        "nbformat_minor": 5,
    }

    result = await execute_notebook_batch(notebook, **options)

    outputs = result["cells"][0]["outputs"]
    assert len(outputs) == 1
    assert "after" in outputs[0]["data"]["text/plain"]
    assert notebook["cells"][0]["outputs"] == []


async def test_batch_decodes_multiline_source_without_mutating_input():
    pytest.importorskip("nbclient")
    node = nbformat.v4.new_notebook(cells=[nbformat.v4.new_code_cell("a=2\na+a")])
    raw = json.loads(nbformat.writes(node))
    result = await execute_notebook_batch(raw, timeout=15)
    assert result["cells"][0]["outputs"][0]["data"]["text/plain"] == "4"
    assert raw["cells"][0]["source"] == ["a=2\n", "a+a"]
    assert not raw["cells"][0]["outputs"]


async def test_batch_embedded_kernelspec_is_opt_in(monkeypatch):
    nbclient = pytest.importorskip("nbclient")
    calls = []

    async def capture(self):
        calls.append(self.create_kernel_manager().kernel_name)
        return self.nb

    monkeypatch.setattr(nbclient.NotebookClient, "async_execute", capture)
    node = nbformat.v4.new_notebook(
        metadata={"kernelspec": {"name": "custom", "display_name": "Custom"}}
    )
    await execute_notebook_batch(node)
    await execute_notebook_batch(node, kernel_name=None)
    assert calls == ["python3", "custom"]
    with pytest.raises(ValueError):
        await execute_notebook_batch(node, kernel_name="")
    with pytest.raises(ValueError):
        await execute_notebook_batch({"nbformat": 3})
