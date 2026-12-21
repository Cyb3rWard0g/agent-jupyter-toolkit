# Tools Reference

The MCP Jupyter Notebook server exposes **45 core notebook tools** and optional tools for **saved datasets**, **PostgreSQL**, and **Azure Monitor Logs**. All tools are registered via `@mcp.tool()` with `ToolAnnotations` and accessible through any MCP client.

> **Multi-notebook support:** Tools operating on a session accept an optional `notebook_path`. When omitted, they target the manager's default notebook. Lifecycle tools such as opening and closing require an explicit path.

> **PostgreSQL tools:** Enable with `MCP_JUPYTER_ENABLE_TOOLS=postgresql` or `--enable-tools postgresql`. See [Configuration](configuration.md) for details.

> **Azure Monitor Logs / Sentinel tools:** Enable with `--enable-tools azure-monitor`.
> `azure_monitor_connect`, `azure_monitor_query_to_df` and `azure_monitor_close`
> execute through the notebook kernel and retain query results for follow-up cells.
> See [setup, arguments and result semantics](azure-monitor.md).

### Tool Annotations

Every tool declares `ToolAnnotations` that describe its behavior to MCP clients:

| Hint | Meaning |
|------|---------|
| `read_only_hint` | Tool does not modify state (safe to call speculatively) |
| `destructive_hint` | Tool may irreversibly destroy data (e.g. delete cell, restart kernel) |
| `idempotent_hint` | Calling the tool multiple times with the same input produces the same result |
| `open_world_hint` | Tool accesses external resources (network, PyPI, etc.) |

---

## Notebook Lifecycle

### `notebook_open`

Open a notebook and create a session for it. If the notebook is already open the existing session is returned.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `notebook_path` | `string` | Yes | — | Path to the notebook file |
| `set_default` | `bool` | No | `false` | Make this the default notebook for tools that omit `notebook_path` |

**Returns:** `ok`, `notebook_path`, `is_default`, `open_notebooks`

**Example prompt:** *"Open analysis.ipynb"*

Opening another notebook leaves an existing default selected unless
`set_default=true`. Switching the default reuses the selected notebook session
and keeps other sessions open. Explicitly passing `notebook_path` to an execution
tool targets that notebook for that call without changing the default.

For example, these simplified tool calls need no session ID:

```python
notebook_open(notebook_path="analysis.ipynb", set_default=True)
notebook_code_run(code="x = 10")
notebook_open(notebook_path="report.ipynb")  # Analysis is still default.
notebook_code_run(notebook_path="report.ipynb", code="x = 99")
notebook_open(notebook_path="report.ipynb", set_default=True)
notebook_code_run(code="print(x)")  # Report's kernel prints 99.
notebook_open(notebook_path="analysis.ipynb", set_default=True)
notebook_code_run(code="print(x)")  # Analysis's kernel still holds 10.
```

`notebook_list` reports the current default and all open notebooks. Defaults
belong to the server's manager, not to a model's conversation. Callers sharing
that manager share the default; use explicit paths when their work overlaps.
Local relative paths and their absolute equivalents select the same session.

---

### `notebook_close`

Close a notebook session and release its resources. Stops owned kernels,
detaches from borrowed kernels, and disconnects the document transport. The
notebook file remains. Closing the default selects the first remaining open
notebook, or clears the default when none remain. Live variables are lost when
their kernel stops; the notebook file does not preserve its entire Python state.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `notebook_path` | `string` | Yes | — | Path to the notebook to close |

**Returns:** `ok`, `notebook_path`, `default_notebook`, `open_notebooks`

**Example prompt:** *"Close the data-cleaning notebook"*

---

### `notebook_list`

List all currently open notebook sessions with default status.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| *(none)* | — | — | — | — |

**Returns:** `ok`, `default_notebook`, `notebooks` (list with `notebook_path` and `is_default`)

**Example prompt:** *"Which notebooks are open?"*

---

### `notebook_files_list`

