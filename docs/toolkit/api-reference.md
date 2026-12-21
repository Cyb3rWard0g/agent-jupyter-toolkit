# API Reference

Complete reference for all public classes, functions, and types in
`agent-jupyter-toolkit`.

## `agent_jupyter_toolkit.actions` (optional `actions` extra)

`NotebookActions(workspace)` keeps a caller-owned `NotebookWorkspace` and exposes
19 named actions independently of MCP. It does not open/close that containing
workspace for each call. `definitions()` returns fresh `NotebookActionDefinition`
records with `name`, `title`, `description` and `input_schema`, derived from the
same typed methods. `await invoke(name, arguments)` uses an explicit registry and
strict Pydantic validation; unsupported names/extra fields fail before dispatch.

The selected methods are `open`, `close`, `list`, `code_run`, `markdown_add`,
`read`, `cell_read_by_id`, `cell_source_by_id`, `cell_source_set_by_id`,
`packages_check`, `dependencies_list`, `kernel_info`, `session_info`, `inspect`,
`complete`, `code_is_complete`, `variables_list`, `variable_get` and `variable_set`.
The existing MCP tools retain their `notebook_` names and signatures while using
these implementations and descriptions. Other MCP operations remain supported
by their current SDK paths.

Input schemas describe callable behavior, not source or notebook authorization.
The host chooses allowed actions, trusted workspace configuration, concurrency
and retry policy. Structured execution results retain cell/request identity,
source hash, kernel generation, execution outcome, callback/save status and
truncation fields. Kernel generation inside a Python session is not a durable
cross-process owner identity. No MCP package is required by this optional API;
the base SDK can still be installed without Pydantic.

## `agent_jupyter_toolkit.kernel`

### `create_session(config=None)`

Create a `Session` with automatic transport selection.

```python
def create_session(config: SessionConfig | None = None) -> Session
```

- `config=None` defaults to `SessionConfig()` (local, python3)
- `mode="local"` → `LocalTransport`
- `mode="server"` → `ServerTransport` (requires `config.server`)
- Raises `ValueError` if server mode without `ServerConfig`

---

### `Session`

High-level kernel session wrapping a `KernelTransport`.

#### Lifecycle

| Method | Signature | Description |
|--------|-----------|-------------|
| `start()` | `async def start() -> None` | Start/attach to kernel |
| `shutdown()` | `async def shutdown() -> None` | Release resources; terminate only an owned kernel/session |
| `shutdown_kernel()` | `async def shutdown_kernel() -> None` | Terminate even a borrowed kernel, except with `kernel_allocation="session"` |
| `is_alive()` | `async def is_alive() -> bool` | Kernel responsiveness check |
| `session_info()` | `def session_info() -> SessionInfo` | IDs, ownership, generation, connection/encryption policy |

Supports `async with` for automatic lifecycle.

#### Execution

```python
async def execute(
    self,
    code: str,
    *,
    timeout: float | None = None,
    output_callback: OutputCallback | None = None,
    silent: bool = False,
    store_history: bool = True,
    user_expressions: dict | None = None,
    metadata: dict | None = None,
    subshell_id: str | None = None,
    allow_stdin: bool = False,
    stop_on_error: bool = True,
) -> ExecutionResult
```

#### Introspection

| Method | Signature | Returns |
|--------|-----------|---------|
| `complete(code, cursor_pos)` | `async def complete(code: str, cursor_pos: int) -> CompleteResult` | Tab-completion matches |
| `inspect(code, cursor_pos, detail_level=0)` | `async def inspect(code: str, cursor_pos: int, detail_level: int = 0) -> InspectResult` | Object documentation |
| `is_complete(code)` | `async def is_complete(code: str) -> IsCompleteResult` | Syntax completeness |
| `history(output=False, raw=True, hist_access_type="tail", n=10)` | `async def history(...) -> HistoryResult` | Execution history |
| `kernel_info()` | `async def kernel_info() -> KernelInfoResult` | Kernel metadata |

#### Control

| Method | Signature | Description |
|--------|-----------|-------------|
| `interrupt()` | `async def interrupt() -> None` | Send SIGINT to kernel |
| `restart()` | `async def restart() -> None` | Restart the kernel and increment its generation |
| `create_subshell()` | `async def create_subshell() -> str` | Create an advertised kernel subshell |
| `list_subshells()` | `async def list_subshells() -> list[str]` | List active subshell IDs |
| `delete_subshell(id)` | `async def delete_subshell(subshell_id: str) -> None` | Delete a subshell |
| `debug_events()` | `async def debug_events() -> dict` | Subscribe and consume pending DAP events and a dropped count |
| `debug(request)` | `async def debug(request: dict) -> dict` | Send a DAP control request to an advertised debugger |

