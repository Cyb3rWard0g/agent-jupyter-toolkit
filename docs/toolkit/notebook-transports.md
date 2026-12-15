# Notebook Transports

The notebook subsystem provides a transport abstraction over Jupyter notebook
documents. It supports three storage backends through the
`NotebookDocumentTransport` protocol, plus higher-level wrappers for common
workflows.

## Transport Protocol

All notebook transports implement the `NotebookDocumentTransport` runtime-checkable
protocol. This provides a uniform interface regardless of backing storage:

```python
from agent_jupyter_toolkit.notebook import NotebookDocumentTransport

# All transports implement:
await transport.start()
await transport.stop()
await transport.is_connected()
await transport.fetch()              # → nbformat dict
await transport.save(content)
await transport.append_code_cell(source, metadata=None, tags=None)
await transport.append_code_cell_with_id(source, metadata=None, tags=None)
await transport.insert_code_cell(index, source, metadata=None, tags=None)
await transport.append_markdown_cell(source, tags=None)
await transport.insert_markdown_cell(index, source, tags=None)
await transport.update_cell_outputs(index, outputs, execution_count)
await transport.set_cell_source(index, source)
await transport.set_cell_source_by_id(cell_id, source, expected_source=None)
await transport.get_cell(index)
await transport.cell_count()
await transport.get_cell_source(index)
await transport.delete_cell(index)
await transport.resolve_cell_index(cell_id)
await transport.get_cell_by_id(cell_id)
await transport.move_cell(from_index, to_index)
await transport.get_metadata()
await transport.update_metadata(updates)
await transport.update_metadata_map(key, updates, removals=None)
transport.on_change(callback)
```

All cell indices are **zero-based**. Out-of-range indices raise `IndexError`.

## Transport Implementations

### 1. Local File Transport

Reads and writes `.ipynb` files directly on the filesystem.

```python
from agent_jupyter_toolkit.notebook import make_document_transport

transport = make_document_transport(
    "local",
    local_path="notebooks/analysis.ipynb",
    remote_base=None,
    remote_path=None,
    token=None,
    headers_json=None,
    create_if_missing=True,
)
```

Features:
- Thread-safe read/write via asyncio lock
- Atomic saves (write to temp file, then rename)
- Full nbformat validation before replacing the file
- Stable cell-ID and expected-source checks for output persistence
- Atomic append/source-by-ID mutations for execution workflows
- Optional **debounced autosave** — batches rapid edits into a single write
- Path security via configurable allowlist (see [Configuration](configuration.md))

#### Autosave

```python
transport = make_document_transport(
    "local",
    local_path="analysis.ipynb",
    remote_base=None,
    remote_path=None,
    token=None,
    headers_json=None,
    local_autosave_delay=2.0,  # seconds
)
```

With autosave enabled, `save()` is debounced — multiple rapid writes within
the delay window are coalesced into a single disk write. Call
`await transport.flush()` to force an immediate write. Closing retries pending
writes. If the final write fails, the session and workspace propagate that error
after cleanup. An explicit `NotebookBuffer.commit()` writes immediately.

### 2. Contents API Transport