Discover `.ipynb` files available for opening. In local mode scans the filesystem; in server mode queries the Jupyter Contents API.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `directory` | `string` | No | `"."` | Root directory to search |
| `recursive` | `bool` | No | `false` | Search sub-directories |

**Returns:** `ok`, `directory`, `recursive`, `notebooks` (list with `path`, `name`, `is_open`)

Remote directory paths are encoded for the Jupyter Contents API. Authentication,
permission, and other non-success responses return `ok: false` with the server
error instead of appearing as an empty directory.

**Example prompt:** *"What notebooks are in this project?"*

---

### `notebook_delete`

The tool validates the target before closing an open session. Local deletion
requires a regular `.ipynb` notebook within the configured roots and rejects
symlinks. Server deletion rejects ambiguous paths and checks the Contents
model for `type=notebook`. A missing notebook at an allowed path counts as
success. A failed final save stops deletion.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `notebook_path` | `string` | Yes | — | Path to the notebook to delete |

**Returns:** `ok`, `notebook_path`, `default_notebook`, `open_notebooks`

**Annotations:** `destructive_hint=true`, `idempotent_hint=true`

**Example prompt:** *"Delete the scratch notebook"*

---

## Code Execution

### `notebook_code_run`

Append a new code cell to the notebook, execute it, and return outputs.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `code` | `string` | Yes | — | Python code to execute |
| `timeout` | `float` | No | `120.0` | Execution timeout in seconds |

**Returns:** ordinary output fields plus `cell_id`, `request_id`, `source_hash`,
`kernel_generation`, `persistence_status`, `persistence_error`,
`output_truncated`, `dropped_output_bytes`, `callback_status`, `callback_error`,
`callback_snapshots_coalesced`, `outcome`, and `timed_out`.

Execution success and notebook persistence are separate. A stale/deleted cell can
return successful kernel output with `persistence_status="error"`. A timeout or
disconnect can have `outcome="unknown"`; callers should inspect kernel state before
retrying code with side effects.

**Example prompt:** *"Run `print('Hello, world!')` in the notebook"*

---

### `notebook_code_run_existing`

Replace the source of an existing cell and re-execute it. Useful for updating a cell in-place instead of appending a new one.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `cell_index` | `int` | Yes | — | 0-based cell index to replace |
| `code` | `string` | Yes | — | New Python code for the cell |
| `timeout` | `float` | No | `30.0` | Execution timeout in seconds |

**Returns:** Same as `notebook_code_run`

> **Cell-type guard:** The target cell must be a code cell. If `cell_index` points to a markdown (or other non-code) cell, the tool raises a `TypeError` instead of silently overwriting it.

**Example prompt:** *"Update cell 2 to use a bar chart instead of a line chart"*

---

### `notebook_code_execute`

Execute code directly in the kernel **without** creating a notebook cell. Use this for background operations, introspection, or setup work that shouldn't appear in the notebook.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `code` | `string` | Yes | — | Python code to execute |
| `timeout` | `float` | No | `120.0` | Execution timeout in seconds |
| `subshell_id` | `string` | No | `null` | Execute in an ID returned by `notebook_subshell_create` |

**Returns:** ordinary output fields plus `request_id`, `kernel_generation`,
`output_truncated`, `dropped_output_bytes`, `callback_status`, `callback_error`,
`callback_snapshots_coalesced`, `outcome`, and `timed_out`.

**Example prompt:** *"Check if scikit-learn is importable without adding a cell"*

---

### `notebook_cells_run`

Execute multiple cells sequentially. Each cell can be code or markdown.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `cells` | `list[dict]` | Yes | — | List of `{"type": "code"|"markdown", "content": "..."}` |
| `timeout` | `float` | No | `120.0` | Per-cell execution timeout |

**Returns:** List of result dicts, one per cell, including `cell_id` for notebook-backed cells

**Example prompt:** *"Add a markdown header, import pandas, and create a DataFrame — all in one go"*

---

