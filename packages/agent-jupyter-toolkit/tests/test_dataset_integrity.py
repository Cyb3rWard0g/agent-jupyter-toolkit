"""Dataset retries must describe what is actually bound and persisted."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import nbformat
import pytest

from agent_jupyter_toolkit.kernel.types import ExecutionResult
from agent_jupyter_toolkit.notebook import NotebookSession
from agent_jupyter_toolkit.notebook.datasets import (
    NotebookDatasets,
    _guarded_load,
    _legacy_loader,
    _loader,
    _plan,
)
from agent_jupyter_toolkit.notebook.transports.collab.transport import (
    CollabYjsDocumentTransport,
)
from agent_jupyter_toolkit.notebook.transports.local_file import LocalFileDocumentTransport


class LocalPython:
    """Run the generated commit code in an isolated namespace without network I/O."""

    def __init__(self):
        self.variables = {}
        self.calls = 0

    async def execute(self, code, **kwargs):
        self.calls += 1
        try:
            exec(code, self.variables)
        except ValueError:
            return ExecutionResult(status="error", execution_count=self.calls)
        return ExecutionResult(status="ok", execution_count=self.calls)


@pytest.mark.asyncio
async def test_commit_retries_verify_the_actual_frame_and_keep_user_changes(tmp_path):
    pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    pytest.importorskip("filelock")
    path = tmp_path / "sample.ipynb"
    doc = LocalFileDocumentTransport(str(path), autosave_delay=60)
    kernel = LocalPython()
    session = NotebookSession(kernel=kernel, doc=doc)
    store = NotebookDatasets(tmp_path / "datasets")
    await doc.start()
    try:
        plan = _plan(
            "operation", "samples", ["label"], 3, {"query": "SELECT label FROM samples\nLIMIT 3"}
        )
        start = await store.begin(session, **plan)
        dataset_id = start["dataset_id"]
        assert nbformat.read(path, as_version=4).metadata["ajt_notebook_id"]
        rows = [["a"], ["b"], [None]]
        assert (await store.append(session, dataset_id=dataset_id, index=0, rows=rows))["ok"]

        async def commit():
            return await store.commit(session, dataset_id=dataset_id, batch_count=1)

        first = await commit()
        assert first["ok"] and first["row_count"] == 3
        query, loader = nbformat.read(path, as_version=4).cells
        assert query.id == first["query_cell_id"]
        assert loader.execution_count == 1
        frame = kernel.variables["samples"]
        frame.attrs["note"] = "keep"
        assert await commit() == first
        assert frame is kernel.variables["samples"] and frame.attrs["note"] == "keep"

        for edited in (frame.head(1), frame.assign(label=["changed", "b", None]), frame.copy()):
            if edited.equals(frame):
                edited.attrs["notebook_import"] = {"query": "different"}
            kernel.variables["samples"] = edited
            assert (await commit())["error_code"] == "dataset_load_failed"
            assert kernel.variables["samples"] is edited

        kernel.variables["samples"] = frame
        await doc.set_cell_source_by_id(query.id, "Changed in the UI")
        calls = kernel.calls
        assert (await commit())["error_code"] == "dataset_query_changed"
        assert kernel.calls == calls
        assert (await doc.get_cell_by_id(query.id))["source"] == "Changed in the UI"

        await doc.set_cell_source_by_id(query.id, query.source)
        snapshot = next(store.root.glob("*/*.parquet"))
        await doc.set_cell_source_by_id(loader.id, _loader(str(snapshot), "samples"))
        assert await commit() == first
        upgraded = nbformat.read(path, as_version=4).cells[1]
        assert upgraded.id == loader.id and upgraded.source == loader.source
        # A swapped mount must fail replay before assignment, even with a valid Parquet file.
        frame.head(1).to_parquet(snapshot, engine="pyarrow")
        original = object()
        fresh = {"pd": original}
        with pytest.raises(ValueError, match="dataset changed"):
            exec(upgraded.source, fresh)
        assert "samples" not in fresh and "_read_samples" not in fresh
        assert fresh["pd"] is original
        snapshot.write_bytes(b"truncated")
        assert (await commit())["error_code"] == "invalid_dataset"
        assert kernel.variables["samples"] is frame
    finally:
        await doc.stop()


def test_upgraded_legacy_loader_checks_file_before_restoring_metadata(tmp_path):
    from hashlib import sha256

    pd = pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    path = tmp_path / "legacy.parquet"
    plan = _plan("operation", "samples", ["label"], 1, {"query": "SELECT 1"})
    pd.DataFrame({"label": ["first"]}).to_parquet(path)
    digest = sha256(path.read_bytes()).hexdigest()
    source = _legacy_loader(str(path), "id", plan, digest)
    variables = {}
    exec(source, variables)
    assert variables["samples"].attrs == {
        "ajt_dataset_id": "id",
        "notebook_import": plan["metadata"],
    }
    pd.DataFrame({"label": ["second"]}).to_parquet(path)
    with pytest.raises(ValueError, match="dataset changed"):
        exec(source, {})


def test_first_read_verifies_snapshot_before_binding(tmp_path):
    from hashlib import sha256

    pd = pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    path = tmp_path / "sample.parquet"
    plan = _plan("operation", "samples", ["label"], 1, {"query": "SELECT 'value' AS label"})
    for frame, wrong_id in (
        (pd.DataFrame({"label": ["value"]}), True),
        (pd.DataFrame({"other": ["value"]}), False),
        (pd.DataFrame({"label": ["value", "extra"]}), False),
    ):
        frame.attrs.update(
            ajt_dataset_id="wrong" if wrong_id else "id", notebook_import=plan["metadata"]
        )
        frame.to_parquet(path, engine="pyarrow")
        digest = sha256(path.read_bytes()).hexdigest()
        variables = {}
        with pytest.raises(ValueError, match="does not match"):
            exec(_guarded_load(str(path), "id", plan, digest, True), variables)
        assert "samples" not in variables


@pytest.mark.asyncio
async def test_collaboration_waits_for_query_and_executed_loader_in_one_revision():
    expected = {
        "query": {"cell_type": "markdown", "source": "## Query\n\n    SELECT 1"},
        "loader": {
            "cell_type": "code",
            "source": "load()\n",
            "execution_count": 5,
            "outputs": [{"output_type": "stream", "name": "stdout", "text": "saved\n"}],
        },
    }
    query = {"id": "query", **expected["query"]}
    loader = {"id": "loader", **expected["loader"]}
    revisions = [
        [query, {**loader, "execution_count": None, "outputs": []}],
        [query, {**loader, "outputs": []}],
        [{**query, "source": "old query"}, loader],
        [query, {**loader, "source": "old loader"}],
        [
            query,
            {
                **loader,
                "source": ["load()\n"],
                "outputs": [{**loader["outputs"][0], "text": ["saved\n"]}],
            },
        ],
    ]
    http = MagicMock()
    http.get.return_value.__aenter__.return_value = SimpleNamespace(
        raise_for_status=lambda: None,
        json=AsyncMock(side_effect=[{"content": {"cells": cells}} for cells in revisions]),
    )
    ws = SimpleNamespace(closed=False, send_bytes=AsyncMock())
    transport = SimpleNamespace(_path="capture.ipynb", _base="mock", _http=http, _ws=ws)
    await CollabYjsDocumentTransport.wait_until_persisted(transport, expected_cells=expected)
    assert http.get.call_count == len(revisions)
    assert ws.send_bytes.await_count == len(revisions) - 1
