"""
In-memory notebook buffer for staged edits.

This module provides NotebookBuffer, a lightweight, list-like wrapper over a
NotebookDocumentTransport. It allows staged, multi-step edits in memory and a
single commit to the underlying storage.
"""

from __future__ import annotations

import uuid
from collections.abc import MutableSequence
from copy import deepcopy
from typing import Any

import nbformat

from .cells import create_code_cell, create_markdown_cell
from .transport import NotebookDocumentTransport
from .utils import prepare_notebook_write


class NotebookBuffer(MutableSequence):
    """
    In-memory notebook buffer with explicit load/commit lifecycle.

    This class keeps a notebook model in memory for efficient, multi-step edits.
    Changes are only persisted when `commit()` is called.
    """

    def __init__(self, transport: NotebookDocumentTransport) -> None:
        self._transport = transport
        self._doc: dict[str, Any] | None = None
        self._saved: dict[str, Any] | None = None
        self._revision: str | None = None

    async def load(self) -> None:
        """Fetch the notebook from the transport into memory."""
        self._doc = await self._transport.fetch()
        self._revision = getattr(self._transport, "last_modified", None)
        self._saved = deepcopy(self._doc)

    async def commit(self) -> None:
        """Persist the in-memory notebook to the transport."""
        self._ensure_loaded()
        if not self.dirty:
            return
        # Freeze this commit so edits made during an awaited save stay pending.
        if self.nbformat_minor < 5:
            upgraded = nbformat.from_dict(deepcopy(self._doc))
            prepare_notebook_write(upgraded)
            self._doc = dict(upgraded)
        candidate = deepcopy(self._doc)
        save_snapshot = getattr(self._transport, "save_snapshot", None)
        if callable(save_snapshot):
            await save_snapshot(candidate, self._revision)
            self._revision = getattr(self._transport, "last_modified", None)
        else:
            await self._transport.save(candidate)
        self._saved = candidate

    @property
    def dirty(self) -> bool:
        """Include edits through mutable cell, output and metadata dictionaries."""
        return self._doc != self._saved

    @property
    def metadata(self) -> dict[str, Any]:
        """Notebook-level metadata."""
        self._ensure_loaded()
        return self._doc.setdefault("metadata", {})

    @metadata.setter
    def metadata(self, value: dict[str, Any]) -> None:
        self._ensure_loaded()
        self._doc["metadata"] = dict(value)

    @property
    def nbformat(self) -> int:
        """Notebook format major version."""
        self._ensure_loaded()
        return int(self._doc.get("nbformat", 4))

    @property
    def nbformat_minor(self) -> int:
        """Notebook format minor version."""
        self._ensure_loaded()
        return int(self._doc.get("nbformat_minor", 5))

    def __len__(self) -> int:
        self._ensure_loaded()
        return len(self._cells)

    def __getitem__(self, index: int) -> dict[str, Any]:
        self._ensure_loaded()
        return self._cells[index]

    def __setitem__(self, index: int, value: dict[str, Any]) -> None:
        self._ensure_loaded()
        cell = self._normalize_cell(value)
        self._cells[index] = cell

    def __delitem__(self, index: int) -> None:
        self._ensure_loaded()
        del self._cells[index]

    def insert(self, index: int, value: dict[str, Any]) -> None:
        self._ensure_loaded()
        cell = self._normalize_cell(value)
        self._cells.insert(index, cell)

    def append_code_cell(
        self,
        source: str,
        metadata: dict[str, Any] | None = None,
        outputs: list[dict[str, Any]] | None = None,
        execution_count: int | None = None,
    ) -> int:
        """Append a code cell and return its index."""
        self._ensure_loaded()
        cell = create_code_cell(
            source=source,
            metadata=metadata,
            outputs=outputs,
            execution_count=execution_count,
        )
        self._cells.append(self._normalize_cell(cell))
        return len(self._cells) - 1

    def append_markdown_cell(self, source: str, metadata: dict[str, Any] | None = None) -> int:
        """Append a markdown cell and return its index."""
        self._ensure_loaded()
        cell = create_markdown_cell(source=source, metadata=metadata)
        self._cells.append(self._normalize_cell(cell))
        return len(self._cells) - 1

    def set_cell_source(self, index: int, source: str) -> None:
        """Replace the source text for a cell."""
        self._ensure_loaded()
        self._cells[index]["source"] = source

    def update_cell_outputs(
        self, index: int, outputs: list[dict[str, Any]], execution_count: int | None
    ) -> None:
        """Replace outputs and execution count for a code cell."""
        self._ensure_loaded()
        cell = self._cells[index]
        if cell.get("cell_type") != "code":
            raise TypeError("update_cell_outputs requires a code cell")
        cell["outputs"] = list(outputs or [])
        cell["execution_count"] = execution_count

    # ---------- cell addressing by ID ----------

    def resolve_cell_index(self, cell_id: str) -> int:
        """Return the zero-based index of the cell matching *cell_id*.

        Unlike the async transport method, this operates on the in-memory
        buffer synchronously.

        Raises:
            KeyError: if no cell with the given ID exists in the buffer.
        """
        self._ensure_loaded()
        for idx, cell in enumerate(self._cells):
            if cell.get("id") == cell_id:
                return idx
        raise KeyError(f"No cell with id {cell_id!r}")

    def get_cell_by_id(self, cell_id: str) -> dict[str, Any]:
        """Return the cell whose ``id`` matches *cell_id*.

        Raises:
            KeyError: if no cell with the given ID exists in the buffer.
        """
        index = self.resolve_cell_index(cell_id)
        return self._cells[index]

    # ---------- cell reordering ----------

    def move_cell(self, from_index: int, to_index: int) -> None:
        """Move the cell at *from_index* to *to_index* in the buffer.

        The cell is removed from its current position and re-inserted so that
        it occupies *to_index* in the resulting list.

        Raises:
            IndexError: if either index is out of range ``[0..len-1]``.
        """
        self._ensure_loaded()
        n = len(self._cells)
        if from_index < 0 or from_index >= n:
            raise IndexError(f"move_cell: from_index {from_index} out of range 0..{n - 1}")
        if to_index < 0 or to_index >= n:
            raise IndexError(f"move_cell: to_index {to_index} out of range 0..{n - 1}")
        if from_index == to_index:
            return
        cell = self._cells.pop(from_index)
        self._cells.insert(to_index, cell)

    @property
    def _cells(self) -> list[dict[str, Any]]:
        return self._doc.setdefault("cells", [])

    def _ensure_loaded(self) -> None:
        if self._doc is None:
            raise RuntimeError("NotebookBuffer is not loaded. Call load() first.")

    def _normalize_cell(self, cell: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(cell, dict):
            cell = nbformat.from_dict(cell)
        if "id" not in cell:
            cell["id"] = uuid.uuid4().hex
        return cell