### `notebook_run_all`

Execute every code cell in notebook order. Markdown cells and empty code cells are skipped, and the result includes aggregate status plus a per-cell breakdown.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `timeout` | `float` | No | `120.0` | Per-cell execution timeout |
| `stop_on_error` | `bool` | No | `true` | Stop at the first failed cell |

**Returns:** `ok`, `status`, `executed_count`, `skipped_count`, `cells`, `first_failure`, `elapsed_seconds`

**Example prompt:** *"Run all code cells and tell me where the notebook fails"*

---

### `notebook_restart_and_run_all`

Restart the kernel, then execute every code cell from a clean state. Use this to verify notebook reproducibility instead of relying on existing kernel state.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `timeout` | `float` | No | `120.0` | Per-cell execution timeout |
| `stop_on_error` | `bool` | No | `true` | Stop at the first failed cell |

**Returns:** `ok`, `status`, `executed_count`, `skipped_count`, `cells`, `first_failure`, `elapsed_seconds`

**Example prompt:** *"Restart the kernel and run the whole notebook to confirm it is reproducible"*

---

## Notebook Document

### `notebook_markdown_add`

Add a markdown cell to the notebook. The cell is rendered in JupyterLab's UI. By default the cell is appended; pass `position` to insert it at a specific index.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `content` | `string` | Yes | — | Markdown content |
| `position` | `int` | No | `null` | 0-based index to insert the cell at. If omitted, the cell is appended to the end. |

**Returns:** `ok`, `cell_id`, `cell_index`, `error_message`, `elapsed_seconds`

**Example prompt:** *"Add a title and description for this analysis"*

---

### `notebook_read`

Read the full notebook content — all cells, their sources, outputs, and metadata.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| *(none)* | — | — | — | — |

**Returns:** `ok`, `cell_count`, `cells` (list of `{index, cell_id, cell_type, source, execution_count, outputs_count}`), `metadata`

**Example prompt:** *"Read the notebook and summarize what's been done so far"*

---

### `notebook_cell_delete`

Delete a cell from the notebook by its 0-based index.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `cell_index` | `int` | Yes | — | 0-based index of the cell to remove |

**Returns:** `ok`, `deleted_index`

**Example prompt:** *"Delete cell 3"*

---

### `notebook_cell_delete_by_id`

Delete a cell using its stable Jupyter cell ID instead of a positional index. Prefer this when the notebook may be edited concurrently or cell positions may shift.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `cell_id` | `string` | Yes | — | Stable Jupyter cell ID to remove |

**Returns:** `ok`, `cell_id`, `deleted_index`

**Example prompt:** *"Delete the cell whose id is `a1b2c3`"*

---

### `notebook_cell_move`

Move a cell to a new 0-based index using its stable cell ID as the source handle. This avoids targeting the wrong cell when positions have shifted.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `cell_id` | `string` | Yes | — | Stable Jupyter cell ID to move |
| `to_index` | `int` | Yes | — | Destination 0-based index |

**Returns:** `ok`, `cell_id`, `from_index`, `to_index`

**Example prompt:** *"Move the results cell above the plotting code"*

---

### `notebook_cell_move_before`

Move a cell so it ends up immediately before another stable cell ID. This is safer than index-based reordering when agents are editing a notebook over multiple steps.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `cell_id` | `string` | Yes | — | Stable Jupyter cell ID to move |
| `before_cell_id` | `string` | Yes | — | Stable Jupyter cell ID that should follow the moved cell |

**Returns:** `ok`, `cell_id`, `before_cell_id`, `from_index`, `to_index`

**Example prompt:** *"Move the summary cell before the visualization cell"*

---

### `notebook_cell_move_after`

Move a cell so it ends up immediately after another stable cell ID.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `cell_id` | `string` | Yes | — | Stable Jupyter cell ID to move |
| `after_cell_id` | `string` | Yes | — | Stable Jupyter cell ID that should precede the moved cell |