Optional workflows raise `UnsupportedKernelCapabilityError` unless the kernel
lists the corresponding `"kernel subshells"` or `"debugger"` feature in its
kernel-info reply.

#### Properties

| Property | Type | Description |
|----------|------|-------------|
| `kernel_manager` | `KernelManager \| None` | Underlying manager (local only) |

---

### `SessionConfig`

```python
@dataclass
class SessionConfig:
    mode: str = "local"
    kernel_name: str = "python3"
    connection_file_name: str | None = None
    packer: str | None = None
    startup_timeout: float = 60.0
    cwd: str | None = None
    env: dict[str, str] | None = None
    kernel_args: list[str] = field(default_factory=list)
    max_output_bytes: int | None = 50 * 1024 * 1024
    output_callback_timeout: float | None = 30.0
    transport_encryption: str = "disabled"
    manager_factory: Callable[..., Any] | None = None
    server: ServerConfig | None = None
    allow_attached_interrupt: bool = False
```

### `ServerConfig`

```python
@dataclass
class ServerConfig:
    base_url: str
    token: str | None = None
    headers: dict[str, str] | None = None
    kernel_name: str = "python3"
    notebook_path: str | None = None
    request_timeout: float = 30.0
    startup_timeout: float = 60.0
    max_output_bytes: int | None = 50 * 1024 * 1024
    output_callback_timeout: float | None = 30.0
    max_message_bytes: int = 72 * 1024 * 1024
```

### `SessionInfo`

```python
@dataclass(frozen=True)
class SessionInfo:
    transport: str
    kernel_id: str | None = None
    server_session_id: str | None = None
    owns_kernel: bool = False
    owns_session: bool = False
    connection_file: str | None = None
    kernel_generation: int = 0
    transport_encryption: str = "disabled"
    encryption_enabled: bool = False
```

### `ExecutionResult`

```python
@dataclass
class ExecutionResult:
    status: str = "ok"                              # "ok" or "error"
    execution_count: int | None = None
    stdout: str = ""
    stderr: str = ""
    outputs: list[dict[str, Any]] = field(...)      # nbformat output dicts
    user_expressions: dict[str, Any] | None = None
    elapsed_ms: float | None = None
    request_id: str | None = None
    cell_id: str | None = None
    source_hash: str | None = None
    kernel_generation: int = 0
    persistence_status: str = "not-requested"
    persistence_error: str | None = None
    output_truncated: bool = False
    dropped_output_bytes: int = 0
    callback_snapshots_coalesced: int = 0
    callback_status: str = "not-requested"
    callback_error: str | None = None
    outcome: str = "completed"
    timed_out: bool = False
```

### `CompleteResult`

```python
@dataclass
class CompleteResult:
    matches: list[str] = field(...)
    cursor_start: int = 0
    cursor_end: int = 0
    status: str = "ok"
    metadata: dict[str, Any] = field(...)
```

### `InspectResult`

```python
@dataclass
class InspectResult:
    found: bool = False
    data: dict[str, str] = field(...)       # {"text/plain": "..."}
    metadata: dict[str, Any] = field(...)
    status: str = "ok"
```

### `IsCompleteResult`

```python
@dataclass
class IsCompleteResult:
    status: str = "unknown"     # "complete", "incomplete", "invalid", "unknown"
    indent: str = ""            # suggested indent for "incomplete"
```

### `HistoryResult`

```python
@dataclass
class HistoryResult:
    history: list[HistoryEntry] = field(...)
    status: str = "ok"
```

### `HistoryEntry`

```python
@dataclass
class HistoryEntry:
    session: int
    line_number: int
    input: str
    output: str | None = None
```

### `KernelInfoResult`

```python
@dataclass
class KernelInfoResult:
    protocol_version: str = ""
    implementation: str = ""
    implementation_version: str = ""
    language_info: dict[str, Any] = field(...)
    banner: str = ""
    status: str = "ok"
    help_links: list[dict[str, Any]] = field(default_factory=list)
    supported_features: list[str] = field(default_factory=list)
    raw_content: dict[str, Any] = field(default_factory=dict)
```

