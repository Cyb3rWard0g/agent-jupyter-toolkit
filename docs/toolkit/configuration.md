# Configuration

`agent-jupyter-toolkit` uses environment variables and dataclass-based
configuration for runtime behavior.

## Kernel Configuration

Kernel sessions are configured via `SessionConfig` and `ServerConfig` dataclasses
passed to `create_session()`:

### `SessionConfig`

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `mode` | `str` | `"local"` | `"local"`, `"server"` or the `"remote"` alias |
| `kernel_name` | `str` | `"python3"` | Kernel spec to spawn |
| `connection_file_name` | `str \| None` | `None` | Attach to existing kernel (local mode) |
| `allow_attached_interrupt` | `bool` | `False` | Opt in to a control interrupt that affects all clients. Windows IPykernel requires the owning session. |
| `packer` | `str \| None` | `None` | Serializer name (`"json"`, `"orjson"`) |
| `startup_timeout` | `float` | `60.0` | Seconds to wait for local kernel readiness |
| `cwd` | `str \| None` | `None` | Working directory for a newly launched local kernel |
| `env` | `dict[str, str] \| None` | `None` | Environment overrides merged into the launch environment |
| `kernel_args` | `list[str]` | `[]` | Additional kernelspec launch arguments |
| `max_output_bytes` | `int \| None` | `52428800` | Visible output budget; `None` disables the limit |
| `output_callback_timeout` | `float \| None` | `30.0` | Per-callback delivery limit; `None` disables it |
| `transport_encryption` | `str` | `"disabled"` | CurveZMQ policy: `disabled`, `auto`, or `required` |
| `manager_factory` | `Callable \| None` | `None` | Factory implementing the toolkit's `KernelManager` interface |
| `server` | `ServerConfig \| None` | `None` | Required when `mode="server"` |

When `connection_file_name` is set, it must identify an existing file. A missing
file raises `FileNotFoundError` and never launches a replacement kernel. `cwd`,
`env`, `kernel_args`, and `transport_encryption` are launch-only options and are
rejected in attachment mode.

`transport_encryption="required"` requires a Curve-capable libzmq and a
kernelspec that declares `curve` in `metadata.supported_encryption`. `auto`
allows a fallback for kernelspecs without that declaration when libzmq supports
Curve. Check `session.session_info().encryption_enabled` for the active state.
For connections to Jupyter Server, use an HTTPS `base_url` to encrypt HTTP and
WebSocket traffic.

### `ServerConfig`

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `base_url` | `str` | — | Jupyter Server URL (e.g., `http://localhost:8888`) |
| `token` | `str \| None` | `None` | API token for `Authorization: Token <token>` |
| `headers` | `dict \| None` | `None` | Extra HTTP headers (cookies, XSRF, etc.) |
| `kernel_name` | `str` | `"python3"` | Kernel to create on the server |
| `notebook_path` | `str \| None` | `None` | Bind kernel to a specific notebook via Sessions API |
| `kernel_allocation` | `str` | `"reserved"` | Use `"session"` with `notebook_path` to let the server allocate and retain the kernel. See [kernel sessions](kernel-sessions.md). |
| `request_timeout` | `float` | `30.0` | Timeout for server control requests |
| `startup_timeout` | `float` | `60.0` | Deadline for initial connection and restart readiness |
| `max_message_bytes` | `int` | `75497472` | Maximum incoming WebSocket message size (72 MiB) |
| `max_output_bytes` | `int \| None` | `52428800` | Visible output budget; `None` disables the limit |
| `output_callback_timeout` | `float \| None` | `30.0` | Per-callback delivery limit; `None` disables it |

The server transport sends authentication in headers. Proxies must forward
those headers on WebSocket upgrades. Message limits apply before the visible
output budget. Server execution rejects `allow_stdin=True` because the client
cannot answer prompts.

Use `ServerConfig` for remote kernel settings when constructing `SessionConfig`
directly. The `create_kernel` factory forwards these settings for you.

### Example

```python
import os
from agent_jupyter_toolkit.kernel import SessionConfig, ServerConfig

# Local with custom kernel
config = SessionConfig(mode="local", kernel_name="julia-1.9")

# Remote with full configuration
config = SessionConfig(
    mode="server",
    server=ServerConfig(
        base_url=os.environ["JUPYTER_BASE_URL"],
        token=os.environ["JUPYTER_TOKEN"],
        kernel_name="python3",
        notebook_path="project/analysis.ipynb",
    ),
)
```

## Saved Notebook Datasets