**Returns:** `ok`, `cell_id`, `after_cell_id`, `from_index`, `to_index`

**Example prompt:** *"Move the imports cell after the title cell"*

---

### `notebook_cell_source_set_by_id`

Replace a cell's source text using its stable ID without executing it. This is useful for editing markdown or staging code changes before deciding whether to run the cell.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `cell_id` | `string` | Yes | — | Stable Jupyter cell ID |
| `source` | `string` | Yes | — | New source text for the cell |
| `expected_source` | `string` | No | `null` | Reject the edit if the current source differs from the supplied text |

**Returns:** `ok`, `cell_id`, `cell_index`, `source`

**Example prompt:** *"Replace the markdown in the cell with id `a1b2c3` with a shorter summary"*

---

## Cell Reads

### `notebook_cell_read`

Read a single cell by its 0-based index. Returns the full cell dict including type, source, outputs, and metadata — without fetching the entire notebook.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `cell_index` | `int` | Yes | — | 0-based cell index |

**Returns:** `ok`, `cell_index`, `cell_id`, `cell` (complete cell dict with `cell_type`, `source`, `outputs`, `metadata`)

**Example prompt:** *"Read cell 5"*

---

### `notebook_cell_read_by_id`

Read a single cell using its stable Jupyter cell ID. This is the most durable way for an agent to revisit a previously-created cell after insertions, deletions, or reordering.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `cell_id` | `string` | Yes | — | Stable Jupyter cell ID |

**Returns:** `ok`, `cell_id`, `cell`

**Example prompt:** *"Read the cell with id `a1b2c3`"*

---

### `notebook_cell_source`

Return only the source text of a cell. This is a lightweight alternative to `notebook_cell_read` when you only need the code or markdown content.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `cell_index` | `int` | Yes | — | 0-based cell index |

**Returns:** `ok`, `cell_index`, `source`

**Example prompt:** *"Show me the source of cell 2"*

---

### `notebook_cell_source_by_id`

Return only the source text of a cell using its stable ID. Useful when you already have a `cell_id` and want to avoid index drift.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `cell_id` | `string` | Yes | — | Stable Jupyter cell ID |

**Returns:** `ok`, `cell_id`, `source`

**Example prompt:** *"Show me the source for the cell with id `a1b2c3`"*

---


### `notebook_cell_count`

Return the number of cells currently in the notebook.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| *(none)* | — | — | — | — |

**Returns:** `ok`, `cell_count`

**Example prompt:** *"How many cells are in the notebook?"*

---

## Packages

### `notebook_packages_install`

Install Python packages in the kernel environment. Inputs are PEP 508
requirements, and installation is skipped only when the kernel distribution
satisfies the requested version, marker, and extras. Direct URL references are
rejected; use a distribution name with optional constraints.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `packages` | `list[str]` | Yes | — | Package specifiers (e.g. `["pandas>=2.0", "requests"]`) |

**Returns:** `ok`, `packages`, `report` (per-package details: `already_available`, `installed`, `failed`)

**Example prompt:** *"Install pandas and matplotlib"*

---

### `notebook_packages_uninstall`

Uninstall distributions from the kernel. Each input is parsed as a PEP 508
requirement, and the parsed distribution name is passed to pip/uv. Matching
canonical entries are removed from notebook dependency metadata by default.
Distribution presence is checked by name, so a mismatched version constraint
does not incorrectly skip removal.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `packages` | `list[str]` | Yes | — | Distribution requirements to uninstall |
| `untrack` | `bool` | No | `true` | Remove successful uninstalls from tracked metadata |

**Returns:** `ok`, `packages`, `report`, `untracked`

---

### `notebook_packages_check`

Check which packages are available in the kernel without installing anything.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `packages` | `list[str]` | Yes | — | PEP 508 requirements to check |

**Returns:** `ok`, `packages` (mapping of name → `true`/`false`)

**Example prompt:** *"Check if numpy and scipy are available"*

---

### `notebook_dependencies_list`