### Optional notebook utilities

`execute_notebook_batch(notebook, *, kernel_name="python3", timeout=120,
allow_errors=False, cwd=None)` executes a validated copy with a dedicated
nbclient-owned kernel and requires the `batch` extra. Its per-cell timeout is an
integer number of seconds, or `None` for no timeout. Pass `kernel_name=None`
only for trusted notebooks to let nbclient use the embedded kernelspec.
The default selects `python3` even if notebook metadata names another kernel.

`inspect_notebook_trust(notebook, *, notary)` returns signature and cell-trust
status against the caller-supplied `NotebookNotary`. It does not sign or mutate
the notebook. Trust checks depend on that store and do not authorize code
execution. Notebook 7 links can include `?kernel=none` to open without launching
a kernel. This controls opening behavior only.

### `OutputCallback`

```python
OutputCallback = Callable[[list[dict[str, Any]], int | None], Awaitable[None]]
```

### Exceptions

| Exception | Parent | Description |
|-----------|--------|-------------|
| `KernelError` | `Exception` | Base for all kernel errors |
| `KernelExecutionError` | `KernelError` | Code execution failure |
| `KernelTimeoutError` | `KernelError` | Operation timeout |

---

### `KernelTransport`

Base class for kernel transport implementations. All methods raise
`NotImplementedError` by default (except `start`, `shutdown`, `is_alive`,
`execute` which are no-ops).

Implementations: `LocalTransport`, `ServerTransport`.

---

### `KernelManager`

Low-level kernel process manager (wraps `AsyncKernelManager`).

| Method | Description |
|--------|-------------|
| `start()` | Spawn kernel, open channels, wait for ready |
| `connect_to_existing(connection_file)` | Attach to running kernel |
| `shutdown()` | Stop channels and kernel process |
| `restart()` | Restart kernel and reopen channels |
| `interrupt()` | Send SIGINT to kernel process |
| `is_alive()` | Process alive check |
| `is_healthy()` | kernel_info round-trip check |

| Property | Type |
|----------|------|
| `client` | `AsyncKernelClient \| None` |
| `connection_file_path` | `str \| None` |
| `shell_channel` | ZMQ channel |
| `iopub_channel` | ZMQ channel |
| `stdin_channel` | ZMQ channel |
| `control_channel` | ZMQ channel |
| `hb_channel` | ZMQ channel |

---

### `VariableManager`

```python
class VariableManager:
    def __init__(self, session: Session, language: str = "python"): ...
    async def set(self, name: str, value: Any, mimetype: str | None = None) -> None: ...
    async def get(self, name: str) -> Any: ...
    async def lookup(self, name: str) -> tuple[bool, Any]: ...
    async def list(self, *, detailed: bool = False) -> list[str] | list[VariableDescription]: ...
```

`set()` and `get()` use a strict JSON transfer contract. `mimetype`, when
provided, must be `application/json`.

---

### `KernelHooks`

```python
class KernelHooks:
    def register_output_hook(self, hook: Callable[[dict], None]) -> None: ...
    def unregister_output_hook(self, hook: Callable[[dict], None]) -> None: ...
    def trigger_output_hooks(self, msg: dict) -> None: ...

    def register_before_execute_hook(self, hook: Callable[[str], None]) -> None: ...
    def unregister_before_execute_hook(self, hook: Callable[[str], None]) -> None: ...
    def trigger_before_execute_hooks(self, code: str) -> None: ...

    def register_after_execute_hook(self, hook: Callable[[object], None]) -> None: ...
    def unregister_after_execute_hook(self, hook: Callable[[object], None]) -> None: ...
    def trigger_after_execute_hooks(self, result: object) -> None: ...

    def register_on_error_hook(self, hook: Callable[[Exception], None]) -> None: ...
    def unregister_on_error_hook(self, hook: Callable[[Exception], None]) -> None: ...
    def trigger_on_error_hooks(self, error: Exception) -> None: ...
```

Global instance: `kernel_hooks = KernelHooks()`

---

### MIME Type Functions

```python
# Registration
def register_handler(module, cls, mimetype, serializer, deserializer): ...
def register_pandas_handlers(): ...
def register_ndarray_handlers(): ...
def register_image_handlers(): ...
def register_array_handlers(): ...

# Serialization
def serialize_object(obj) -> tuple[dict, dict]: ...
def deserialize_object(data, metadata=None) -> Any: ...

# High-level API
def serialize_value(value) -> dict: ...      # → {"data": {...}, "metadata": {...}}
def deserialize_value(data, metadata) -> Any: ...
```

