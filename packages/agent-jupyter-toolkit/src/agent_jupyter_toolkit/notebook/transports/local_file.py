"""
Local file system notebook transport.

This module provides the LocalFileDocumentTransport class for reading and writing
Jupyter notebooks directly from the local file system using nbformat. This transport
is ideal for applications that need to work with .ipynb files stored locally.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import uuid
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import nbformat
from nbformat.notebooknode import NotebookNode

from ..cells import CellMove, cell_index
from ..config import local_notebook_path
from ..transport import NotebookDocumentTransport
from ..types import CellDeletedError, CellSourceChangedError
from ..utils import prepare_notebook_write, read_local_notebook, validate_notebook

log = logging.getLogger(__name__)


class LocalFileDocumentTransport(NotebookDocumentTransport):
    """
    Notebook transport backed by a local .ipynb file via `nbformat`.

    This transport provides direct file system access to Jupyter notebook files,
    using the standard nbformat library for reading and writing. It's ideal for
    local development, testing, and scenarios where notebooks need to be persisted
    to the local file system.

    Key Features:
        - Direct file system access with atomic writes
        - Full nbformat compatibility and validation
        - Automatic directory creation for notebook paths
        - Efficient in-memory operations with selective persistence
        - Thread-safe through synchronous file operations

    File Operations:
        - Each mutation reads the file, applies in-memory changes, then writes back
        - Uses atomic write operations (temp file + rename) to prevent corruption
        - Automatically creates parent directories as needed
        - Preserves NotebookNode structure for nbformat compatibility

    Concurrency:
        This transport serializes operations with an internal asyncio lock.
        For true multi-client collaboration, use a server-backed transport.

    Example:
        ```python
        transport = LocalFileDocumentTransport("/path/to/notebook.ipynb")

        await transport.start()  # Creates file if missing

        # Add content
        await transport.append_markdown_cell("# Local Analysis")
        code_idx = await transport.append_code_cell("import numpy as np")

        # Update with results
        outputs = [{"output_type": "execute_result", "data": {"text/plain": "42"}}]
        await transport.update_cell_outputs(code_idx, outputs, execution_count=1)

        # File is automatically saved (immediately by default)
        await transport.stop()  # Flush pending writes
        ```

    Lifecycle:
        - `start()` ensures the target file exists (creating a minimal notebook if not)
        - `stop()` flushes pending writes (if debounced)
        - Methods are idempotent where practical
    """

    def __init__(self, path: str, *, autosave_delay: float | None = None) -> None:
        """
        Initialize the local file transport.

        Args:
            path: Filesystem path to a .ipynb file. Parent directories will be created
                  automatically. The file itself will be created on `start()` if missing.
            autosave_delay: Optional debounce delay (seconds) for batching writes.
                            If None or 0, every change is written immediately.

        Example:
            ```python
            # Absolute path
            transport = LocalFileDocumentTransport("/home/user/notebooks/analysis.ipynb")

            # Relative path (resolved relative to current working directory)
            transport = LocalFileDocumentTransport("./notebooks/analysis.ipynb")
            ```
        """
        self._path = local_notebook_path(path)
        self._autosave_delay = autosave_delay if autosave_delay and autosave_delay > 0 else None
        self._on_change: list[Callable[[dict[str, Any]], None]] = []
        self._dirty_nb: NotebookNode | None = None
        self.last_modified: str | None = None
        self._pending_write: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    @property
    def selected_transport(self) -> str:
        """Return the active document transport name for diagnostics."""
        return "local-file"

    async def start(self) -> None:
        """
        Ensure the directory exists and create an empty notebook if absent.
        Idempotent.
        """
        async with self._lock:
            local_notebook_path(self._path)
            self._path.parent.mkdir(parents=True, exist_ok=True)
            if not self._path.exists():
                log.info("Creating new notebook at %s", self._path)
                nb = nbformat.v4.new_notebook()
                self._atomic_write(nb)

    async def stop(self) -> None:
        """Flush pending writes (if any)."""
        await self.flush()

    async def flush(self) -> None:
        """Persist queued edits immediately, retaining them on failure."""
        async with self._lock:
            await self._flush_pending_write()

    async def is_connected(self) -> bool:
        """Always True for local files (the file may still be missing before `start()`)."""
        return True

    async def fetch(self) -> dict[str, Any]:
        """Return a snapshot of the current notebook and record its revision."""
        async with self._lock:
            snapshot = nbformat.v4.writes(self._load_nb(), split_lines=False)
            self.last_modified = hashlib.sha256(snapshot.encode()).hexdigest()
            return json.loads(snapshot)

    async def save_snapshot(self, content: dict[str, Any], expected_revision: str | None) -> None:
        """Commit buffered edits immediately, even if ordinary writes are debounced."""
        node = nbformat.v4.to_notebook(deepcopy(content))
        prepare_notebook_write(node)
        async with self._lock:
            try:
                current = nbformat.v4.writes(self._load_nb(), split_lines=False)
            except FileNotFoundError as exc:
                raise RuntimeError(
                    "Notebook disappeared since load. Reload before saving."
                ) from exc
            if hashlib.sha256(current.encode()).hexdigest() != expected_revision:
                raise RuntimeError("Notebook changed since load. Reload before saving.")
            # No await between verification and atomic replacement. A pending
            # autosave is already included in the loaded snapshot.
            self._atomic_write(node)
            self._dirty_nb = None
            if self._pending_write:
                self._pending_write.cancel()
                self._pending_write = None
            snapshot = nbformat.v4.writes(node, split_lines=False)
            self.last_modified = hashlib.sha256(snapshot.encode()).hexdigest()
        for cb in self._on_change:
            cb({"op": "save"})

    async def get_cell(self, index: int) -> dict[str, Any]:
        """Return the cell at *index* as a plain dict.

        Reads the notebook from the local file (or dirty buffer) and
        extracts the requested cell.  For local files there is no way
        to avoid reading the whole file, but we skip the full JSON
        round-trip that ``fetch()`` performs.
        """
        async with self._lock:
            nb = self._load_nb()
            if index < 0 or index >= len(nb.cells):
                raise IndexError(f"get_cell: index {index} out of range 0..{len(nb.cells) - 1}")
            return json.loads(json.dumps(nb.cells[index]))

    async def cell_count(self) -> int:
        """Return the number of cells in the notebook."""
        async with self._lock:
            nb = self._load_nb()
            return len(nb.cells)

    async def get_cell_source(self, index: int) -> str:
        """Return the source text of the cell at *index*."""
        async with self._lock:
            nb = self._load_nb()
            if index < 0 or index >= len(nb.cells):
                raise IndexError(
                    f"get_cell_source: index {index} out of range 0..{len(nb.cells) - 1}"
                )
            return nb.cells[index]["source"]

    async def save(self, content: dict[str, Any]) -> None:
        """
        Overwrite the notebook with the provided nbformat-like dict.
        """
        nb = nbformat.v4.to_notebook(deepcopy(content))
        async with self._lock:
            await self._queue_write(nb)
        for cb in self._on_change:
            cb({"op": "save"})

    async def append_code_cell(
        self,
        source: str,
        metadata: dict[str, Any] | None = None,
        tags: list[str] | None = None,
    ) -> int:
        """
        Append a code cell and return its zero-based index.
        """
        index, _ = await self.append_code_cell_with_id(source, metadata=metadata, tags=tags)
        return index

    async def append_code_cell_with_id(
        self,
        source: str,
        metadata: dict[str, Any] | None = None,
        tags: list[str] | None = None,
    ) -> tuple[int, str]:
        """Append a code cell and return its index and ID atomically."""
        async with self._lock:
            nb = self._load_nb()
            cell = nbformat.v4.new_code_cell(source)
            cell["id"] = cell.get("id") or uuid.uuid4().hex
            cell["metadata"].update(metadata or {})
            if tags is not None:
                _validate_tags(tags)
                cell["metadata"].setdefault("tags", [])
                cell["metadata"]["tags"] = list(set(cell["metadata"]["tags"]).union(tags))
            nb.cells.append(cell)
            await self._queue_write(nb)
            idx = len(nb.cells) - 1
            cell_id = str(cell["id"])
        for cb in self._on_change:
            cb(
                {
                    "op": "cells-mutated",
                    "kind": "append_code",
                    "index": idx,
                    "cell_id": cell_id,
                }
            )
        return idx, cell_id

    async def insert_code_cell(
        self,
        index: int,
        source: str,
        metadata: dict[str, Any] | None = None,
        tags: list[str] | None = None,
    ) -> None:
        """
        Insert a code cell at a specific index (0..len). `len` means append.
        Raises IndexError if out of range.
        """
        async with self._lock:
            nb = self._load_nb()
            if index < 0 or index > len(nb.cells):
                raise IndexError(f"insert_code_cell: index {index} out of range 0..{len(nb.cells)}")

            cell = nbformat.v4.new_code_cell(source)
            cell["id"] = cell.get("id") or uuid.uuid4().hex
            cell["metadata"].update(metadata or {})
            if tags is not None:
                _validate_tags(tags)
                cell["metadata"].setdefault("tags", [])
                cell["metadata"]["tags"] = list(set(cell["metadata"]["tags"]).union(tags))

            nb.cells.insert(index, cell)
            await self._queue_write(nb)
        for cb in self._on_change:
            cb({"op": "cells-mutated", "kind": "insert_code", "index": index})

    async def update_cell_outputs(
        self,
        index: int,
        outputs: list[dict[str, Any]],
        execution_count: int | None,
    ) -> None:
        """
        Replace outputs and execution count of the code cell at `index`.
        Raises IndexError if the index is out of range.
        """
        if not isinstance(outputs, list) or not all(
            isinstance(o, (dict, NotebookNode)) for o in outputs
        ):
            raise TypeError("update_cell_outputs: 'outputs' must be a list of nbformat-like dicts")

        async with self._lock:
            nb = self._load_nb()
            if index < 0 or index >= len(nb.cells):
                raise IndexError(
                    f"update_cell_outputs: index {index} out of range 0..{len(nb.cells) - 1}"
                )
            if nb.cells[index].get("cell_type") != "code":
                raise TypeError("update_cell_outputs requires a code cell")

            _set_outputs(nb.cells[index], outputs, execution_count)
            await self._queue_write(nb)
        for cb in self._on_change:
            cb({"op": "cells-mutated", "kind": "outputs", "index": index})

    async def update_cell_outputs_by_id(
        self,
        cell_id: str,
        outputs: list[dict[str, Any]],
        execution_count: int | None,
        *,
        expected_source: str | None = None,
    ) -> int:
        """Resolve and update a cell under one file-transport lock."""
        _validate_outputs(outputs)
        async with self._lock:
            nb = self._load_nb()
            for index, cell in enumerate(nb.cells):
                if cell.get("id") != cell_id:
                    continue
                matched_index = index
                if cell.get("cell_type") != "code":
                    raise TypeError("update_cell_outputs_by_id requires a code cell")
                if expected_source is not None and cell.get("source") != expected_source:
                    raise CellSourceChangedError(
                        f"Cell {cell_id!r} source changed during execution"
                    )
                _set_outputs(cell, outputs, execution_count)
                await self._queue_write(nb)
                break
            else:
                raise CellDeletedError(f"Cell {cell_id!r} was deleted")
        for cb in self._on_change:
            cb(
                {
                    "op": "cells-mutated",
                    "kind": "outputs",
                    "index": matched_index,
                    "cell_id": cell_id,
                }
            )
        return matched_index

    async def update_cell_outputs_delta(
        self,
        index: int,
        outputs: list[dict[str, Any]],
        execution_count: int | None,
        *,
        updated_indices: set[int] | None = None,
        cleared: bool = False,
    ) -> None:
        """
        Incremental output update for local files.

        Local files do not support partial updates efficiently, so we replace
        the full outputs list.
        """
        await self.update_cell_outputs(index, outputs, execution_count)

    async def append_markdown_cell(
        self,
        source: str,
        tags: list[str] | None = None,
    ) -> int:
        """
        Append a markdown cell and return its zero-based index.
        """
        async with self._lock:
            nb = self._load_nb()
            cell = nbformat.v4.new_markdown_cell(source)
            cell["id"] = cell.get("id") or uuid.uuid4().hex
            if tags is not None:
                _validate_tags(tags)
                cell["metadata"].setdefault("tags", [])
                cell["metadata"]["tags"] = list(set(cell["metadata"]["tags"]).union(tags))
            nb.cells.append(cell)
            await self._queue_write(nb)
        idx = len(nb.cells) - 1
        for cb in self._on_change:
            cb({"op": "cells-mutated", "kind": "append_markdown", "index": idx})
        return idx

    async def insert_markdown_cell(
        self,
        index: int,
        source: str,
        tags: list[str] | None = None,
    ) -> None:
        """
        Insert a markdown cell at a specific index (0..len). `len` means append.
        Raises IndexError if out of range.
        """
        async with self._lock:
            nb = self._load_nb()
            if index < 0 or index > len(nb.cells):
                raise IndexError(
                    f"insert_markdown_cell: index {index} out of range 0..{len(nb.cells)}"
                )

            cell = nbformat.v4.new_markdown_cell(source)
            cell["id"] = cell.get("id") or uuid.uuid4().hex
            if tags is not None:
                _validate_tags(tags)
                cell["metadata"].setdefault("tags", [])
                cell["metadata"]["tags"] = list(set(cell["metadata"]["tags"]).union(tags))

            nb.cells.insert(index, cell)
            await self._queue_write(nb)
        for cb in self._on_change:
            cb({"op": "cells-mutated", "kind": "insert_markdown", "index": index})

    async def set_cell_source(self, index: int, source: str) -> None:
        """
        Replace the source text of the cell at `index` (code or markdown).
        Raises IndexError if out of range.
        """
        async with self._lock:
            nb = self._load_nb()
            if index < 0 or index >= len(nb.cells):
                raise IndexError(
                    f"set_cell_source: index {index} out of range 0..{len(nb.cells) - 1}"
                )
            nb.cells[index]["source"] = source
            await self._queue_write(nb)
        for cb in self._on_change:
            cb({"op": "cells-mutated", "kind": "set_source", "index": index})

    async def set_cell_source_by_id(
        self,
        cell_id: str,
        source: str,
        *,
        expected_source: str | None = None,
    ) -> int:
        """Resolve, verify, and update a cell under one file lock."""
        async with self._lock:
            nb = self._load_nb()
            for index, cell in enumerate(nb.cells):
                if cell.get("id") != cell_id:
                    continue
                matched_index = index
                if expected_source is not None and cell.get("source") != expected_source:
                    raise CellSourceChangedError(f"Cell {cell_id!r} source changed before update")
                cell["source"] = source
                await self._queue_write(nb)
                break
            else:
                raise CellDeletedError(f"Cell {cell_id!r} was deleted")
        for cb in self._on_change:
            cb(
                {
                    "op": "cells-mutated",
                    "kind": "set_source",
                    "index": matched_index,
                    "cell_id": cell_id,
                }
            )
        return matched_index

    async def delete_cell(self, index: int) -> None:
        await self._delete_cell(index)

    async def delete_cell_by_id(self, cell_id: str) -> int:
        return await self._delete_cell(cell_id)

    async def _delete_cell(self, target: int | str) -> int:
        async with self._lock:
            nb = self._load_nb()
            index = cell_index(nb.cells, target)
            del nb.cells[index]
            await self._queue_write(nb)
        for cb in self._on_change:
            cb({"op": "cells-mutated", "kind": "delete", "index": index})
        return index

    # ---------- cell addressing by ID ----------

    async def get_metadata(self) -> dict[str, Any]:
        """Return a copy of the notebook-level metadata dict."""
        async with self._lock:
            nb = self._load_nb()
            meta = nb.get("metadata", {})
            return json.loads(json.dumps(dict(meta)))

    async def update_metadata(self, updates: dict[str, Any]) -> None:
        """Shallow-merge *updates* into notebook-level metadata and persist."""
        if not isinstance(updates, dict):
            raise TypeError("update_metadata: 'updates' must be a dict")
        async with self._lock:
            nb = self._load_nb()
            nb["metadata"].update(updates)
            await self._queue_write(nb)
        for cb in self._on_change:
            cb({"op": "metadata-updated", "keys": list(updates.keys())})

    async def update_metadata_map(
        self,
        key: str,
        updates: dict[str, Any],
        *,
        removals: list[str] | None = None,
    ) -> None:
        """Atomically merge entries into a mapping-valued metadata field."""
        if not isinstance(key, str):
            raise TypeError("update_metadata_map: 'key' must be a string")
        if not isinstance(updates, dict):
            raise TypeError("update_metadata_map: 'updates' must be a dict")
        try:
            sanitized = json.loads(json.dumps(updates, allow_nan=False))
        except (TypeError, ValueError) as exc:
            raise TypeError("update_metadata_map: values must be JSON-compatible") from exc

        removed = list(removals or [])
        if not all(isinstance(entry, str) for entry in removed):
            raise TypeError("update_metadata_map: 'removals' must contain only strings")

        async with self._lock:
            nb = self._load_nb()
            current = nb["metadata"].get(key, {})
            if not isinstance(current, dict):
                raise TypeError(f"Notebook metadata {key!r} is not a mapping")
            merged = dict(current)
            for entry in removed:
                merged.pop(entry, None)
            merged.update(sanitized)
            nb["metadata"][key] = merged
            await self._queue_write(nb)
        for cb in self._on_change:
            cb({"op": "metadata-map-updated", "key": key, "keys": list(sanitized)})

    async def resolve_cell_index(self, cell_id: str) -> int:
        """Return the zero-based index of the cell matching *cell_id*.

        Raises:
            KeyError: if no cell with the given ID exists.
        """
        async with self._lock:
            nb = self._load_nb()
            for idx, cell in enumerate(nb.cells):
                if cell.get("id") == cell_id:
                    return idx
        raise KeyError(f"No cell with id {cell_id!r}")

    async def get_cell_by_id(self, cell_id: str) -> dict[str, Any]:
        """Return the cell whose ``id`` matches *cell_id* as a plain dict.

        Raises:
            KeyError: if no cell with the given ID exists.
        """
        async with self._lock:
            nb = self._load_nb()
            for cell in nb.cells:
                if cell.get("id") == cell_id:
                    return json.loads(json.dumps(dict(cell)))
        raise KeyError(f"No cell with id {cell_id!r}")

    # ---------- cell reordering ----------

    async def move_cell(self, from_index: int, to_index: int) -> None:
        await self._move_cell(CellMove(from_index, to_index))

    async def move_cell_by_id(
        self,
        cell_id: str,
        to_index: int | None = None,
        *,
        before_cell_id: str | None = None,
        after_cell_id: str | None = None,
    ) -> tuple[int, int]:
        return await self._move_cell(CellMove(cell_id, to_index, before_cell_id, after_cell_id))

    async def _move_cell(self, operation: CellMove) -> tuple[int, int]:
        async with self._lock:
            nb = self._load_nb()
            from_index, to_index = operation.indices(nb.cells)
            if from_index == to_index:
                return from_index, to_index
            cell = nb.cells.pop(from_index)
            nb.cells.insert(to_index, cell)
            await self._queue_write(nb)
        for cb in self._on_change:
            cb(
                {
                    "op": "cells-mutated",
                    "kind": "move",
                    "index": to_index,
                    "from": from_index,
                    "to": to_index,
                }
            )

        return from_index, to_index

    def on_change(self, cb: Callable[[dict[str, Any]], None]) -> None:
        """
        Register a callback invoked after `save()` or a cell mutation.
        Callback signature: `cb(event: Dict[str, Any]) -> None`.
        """
        self._on_change.append(cb)

    def _read_nb(self) -> NotebookNode:
        """Centralized reader (nbformat v4)."""
        local_notebook_path(self._path)
        return read_local_notebook(self._path)

    def _load_nb(self) -> NotebookNode:
        """Return the working notebook (dirty buffer wins)."""
        return deepcopy(self._dirty_nb) if self._dirty_nb is not None else self._read_nb()

    async def _queue_write(self, nb: NotebookNode) -> None:
        """Persist immediately or debounce writes based on autosave_delay."""
        prepare_notebook_write(nb)
        if self._autosave_delay is None:
            self._atomic_write(nb)
            return

        self._dirty_nb = nb

        if self._pending_write and not self._pending_write.done():
            self._pending_write.cancel()
        self._pending_write = asyncio.create_task(self._delayed_write())

    async def _delayed_write(self) -> None:
        try:
            await asyncio.sleep(self._autosave_delay or 0)
        except asyncio.CancelledError:
            return
        nb = self._dirty_nb
        if nb is None:
            return
        try:
            self._atomic_write(nb)
        except Exception:
            # The next edit or stop() retries this snapshot and reports persistent errors.
            log.exception("Background notebook save failed for %s", self._path)
        else:
            self._dirty_nb = None

    async def _flush_pending_write(self) -> None:
        if self._pending_write and not self._pending_write.done():
            self._pending_write.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._pending_write
        self._pending_write = None
        if self._dirty_nb is not None:
            self._atomic_write(self._dirty_nb)
            self._dirty_nb = None

    def _atomic_write(self, nb) -> None:
        """
        Write notebook content atomically to avoid partial/corrupted files.

        Strategy:
            - write to a temporary file in the same directory
            - replace the target path in a single operation
        """
        local_notebook_path(self._path)
        validate_notebook(nb)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp_name: str | None = None
        try:
            with NamedTemporaryFile(
                "w", delete=False, dir=self._path.parent, encoding="utf-8"
            ) as tf:
                tmp_name = tf.name
                nbformat.write(nb, tf)
            Path(tmp_name).replace(self._path)
        finally:
            if tmp_name:
                Path(tmp_name).unlink(missing_ok=True)


def _validate_tags(tags: list[str]) -> None:
    """Ensure tags is a list of strings (raise TypeError otherwise)."""
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise TypeError("tags must be a list of strings")


def _validate_outputs(outputs: list[dict[str, Any]]) -> None:
    if not isinstance(outputs, list) or not all(
        isinstance(output, (dict, NotebookNode)) for output in outputs
    ):
        raise TypeError("outputs must be a list of nbformat-like dicts")


def _set_outputs(
    cell: NotebookNode,
    outputs: list[dict[str, Any]],
    execution_count: int | None,
) -> None:
    _validate_outputs(outputs)
    cell["outputs"] = [
        output if isinstance(output, NotebookNode) else nbformat.from_dict(output)
        for output in outputs
    ]
    cell["execution_count"] = execution_count