List dependencies tracked in notebook metadata. Entries use canonical
distribution names and include the requested requirement, resolved version,
and installation timestamp.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| *(none)* | — | — | — | — |

**Returns:** `ok`, `dependencies`, `count`

---

## Kernel Control

### `notebook_kernel_interrupt`

Send SIGINT to the kernel to stop a long-running or stuck computation. Does not restart the kernel.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| *(none)* | — | — | — | — |

**Returns:** `ok`

**Example prompt:** *"The last cell is stuck, interrupt it"*

---

### `notebook_kernel_info`

Get detailed kernel metadata including protocol version, implementation, language info, and the kernel banner.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| *(none)* | — | — | — | — |

**Returns:** `ok`, `protocol_version`, `implementation`,
`implementation_version`, `language_info`, `banner`, `help_links`,
`supported_features`, and `raw_content`.

**Example prompt:** *"What Python version is the kernel running?"*

---

### `notebook_session_info`

Get non-secret kernel/session identity, ownership, generation, encryption state,
selected notebook transport, collaboration mode, and fallback reason.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `notebook_path` | `str` | No | Default notebook | Open notebook to inspect |

For local kernels, `transport_encryption` reports the launch policy and
`encryption_enabled` reports active CurveZMQ encryption.

**Returns:** Session metadata dict

**Example prompt:** *"Is the kernel still alive?"*

---

### `notebook_kernel_history`

Retrieve recent execution history from the kernel. Returns the last *n* input entries (and optionally their outputs) from the kernel's history store.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `n` | `int` | No | `10` | Number of recent history entries to return |
| `output` | `bool` | No | `false` | Include outputs alongside inputs |
| `raw` | `bool` | No | `true` | Return raw (unprocessed) input |

**Returns:** `ok`, `entries` (list of history entries with session, line number, and source)

**Example prompt:** *"Show me the last 5 things that were executed"*

---

### `notebook_kernel_restart`

Restart the Jupyter kernel, clearing all state. Shuts down the running kernel and starts a fresh one. All variables, imports, and in-memory data are lost.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| *(none)* | — | — | — | — |

**Returns:** `ok`

**Example prompt:** *"Restart the kernel — I need a clean slate"*

---

### `notebook_subshell_create`

Create a kernel subshell and return its stable ID. The kernel must advertise
`"kernel subshells"` in `notebook_kernel_info.supported_features`.

**Returns:** `ok`, `subshell_id`, or a capability error

---

### `notebook_subshell_list`

List active subshell IDs on a capable kernel.

**Returns:** `ok`, `subshell_ids`, or a capability error

---

### `notebook_subshell_delete`

Delete a kernel subshell.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `subshell_id` | `string` | Yes | — | Stable subshell ID to delete |

**Returns:** `ok`, `subshell_id`, or an error

---

### `notebook_debug_request`

Send a Debug Adapter Protocol request over the kernel control channel. The
kernel must advertise `"debugger"` in its supported features.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `request` | `object` | Yes | — | DAP request payload expected by the kernel |

**Returns:** `ok`, `response`, or a capability error

---

### `notebook_debug_events`

Start listening before execution or send a DAP `initialize` request first.
Each poll returns `ok`, a list of `events`, and the number `dropped` since the
previous poll. The shared session keeps the most recent 64 events within
a 1 MiB budget. Polling consumes them. The kernel must advertise `"debugger"`.
The optional `notebook_path` selects the session.

---

## Introspection

### `notebook_inspect`

Inspect an object in the kernel at a given cursor position. Returns documentation, type info, and docstrings without executing any code.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `code` | `string` | Yes | — | Code containing the object to inspect |
| `cursor_pos` | `int` | Yes | — | Cursor position within the code |
| `detail_level` | `int` | No | `0` | `0` for brief, `1` for verbose |

**Returns:** Inspection result dict (status, data, metadata)

**Example prompt:** *"What methods does the `df` variable have?"*

---

### `notebook_complete`