---

## `agent_jupyter_toolkit.notebook`

### `NotebookDocumentTransport` (Protocol)

Runtime-checkable protocol for notebook document operations.

| Method | Signature | Description |
|--------|-----------|-------------|
| `start()` | `async def start() -> None` | Initialize (idempotent) |
| `stop()` | `async def stop() -> None` | Release resources (fault-tolerant) |
| `is_connected()` | `async def is_connected() -> bool` | Ready for operations |
| `fetch()` | `async def fetch() -> dict` | Get notebook as nbformat dict |
| `save(content)` | `async def save(dict) -> None` | Persist notebook |
| `append_code_cell(source, ...)` | `async def ... -> int` | Append code cell |
| `append_code_cell_with_id(source, ...)` | `async def ... -> tuple[int, str]` | Append and capture its stable ID in one mutation |
| `insert_code_cell(index, source, ...)` | `async def ... -> None` | Insert code cell |
| `append_markdown_cell(source, ...)` | `async def ... -> int` | Append markdown cell |
| `insert_markdown_cell(index, source, ...)` | `async def ... -> None` | Insert markdown cell |
| `update_cell_outputs(index, outputs, count)` | `async def ... -> None` | Replace cell outputs |
| `set_cell_source(index, source)` | `async def ... -> None` | Replace cell source |
| `delete_cell_by_id(cell_id)` | `async def ... -> int` | Delete and return the resolved index |
| `move_cell_by_id(cell_id, to_index=None, *, before_cell_id=None, after_cell_id=None)` | `async def ... -> tuple[int, int]` | Resolve one destination or anchor together with the source |
| `set_cell_source_by_id(cell_id, source, expected_source=None)` | `async def ... -> int` | Resolve, verify, and replace source in one mutation |
| `get_cell(index)` | `async def ... -> dict` | Read a single cell |
| `cell_count()` | `async def ... -> int` | Count cells |
| `get_cell_source(index)` | `async def ... -> str` | Read source text only |
| `delete_cell(index)` | `async def ... -> None` | Delete cell |
| `resolve_cell_index(cell_id)` | `async def ... -> int` | Resolve stable cell ID to index |
| `get_cell_by_id(cell_id)` | `async def ... -> dict` | Read a cell by stable ID |
| `move_cell(from_index, to_index)` | `async def ... -> None` | Reorder a cell |
| `on_change(callback)` | `def ... -> None` | Register change observer |

Implementations: `LocalFileDocumentTransport`, `ContentsApiDocumentTransport`,
`CollabYjsDocumentTransport`.

---

### `NotebookWorkspace` and `NotebookWorkspaceConfig`

Manage multiple open notebook sessions directly from Python, independently of
MCP. The workspace creates sessions, resolves paths, remembers one default,
and coordinates concurrent open, close, delete, and shutdown operations.

```python
from agent_jupyter_toolkit.notebook import NotebookWorkspace, NotebookWorkspaceConfig

async with NotebookWorkspace(NotebookWorkspaceConfig(mode="local")) as workspace:
    analysis = await workspace.open("analysis.ipynb")  # First open becomes default.
    await workspace.get().append_and_run("x = 10")

    report = await workspace.open("report.ipynb")     # Default stays analysis.
    workspace.set_default("./report.ipynb")
    await workspace.get().append_and_run("x = 99")

    workspace.set_default("analysis.ipynb")           # Reuse its running kernel.
    await workspace.get().append_and_run("print(x)")  # Prints 10.
```

`NotebookWorkspace(config=None, default_path=None)` defaults to local Python
kernels. If `default_path` is supplied, context entry opens it. Context exit
closes all sessions, including when the body raises. Outside an async context,
call `await workspace.close_all()` in a `finally` block. Shutdown is terminal;
create another workspace to start again. Use workspace lifecycle methods to
close managed sessions.