Install `agent-jupyter-toolkit[dataframe]` and configure
`NotebookWorkspaceConfig(dataset_root=...)` to enable `workspace.datasets`.
Call its `begin`, `append`, and `commit` methods with an open `NotebookSession`.
The workspace uses `kernel_dataset_root` if the Python kernel mounts the same
persistent storage at a different absolute path. The kernel needs pandas and
PyArrow to run the saved loader cell. See the [storage configuration and replay
requirements](../mcp-server/configuration.md#saved-notebook-datasets).

## Notebook Environment Variables

The local workspace and file transport check configured roots when accessing
a path. The standalone `ensure_allowed` helpers read the environment at import.

### `JAT_NOTEBOOK_ALLOWLIST`

Comma-separated list of allowed filesystem paths for local notebook
operations. Paths are resolved to absolute form.

```bash
export JAT_NOTEBOOK_ALLOWLIST="/home/user/notebooks,/tmp/scratch"
```

Explicit roots restrict workspace opens, file transport reads and writes,
directory listings and deletes. They can name a file or directory. Paths outside
those roots raise `PermissionError`. An empty entry adds no directory.

With no setting, SDK callers can open explicit paths anywhere their account
can access. Local deletion and the standalone path helpers default to the
current working directory. Set the variable before starting an agent to
restrict all workspace operations.

### `JAT_NOTEBOOK_TIMEOUT`

Default execution timeout in seconds for notebook operations:

```bash
export JAT_NOTEBOOK_TIMEOUT=30
```

- Default: `20` seconds
- Must be a positive integer
- Invalid values fall back to the default

### `JAT_NOTEBOOK_KERNEL_PREWARM`

Python code executed automatically when a kernel starts to warm up common
imports:

```bash
export JAT_NOTEBOOK_KERNEL_PREWARM="import pandas as pd; import numpy as np"
```

- Default: `"import pandas as pd; import numpy as np; import json, os, sys"`
- Set to empty string to disable prewarming
- Only runs for Python kernels

## Notebook Transport Configuration

The table describes `make_document_transport()`. Use `mode="none"` for
execution without a document. The `create_notebook_transport()` utility takes
a single `path` argument and accepts `base_url` and `headers` in server mode.

| Parameter | Type | Description |
|-----------|------|-------------|
| `mode` | `str` | `"local"`, `"server"` or the `"remote"` alias |
| `local_path` | `str` | Filesystem path for local mode |
| `remote_base` | `str` | Server URL for remote mode |
| `remote_path` | `str` | Notebook path on server |
| `token` | `str` | Authentication token |
| `headers_json` | `str` | JSON string of extra headers |
| `prefer_collab` | `bool` | Use Yjs/CRDT transport if available |
| `collaboration_mode` | `str \| None` | `required`, `preferred`, or `disabled`; overrides `prefer_collab` |
| `create_if_missing` | `bool` | Create notebook if it doesn't exist |
| `max_message_bytes` | `int` | Maximum collaboration WebSocket message size, 72 MiB by default |
| `local_autosave_delay` | `float` | Debounce delay for local writes (seconds) |

## Logging

The toolkit uses standard Python `logging` throughout. To enable debug output:

```python
import logging

# All toolkit logging
logging.getLogger("agent_jupyter_toolkit").setLevel(logging.DEBUG)

# Just kernel operations
logging.getLogger("agent_jupyter_toolkit.kernel").setLevel(logging.DEBUG)

# Just notebook operations
logging.getLogger("agent_jupyter_toolkit.notebook").setLevel(logging.DEBUG)
```

Key logger names:

| Logger | Covers |
|--------|--------|
| `agent_jupyter_toolkit.kernel.session` | Session lifecycle |
| `agent_jupyter_toolkit.kernel.transports.local` | ZMQ transport messages |
| `agent_jupyter_toolkit.kernel.transports.server` | HTTP/WS transport |
| `agent_jupyter_toolkit.kernel.manager` | Kernel process management |
| `agent_jupyter_toolkit.notebook.session` | Notebook session orchestration |
| `agent_jupyter_toolkit.notebook.transports.local_file` | Local file I/O |
| `agent_jupyter_toolkit.notebook.transports.contents` | Contents API requests |
| `agent_jupyter_toolkit.notebook.transports.collab` | Yjs/CRDT sync |

## Security Considerations

### Path allowlisting

Set `JAT_NOTEBOOK_ALLOWLIST` to confine notebook file operations to the listed
paths. A running kernel still has its own filesystem permissions.

```python
from agent_jupyter_toolkit.notebook.utils import ensure_allowed

# OK — within CWD (default allowlist)
path = ensure_allowed(Path("notebooks/analysis.ipynb"))

# PermissionError — outside allowlist
path = ensure_allowed(Path("/etc/passwd"))
```

### Variable injection prevention

`VariableManager.set()` validates identifiers and passes strict JSON through a
silent, history-free IPython request. Hidden helpers use a separate namespace
and return JSON in the shell reply, capped at 8 MiB. Values stay out of
ordinary execution hooks and `execute_input` broadcasts. Anyone who can run
code in the same kernel can still inspect its state.

### Pickle warnings

The MIME type serialization system uses `pickle` as a last-resort fallback.
This logs a warning because deserialization of untrusted pickle data is a
security risk. Prefer JSON-serializable types or register custom handlers.