Get tab-completion suggestions for code at a cursor position.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `code` | `string` | Yes | — | Partial code to complete |
| `cursor_pos` | `int` | Yes | — | Cursor position in the code |

**Returns:** Completion result dict (matches, cursor positions)

**Example prompt:** *"What attributes does `pd.DataFrame` have?"*

---

### `notebook_code_is_complete`

Check whether a code fragment is syntactically complete. The kernel parses the code and reports whether it is `'complete'`, `'incomplete'` (needs more input), or `'invalid'`. For incomplete code an indentation hint may be returned.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `code` | `string` | Yes | — | Code fragment to check |

**Returns:** `status` (`complete`, `incomplete`, `invalid`), `indent` (hint for incomplete code)

**Example prompt:** *"Is this code complete: `def foo():`?"*

---

## Variables

### `notebook_variables_list`

List all user-defined variables in the kernel's global scope. Excludes internal names starting with `_`.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| *(none)* | — | — | — | — |

**Returns:** `ok`, `variables` (list of variable metadata)

**Example prompt:** *"What variables are in the kernel right now?"*

---

### `notebook_variable_get`

Get the JSON-serializable value of a specific variable from the kernel.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `name` | `string` | Yes | — | Variable name |

**Returns:** `ok`, `name`, `value`

**Example prompt:** *"What is the value of `total_revenue`?"*

---

### `notebook_variable_set`

Set a variable in the kernel's global scope, making it available for subsequent code cells.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `name` | `string` | Yes | — | Variable name |
| `value` | `any` | Yes | — | JSON-serializable value |

**Returns:** `ok`, `name`

**Example prompt:** *"Set `threshold` to 0.95 in the kernel"*

---

### `notebook_import_table`

Import JSON rows into a pandas DataFrame in an open Python notebook. The target
kernel must have pandas installed.

| Parameter | Type | Description |
|---|---|---|
| `notebook_path` | string | Explicit path of the open notebook |
| `operation_id` | string | Caller-assigned ID for this logical import |
| `name` | string | New DataFrame variable name, an ASCII Python identifier |
| `columns` | array of strings | Unique column names in row order |
| `rows` | array of arrays | One JSON value per column in each row |
| `metadata` | object, optional | Provenance stored in `DataFrame.attrs["notebook_import"]` |

The receipt contains `operation_id`, `table`, `row_count`, and `column_count`.
The DataFrame and its receipt live in the kernel. Follow-up notebook tools can
use the DataFrame to produce summaries, charts, or other outputs. Retry with
the same operation ID and request in the same notebook and live kernel to
recover that receipt. Changed requests and writes
over existing variables are rejected. A retry returns `table_unavailable`
if the table was removed, replaced, edited in place or its import metadata
changed. Other DataFrame attributes are preserved. Restarting the kernel clears
its tables and receipts. The payload limit is 512 KiB of encoded JSON.

---

## Saved Notebook Datasets (optional)