`NotebookWorkspaceConfig` accepts `mode` (`"local"` or `"server"`), `kernel_name`
(`"python3"`), `base_url`, `token`, `headers`, `prefer_collab` (`True`), and
`collaboration_mode` (`None`, or `"required"`, `"preferred"`, `"disabled"`). Use
`transport_encryption` (`"disabled"`, `"auto"`, or `"required"`) to set the
[CurveZMQ policy](configuration.md#kernel-configuration) for local kernel
launches. Server mode requires a Jupyter `base_url` when opening, listing files,
or deleting files. These settings describe the Jupyter backend, independently
of any MCP transport.

Set `notebook_cwd=True` to launch local kernels beside their notebook. By
default they inherit the host working directory. Newly created notebooks
receive the running kernel's language and kernelspec metadata. Existing files
retain their metadata. The `max_message_bytes` setting applies to both the
kernel and collaboration WebSockets and defaults to 72 MiB.

| Operation | Behavior |
|---|---|
| `await open(path)` | Open or reuse a session; the first open becomes default if none is selected |
| `get(path=None)` | Get an open session; omitted path uses the default; explicit lookup does not switch it |
| `set_default(path)` | Select an already open notebook; raises if it is absent or the workspace is shutting down |
| `is_default(path)` | Compare a path with the default using the same normalization as lookup |
| `default_path`, `paths`, `len(workspace)` | Read the default, open paths, and session count |
| `list_sessions()` | Summarize open notebooks, their default status, and document transports |
| `await list_notebook_files(directory=".", recursive=False)` | Discover notebook files; remote paths are URL-encoded and Jupyter errors are propagated |
| `await close(path)` | Remove and stop a session; if it was default, select the first remaining open notebook |
| `await delete(path)` | Close a session and delete its notebook file |
| `await close_all()` | Reject new opens/deletes and drain every session before propagating caller cancellation |

Local paths resolve against the process working directory and become absolute;
server paths have leading/trailing slashes removed. Setting `default_path`
directly also normalizes it, but permits preselection before opening. Prefer
`set_default()` when changing between live sessions.

Switching the default does not restart or close either kernel. Closing detaches
from borrowed kernels and stops owned kernels; the notebook file remains unless
`delete()` is used. Variables live in kernels and are not restored by reopening
a saved notebook.

There is one default per workspace, shared by all its callers. This API does
not provide per-agent authorization, workflow scopes, durable run tracking, or
kernel quotas. Different workspaces have independent registries; they can still
attach to the same external Jupyter kernel when configured for the same notebook.

---

### `NotebookSession`

```python
@dataclass
class NotebookSession:
    kernel: KernelSession
    doc: NotebookDocumentTransport
```

| Method | Signature | Returns |
|--------|-----------|---------|
| `start()` | `async def start() -> None` | Start kernel then doc |
| `stop()` | `async def stop() -> None` | Stop doc then kernel |
| `get_cell(index)` | `async def ... -> dict` | Read a single cell |
| `cell_count()` | `async def ... -> int` | Count cells |
| `get_cell_source(index)` | `async def ... -> str` | Read source text only |
| `append_and_run(code, *, metadata=None, timeout=None)` | `async def ... -> tuple[int, ExecutionResult]` | Append + execute cell |
| `run_at(index, code, *, timeout=None)` | `async def ... -> ExecutionResult` | Update + execute cell. Raises `TypeError` if the cell is not a code cell. |
| `run_markdown(text, *, index=None)` | `async def ... -> int` | Insert markdown cell |
| `run_all(*, stop_on_error=True, timeout=None)` | `async def ... -> RunAllResult` | Execute all code cells in notebook order |
| `restart_and_run_all(*, stop_on_error=True, timeout=None)` | `async def ... -> RunAllResult` | Restart kernel, then execute all code cells |
| `is_connected()` | `async def ... -> bool` | Both live |

Supports `async with`.

---

### `NotebookBuffer`

In-memory `MutableSequence` wrapper over a transport.

| Method | Signature | Description |
|--------|-----------|-------------|
| `load()` | `async def load() -> None` | Fetch into memory |
| `commit()` | `async def commit() -> None` | Persist if dirty |
| `append_code_cell(source, ...)` | `def ... -> int` | Sync append |
| `append_markdown_cell(source, ...)` | `def ... -> int` | Sync append |
| `set_cell_source(index, source)` | `def ... -> None` | Sync update |
| `update_cell_outputs(index, outputs, count)` | `def ... -> None` | Sync update |
| `resolve_cell_index(cell_id)` | `def ... -> int` | Resolve stable cell ID to index |
| `get_cell_by_id(cell_id)` | `def ... -> dict` | Read a cell by stable ID |
| `move_cell(from_index, to_index)` | `def ... -> None` | Reorder a cell in memory |

| Property | Type | Description |
|----------|------|-------------|
| `dirty` | `bool` | Uncommitted changes |
| `metadata` | `dict` | Notebook metadata (read/write) |
| `nbformat` | `int` | Major version |
| `nbformat_minor` | `int` | Minor version |

---

### `make_document_transport()`

```python
def make_document_transport(
    mode: str,
    *,
    local_path: str | None = None,
    remote_base: str | None = None,
    remote_path: str | None = None,
    token: str | None = None,
    headers_json: str | None = None,
    prefer_collab: bool = False,
    collaboration_mode: str | None = None,
    create_if_missing: bool = False,
    local_autosave_delay: float | None = None,
    max_message_bytes: int = 72 * 1024 * 1024,
) -> NotebookDocumentTransport
```

### Cell Helpers

```python
def create_code_cell(source, metadata=None, outputs=None, execution_count=None) -> NotebookNode
def create_markdown_cell(source, metadata=None) -> NotebookNode
```

### Notebook Types

```python
@dataclass
class NotebookCodeExecutionResult:
    status: str = "ok"
    execution_count: int | None = None
    cell_index: int = -1
    stdout: str = ""
    stderr: str = ""
    outputs: list[dict] = field(...)
    text_outputs: list[str] = field(...)
    formatted_output: str = ""
    error_message: str | None = None
    elapsed_seconds: float | None = None

@dataclass
class NotebookMarkdownCellResult:
    status: str = "ok"
    cell_index: int | None = None
    error_message: str | None = None
    elapsed_seconds: float | None = None
```

---

## `agent_jupyter_toolkit.utils`

### Factory Functions

```python
def create_kernel(mode="local", *, kernel_name="python3", ...) -> Session
def create_notebook_transport(mode, path, *, base_url=None, ...) -> NotebookDocumentTransport
```

### Execution Functions

```python
async def execute_code(
    session, code, *, timeout=120.0, format_outputs=True, subshell_id=None
)
    -> NotebookCodeExecutionResult

async def invoke_code_cell(notebook_session, code, *, timeout=120.0, format_outputs=True)
    -> NotebookCodeExecutionResult

async def invoke_existing_cell(notebook_session, *, index, code, timeout=120.0, format_outputs=True)
    -> NotebookCodeExecutionResult

async def invoke_markdown_cell(notebook_session, text, *, index=None)
    -> NotebookMarkdownCellResult

async def invoke_notebook_cells(notebook_session, cells, *, timeout=120.0)
    -> list[NotebookCodeExecutionResult]

async def get_session_info(notebook_session) -> dict

async def get_variables(session) -> list[str]

async def get_variable_value(session, name) -> Any

def convert_to_notebook_result(result, cell_index, *, elapsed_seconds=None, format_outputs=True)
    -> NotebookCodeExecutionResult
```

### Output Functions

```python
def extract_outputs(outputs: list[dict]) -> list[str]
def format_output(outputs: list[dict], *, include_types=False, max_length=1000) -> str
def get_result_value(outputs: list[dict]) -> Any | None
def has_error(outputs: list[dict]) -> bool
```

### Package Management

```python
async def check_package_availability(session, packages, timeout=120.0) -> dict[str, bool]
async def ensure_packages(session, packages, timeout=120.0) -> bool
async def ensure_packages_with_report(session, packages, timeout=120.0) -> dict
async def install_package(session, package, timeout=60.0) -> bool
async def update_dependencies(session, packages, timeout=120.0) -> bool

# Pre-defined package groups
SCIENTIFIC_PACKAGES: list[str]
ML_PACKAGES: list[str]
DATA_VIZ_PACKAGES: list[str]
WEB_PACKAGES: list[str]
```

Package arguments are PEP 508 requirement strings. Availability checks honor
versions, markers, and extras in the kernel environment. Direct URL references
are rejected because installed provenance cannot be verified consistently.

### Notebook File Helpers

```python
def create_minimal_notebook_content() -> dict
async def create_notebook_via_contents_api(base_url, path, token=None, headers=None) -> None
```

### Notebook Validation

```python
def validate_notebook(notebook) -> None
def normalize_notebook(
    notebook, *, strip_invalid_metadata=False
) -> tuple[int, NotebookNode]
```

Validation is non-mutating. Normalization returns a repaired copy and the
number of changes.