Communicates with a Jupyter Server via the [Contents REST API](https://jupyter-server.readthedocs.io/en/latest/developers/rest-api.html).

```python
transport = make_document_transport(
    "server",
    local_path=None,
    remote_base="http://localhost:8888",
    remote_path="notebooks/analysis.ipynb",
    token="YOUR_TOKEN",
    headers_json=None,
    create_if_missing=True,
)
```

Features:
- `GET /api/contents/{path}` for fetch
- `PUT /api/contents/{path}` for save
- Token and cookie-based authentication
- Automatic notebook creation via PUT when `create_if_missing=True`
- Candidate validation before PUT and snapshot-bound freshness checks for `NotebookBuffer`
- Stable cell IDs captured in the serialized append mutation

Contents freshness checks use a GET followed by a PUT, so they cannot provide an
atomic compare-and-swap against another writer. Use collaboration mode for
concurrent editing. A buffer retains the revision from its own `load()` call;
another reader cannot refresh that buffer's revision implicitly.

### 3. Collaborative Yjs/CRDT Transport

Real-time collaborative editing using the Yjs/CRDT protocol over WebSocket.
Requires `jupyter-collaboration` on the server.

```python
transport = make_document_transport(
    "server",
    local_path=None,
    remote_base="http://localhost:8888",
    remote_path="notebooks/shared.ipynb",
    token="YOUR_TOKEN",
    headers_json=None,
    prefer_collab=True,
    collaboration_mode="preferred",
    create_if_missing=True,
)
```

Features:
- Real-time document sync via Yjs/CRDT (pycrdt)
- Conflict-free concurrent editing from multiple clients
- Cell mutations applied as CRDT operations (merge, don't overwrite)
- Output updates mutate the shared cell's output array and execution count in
  place, preserving concurrent source and metadata edits
- State-vector deltas whose baseline advances only after a successful send;
  failed WebSocket sends remain retryable and propagate to the caller
- **Awareness protocol** — broadcast presence metadata (cursors, user info)
- Automatic reconnection and state recovery
- **Default empty cell stripping** — only a notebook created by this client has
  its untouched, metadata-free placeholder removed; meaningful blank cells are
  preserved
- Required/preferred/disabled selection with classified preferred-mode fallback
- Shared notebook metadata uses per-key CRDT updates. Mapping-valued fields can
  also use entry-level shared maps, so separate agents installing different
  dependencies converge without replacing the dependency manifest

`collaboration_mode="required"` propagates every collaboration startup error.
`"preferred"` falls back to Contents only for an unsupported collaboration API
(HTTP 400, 404, 405, 426, or 501). Authentication, permission, malformed-response,
and transient connection failures retain their original errors. `"disabled"`
uses Contents directly. The older `prefer_collab` boolean maps to preferred or
disabled when no explicit mode is supplied.

#### Awareness (presence metadata)

```python
# Set your identity/state (visible to other connected clients)
await transport.set_awareness_state({
    "user": {"name": "agent-1", "role": "assistant"},
    "cursor": {"cell": 3, "line": 10},
})

# Read all connected clients' awareness states
states = await transport.get_awareness_states()
for client_id, state in states.items():
    print(f"Client {client_id}: {state}")
```

Awareness metadata is ephemeral — it is not persisted in the `.ipynb` file.
It disappears when a client disconnects.

#### Change observers

```python
def on_doc_change(event: dict):
    print(f"Document changed: {event}")

transport.on_change(on_doc_change)
```

Events include `{"op": "y-update"}` for CRDT state changes, and
`{"op": "cells-mutated", "index": N}` for individual cell mutations.

## Factory Function

`make_document_transport()` selects the appropriate implementation:

```python
from agent_jupyter_toolkit.notebook import make_document_transport

transport = make_document_transport(
    mode,            # "local" or "server"
    local_path=...,
    remote_base=...,
    remote_path=...,
    token=...,
    headers_json=...,
    prefer_collab=False,
    collaboration_mode=None,
    create_if_missing=False,
    local_autosave_delay=None,
)
```

| `mode` | Collaboration mode | Result |
|--------|----------------|--------|
| `"local"` | — | `LocalFileDocumentTransport` |
| `"server"` | `disabled` | `ContentsApiDocumentTransport` |
| `"server"` | `preferred` | Collaboration with classified Contents fallback |
| `"server"` | `required` | `CollabYjsDocumentTransport`; no fallback |
| `"none"` | — | Execution only. Document mutations fail. |

Unknown modes and incomplete local or server paths raise `ValueError`.

## NotebookSession

`NotebookSession` combines a kernel session with a document transport for a
complete "execute code → persist results" workflow:

```python
from agent_jupyter_toolkit.kernel import create_session, SessionConfig
from agent_jupyter_toolkit.notebook import NotebookSession, make_document_transport

kernel = create_session(SessionConfig(mode="local"))
doc = make_document_transport("local", local_path="analysis.ipynb",
                              remote_base=None, remote_path=None,
                              token=None, headers_json=None,
                              create_if_missing=True)

async with NotebookSession(kernel=kernel, doc=doc) as nb:
    # Append and execute a code cell
    idx, result = await nb.append_and_run("print('hello')")

    # Update an existing cell
    result = await nb.run_at(0, "print('updated')")

    # Add a markdown cell
    idx = await nb.run_markdown("# Results")

    # Check connectivity
    connected = await nb.is_connected()
```

### Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `start()` | `None` | Start kernel then document (idempotent) |
| `stop()` | `None` | Stop document then kernel (fault-tolerant) |
| `append_and_run(code, timeout=None)` | `(int, ExecutionResult)` | Append cell, execute, stream outputs |
| `run_at(index, code, timeout=None)` | `ExecutionResult` | Replace cell source and execute. Raises `TypeError` if the target is not a code cell. |
| `run_markdown(text, index=None)` | `int` | Insert/append a markdown cell |
| `run_all(stop_on_error=True, timeout=None)` | `RunAllResult` | Execute every code cell in notebook order |
| `restart_and_run_all(stop_on_error=True, timeout=None)` | `RunAllResult` | Restart kernel, then run all code cells from a clean state |
| `is_connected()` | `bool` | Both kernel and document are live |

Append, existing-cell execution, markdown insertion, run-all, and
restart-and-run-all are serialized per `NotebookSession`. An appended cell's ID
is captured in the append mutation, and existing-cell source replacement
resolves and checks the original ID in the write mutation. Output delivery
therefore stays attached to the intended cell when another client inserts or
moves cells.

### Streaming behavior

During execution, outputs are streamed to the document cell in real time:

1. Ordered IOPub state snapshots update the cell during execution
2. Execution count changes propagate to the cell
3. Deferred clears wait for replacement output and display IDs update in place
4. A final authoritative write with normalized nbformat outputs happens at the
   end of execution

The cell ID and original source are checked on every write. If the cell is
deleted or edited while code runs, execution remains successful but the result
contains `persistence_status="error"` and the conflict; output is never redirected
to the cell that later occupies the same numeric index. Cross-cell display update
failures are reported through the same persistence fields.

A failed collaboration send uses the same result contract: kernel execution may
still have `status="ok"` while `persistence_status="error"` identifies the
delivery failure.

Display handles can target several cells. Rerunning a target cell, replacing its
outputs, or restarting the kernel invalidates its old display registrations.
Run-all results retain each cell's persistence and timeout details; the aggregate
status is an error if either execution or persistence fails.

## Validation and normalization

Transport saves validate a deep copy and never repair the caller's notebook as
a side effect. Duplicate cell IDs and other schema violations fail before a
local atomic replace or Contents API PUT.

The local and Contents readers use v4 decoding to join multiline text in
sources, streams, rich outputs and attachments. JSON arrays stay arrays.
Editing an older v4 notebook upgrades it on first write and persists cell IDs.
For v4.5, a missing ID raises a validation error. To repair a malformed file,
load its raw JSON into a `NotebookNode` and inspect the normalized copy before
saving it.

```python
from agent_jupyter_toolkit.notebook.utils import normalize_notebook, validate_notebook

validate_notebook(notebook)  # raises; does not mutate notebook
changes, repaired = normalize_notebook(notebook)
if changes:
    await transport.save(repaired)
```

This makes generated cell IDs and stripped invalid metadata visible before
data is written.

## NotebookBuffer

An in-place change to cell contents or metadata marks the buffer dirty.
A failed save keeps edits pending. Stale snapshots raise a conflict on local,
Contents and collaborative transports. Reload and reapply the intended changes
when another writer has changed or renamed the notebook.

Local and Contents checks precede the write and cannot exclude a simultaneous
external write. Prefer collaboration for multiple writers. Collaborative commits
apply a revision-checked YNotebook update. Use `update_metadata_map` for shared
metadata maps. A live update can precede the server's autosave.

`NotebookBuffer` is an in-memory, `MutableSequence`-based wrapper for staged
edits with explicit commit:

```python
from agent_jupyter_toolkit.notebook import NotebookBuffer, make_document_transport

transport = make_document_transport("local", local_path="notebook.ipynb",
                                    remote_base=None, remote_path=None,
                                    token=None, headers_json=None)

buf = NotebookBuffer(transport)
await buf.load()

# Stage edits in memory (no disk I/O)
buf.append_code_cell("x = 1")
buf.append_markdown_cell("# Header")
buf.set_cell_source(0, "x = 42")

print(buf.dirty)  # True
print(len(buf))   # 2

# Single write to persist everything
await buf.commit()
print(buf.dirty)  # False
```

### Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `load()` | `None` | Fetch notebook from transport into memory |
| `commit()` | `None` | Persist in-memory notebook if dirty |
| `append_code_cell(source, ...)` | `int` | Add code cell, return index |
| `append_markdown_cell(source, ...)` | `int` | Add markdown cell, return index |
| `set_cell_source(index, source)` | `None` | Replace cell source text |
| `update_cell_outputs(index, outputs, count)` | `None` | Replace cell outputs |

`NotebookBuffer` also supports standard `MutableSequence` operations:
`__getitem__`, `__setitem__`, `__delitem__`, `__len__`, `insert()`.

### Properties

| Property | Type | Description |
|----------|------|-------------|
| `dirty` | `bool` | Has uncommitted changes |
| `metadata` | `dict` | Notebook-level metadata (read/write) |
| `nbformat` | `int` | Major format version |
| `nbformat_minor` | `int` | Minor format version |

## Cell Creation Helpers

Low-level helpers for creating nbformat-compliant cells:

```python
from agent_jupyter_toolkit.notebook import create_code_cell, create_markdown_cell

code_cell = create_code_cell(
    source="import pandas as pd",
    metadata={"tags": ["setup"]},
    outputs=[],
    execution_count=None,
)

md_cell = create_markdown_cell(
    source="# Introduction\n\nThis notebook analyzes...",
    metadata={"tags": ["documentation"]},
)
```

Both return `nbformat.NotebookNode` instances.

## Result Types

| Type | Fields | Description |
|------|--------|-------------|
| `NotebookCodeExecutionResult` | `status`, `cell_index`, `stdout`, `stderr`, `outputs`, `text_outputs`, `formatted_output`, `error_message`, `elapsed_seconds` | Enhanced execution result with notebook context |
| `NotebookMarkdownCellResult` | `status`, `cell_index`, `error_message`, `elapsed_seconds` | Result of markdown cell insertion |