Set [a shared dataset root](configuration.md#saved-notebook-datasets) to enable
these tools. Call them with the explicit `notebook_path` of an open notebook.

| Tool | Inputs besides `notebook_path` | Receipt |
|---|---|---|
| `notebook_dataset_begin` | `operation_id`, `name`, ordered `columns`, expected `row_count`, optional `metadata` | `dataset_id`, `max_batch_bytes`, `max_batches` |
| `notebook_dataset_append` | `dataset_id`, zero-based `index`, `rows` in column order | `dataset_id`, `index`, `rows_written` |
| `notebook_dataset_commit` | `dataset_id`, `batch_count` | `dataset_id`, `loader_cell_id`, `operation_id`, `table`, `row_count`, `column_count`, and `query_cell_id` when query Markdown is saved |

Append sequential batches of strings or nulls. The server accepts up to 128
batches of 512 KiB each, 256 columns, and 10,000 rows per capture. For a
zero-row result, commit with `batch_count=0`. Identical retries reuse the
same capture and loader cell. Conflicting writes to a capture return an error.
Commit checks the expected row count and publishes one Parquet file before it
adds and runs the loader cell. The cell reads the Parquet file into pandas
and displays up to five rows with `head(5)`. The notebook saves this
preview as cell output. If the metadata includes a query, the notebook records
it in a Markdown cell above the loader. A retry can finish loading a published
capture if the kernel or notebook save failed.

The loader verifies the saved file's SHA-256 digest before reading it. On a
retry, the tool checks the row count, ordered columns, values and import
metadata before reusing a live DataFrame. A changed query cell returns
`dataset_query_changed`. The tool preserves the edited cell. A successful
commit confirms that the notebook saved the executed loader and any
associated query in the same revision.

Use the DataFrame for later code cells. To replay the notebook with a clean
kernel, call `notebook_restart_and_run_all` or use JupyterLab's **Restart Kernel
and Run All Cells**. The loader restores the saved rows and import metadata
without contacting the original source.

---

## PostgreSQL Tools (optional)

These 8 tools are only available when you enable the `postgresql` tool set:

```bash
# Environment variable
export MCP_JUPYTER_ENABLE_TOOLS=postgresql

# CLI flag
mcp-jupyter-notebook --enable-tools postgresql
```

> All PostgreSQL tools accept an optional `notebook_path` parameter. Connection state lives in the notebook kernel as a Python variable (default: `pg_conn`).

### `postgresql_connect`

Create a PostgreSQL client/connection in the notebook kernel. Installs `psycopg[binary]` and (optionally) `agent-data-toolkit[postgresql]`, then connects using a DSN or individual parameters.

Prefer credentials in the kernel environment. For a borrowed kernel the
tool rejects `dsn`, `password` and `use_mcp_env_dsn=True` before setup.
Silent helper requests keep connection parameters out of ordinary input
broadcasts and history. Other clients with execution rights can inspect the
kernel's state, including its connection. SQL in visible query cells is saved
in the notebook.

The tool checks the following connection sources in order.

1. Explicit `dsn` parameter
2. MCP server env (when `use_mcp_env_dsn=True`): `PG_DSN` → `POSTGRES_DSN` → `DATABASE_URL`
3. Kernel env vars: `PG_DSN` → `POSTGRES_DSN` → `DATABASE_URL`
4. Individual connection parameters, with kernel libpq environment values for omitted fields

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `notebook_path` | `string` | No | — | Target notebook |
| `connection_name` | `string` | No | `pg_conn` | Kernel variable name for the connection |
| `dsn` | `string` | No | — | Full PostgreSQL DSN / connection URI |
| `prefer_agent_data_toolkit` | `bool` | No | `true` | Wrap in `PostgresClient` if available |
| `use_mcp_env_dsn` | `bool` | No | `false` | Forward DSN from the MCP server process env |
| `require_ssl` | `bool` | No | `false` | Enforce a minimum SSL mode |
| `default_sslmode` | `string` | No | `require` | SSL mode when not specified in DSN |
| `host` | `string` | No | — | PostgreSQL host |
| `port` | `int` | No | `5432` | PostgreSQL port |
| `database` | `string` | No | — | Database name |
| `user` | `string` | No | — | User name |
| `password` | `string` | No | — | Password |
| `sslmode` | `string` | No | — | Explicit SSL mode |
| `autocommit` | `bool` | No | `true` | Enable autocommit on the connection |
| `connect_timeout_seconds` | `int` | No | `10` | Connection timeout |
| `test_query` | `string` | No | `SELECT 1` | Query to run after connecting (`null` to skip) |

**Returns:** `ok`, `connection_name`, `parsed` (connection details), `cell_index`

**Example prompt:** *"Connect to my Postgres database"*

### `postgresql_test_connection`

Validate that a kernel connection exists and can execute a query. If `auto_connect_from_env=True` and the connection variable is missing, it attempts to create one from kernel env vars.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `notebook_path` | `string` | No | — | Target notebook |
| `connection_name` | `string` | No | `pg_conn` | Kernel variable name |
| `test_query` | `string` | No | `SELECT 1` | Query to validate the connection |
| `auto_connect_from_env` | `bool` | No | `true` | Auto-create connection from env if missing |

**Returns:** `ok`, `connection_name`, `result`, `error`

**Example prompt:** *"Test that my Postgres connection is working"*

### `postgresql_query_to_df`

Execute a SQL query and create a Pandas DataFrame in the notebook. Runs the query **hidden** (no plumbing visible), then inserts a **clean, readable cell** showing the `PostgresClient` API.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `raw_sql` | `string` | Yes | — | SQL query to execute |
| `notebook_path` | `string` | No | — | Target notebook |
| `connection_name` | `string` | No | `pg_conn` | Kernel variable name for the connection |
| `df_name` | `string` | No | auto-generated | DataFrame variable name |
| `limit` | `int` | No | `50` | Row limit (`null` for no limit) |
| `preview_rows` | `int` | No | `5` | Rows to display via `head()` |

**Returns:** `ok`, `df_name`, `cell_index`, `schema`, `row_count`, `col_count`, `limit`, `limit_applied`, `sample`, `error`

The visible notebook cell looks like:

```python
pg = globals().get("pg_conn")
_sql = "SELECT * FROM public.users"

df_abc123 = pg.query_df(sql=_sql, limit=50)
df_abc123.head(5)
```

**Example prompt:** *"Query all users from the demo_users table into a DataFrame"*

### `postgresql_schema_list_tables`

List tables and views (and optionally materialized views) from `information_schema.tables`.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `notebook_path` | `string` | No | — | Target notebook |
| `connection_name` | `string` | No | `pg_conn` | Kernel variable name |
| `schema_name` | `string` | No | — | Filter to a specific schema |
| `include_matviews` | `bool` | No | `false` | Include materialized views |

**Returns:** `ok`, `tables` (list of `{table_schema, table_name, table_type}`), `error`

**Example prompt:** *"List all tables in the public schema"*

### `postgresql_schema_list_columns`

List column metadata for a specific table.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `schema_name` | `string` | Yes | — | Schema name |
| `table` | `string` | Yes | — | Table name |
| `notebook_path` | `string` | No | — | Target notebook |
| `connection_name` | `string` | No | `pg_conn` | Kernel variable name |

**Returns:** `ok`, `columns` (list of `{column_name, data_type, is_nullable, column_default, ordinal_position}`), `error`

**Example prompt:** *"Show me the columns for public.demo_users"*

### `postgresql_schema_tree`

Return a compact schema → tables mapping, filtering out system schemas (`pg_catalog`, `information_schema`, etc.).

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `notebook_path` | `string` | No | — | Target notebook |
| `connection_name` | `string` | No | `pg_conn` | Kernel variable name |
| `limit_per_schema` | `int` | No | `100` | Max tables per schema |

**Returns:** `ok`, `schemas` (list of `{schema, tables[]}`), `error`

**Example prompt:** *"Show me the database schema tree"*

### `postgresql_reset`

Forcibly close and re-create the connection variable from kernel environment variables. Useful when Postgres has been restarted and the connection is stale.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `notebook_path` | `string` | No | — | Target notebook |
| `connection_name` | `string` | No | `pg_conn` | Kernel variable name |

**Returns:** `ok`, `connection_name`, `created`, `error`

**Example prompt:** *"Reset the Postgres connection"*

### `postgresql_close`

Close a PostgreSQL connection/client stored in a kernel variable. Supports both raw `psycopg.Connection` and `PostgresClient`.

| Parameter | Type | Required | Default | Description |
|---|---|---|---|---|
| `notebook_path` | `string` | No | — | Target notebook |
| `connection_name` | `string` | No | `pg_conn` | Kernel variable name |

**Returns:** `ok`, `closed`, `connection_name`

**Example prompt:** *"Close the Postgres connection"*
