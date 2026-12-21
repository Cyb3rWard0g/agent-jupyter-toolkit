import asyncio
import json
import os
import uuid

import aiohttp
import pytest

from agent_jupyter_toolkit.kernel import (
    KernelDisconnectedError,
    SessionConfig,
    create_session,
)
from agent_jupyter_toolkit.kernel.transports.server import ServerConfig

pytestmark = pytest.mark.asyncio

skip_server = pytest.mark.skipif(
    "JAT_SERVER_URL" not in os.environ,
    reason="Set JAT_SERVER_URL (and optionally JAT_SERVER_TOKEN) to run server tests.",
)


@skip_server
async def test_server_execute_ok():
    cfg = SessionConfig(
        mode="server",
        server=ServerConfig(
            base_url=os.environ["JAT_SERVER_URL"].rstrip("/"),
            token=os.getenv("JAT_SERVER_TOKEN"),
            kernel_name="python3",
        ),
    )
    sess = create_session(cfg)
    await sess.start()
    try:
        if expected_python := os.getenv("JAT_SERVER_PYTHON"):
            identity = await sess.execute(
                "import json, sys\nprint(json.dumps([sys.executable, sys.prefix]))", timeout=10
            )
            assert identity.status == "ok"
            assert json.loads(identity.stdout) == [expected_python, os.environ["JAT_SERVER_PREFIX"]]
        res = await sess.execute("print('hello from server')\n40+2", timeout=10)
        assert res.status == "ok"
        assert "hello from server" in res.stdout
        assert any(
            o.get("output_type") in ("stream", "execute_result", "display_data")
            for o in res.outputs
        )
    finally:
        await sess.shutdown()


@skip_server
async def test_server_optional_control_channel_workflows():
    cfg = SessionConfig(
        mode="server",
        server=ServerConfig(
            base_url=os.environ["JAT_SERVER_URL"].rstrip("/"),
            token=os.getenv("JAT_SERVER_TOKEN"),
            kernel_name="python3",
        ),
    )
    sess = create_session(cfg)
    await sess.start()
    subshell_id = None
    try:
        info = await sess.kernel_info()
        if "debugger" in info.supported_features:
            response = await sess.debug({"seq": 1, "type": "request", "command": "debugInfo"})
            assert response.get("success") is not False
        if "kernel subshells" in info.supported_features:
            subshell_id = await sess.create_subshell()
            assert subshell_id in await sess.list_subshells()
            result = await sess.execute(
                "print('remote subshell')", subshell_id=subshell_id, timeout=10
            )
            assert result.status == "ok"
            assert result.stdout == "remote subshell\n"
    finally:
        if subshell_id is not None:
            await sess.delete_subshell(subshell_id)
        await sess.shutdown()


@skip_server
async def test_server_restart_clears_namespace_and_keeps_session_usable():
    cfg = SessionConfig(
        mode="server",
        server=ServerConfig(
            base_url=os.environ["JAT_SERVER_URL"].rstrip("/"),
            token=os.getenv("JAT_SERVER_TOKEN"),
            kernel_name="python3",
        ),
    )
    sess = create_session(cfg)
    await sess.start()
    try:
        first = await sess.execute("x = 41", timeout=10)
        assert first.status == "ok"

        before_restart = await sess.execute("print(x)", timeout=10)
        assert before_restart.status == "ok"
        assert "41" in before_restart.stdout

        await sess.restart()

        after_restart = await sess.execute("print('server kernel alive after restart')", timeout=10)
        assert after_restart.status == "ok"
        assert "server kernel alive after restart" in after_restart.stdout

        missing_name = await sess.execute("x", timeout=10)
        assert missing_name.status == "error"
        assert any(
            output.get("output_type") == "error" and output.get("ename") == "NameError"
            for output in missing_name.outputs
        )
    finally:
        await sess.shutdown()


@skip_server
async def test_notebook_session_reuse_and_borrowed_shutdown_preserves_kernel():
    server = ServerConfig(
        base_url=os.environ["JAT_SERVER_URL"].rstrip("/"),
        token=os.getenv("JAT_SERVER_TOKEN"),
        kernel_name="python3",
        notebook_path="shared/session-ownership.ipynb",
    )
    owner = create_session(SessionConfig(mode="server", server=server))
    borrower = create_session(SessionConfig(mode="server", server=server))
    await owner.start()
    try:
        await owner.execute("shared_value = 41", timeout=10)
        await borrower.start()
        assert borrower.session_info().kernel_id == owner.session_info().kernel_id
        assert borrower.session_info().owns_kernel is False
        await borrower.shutdown()

        result = await owner.execute("shared_value + 1", timeout=10)
        assert result.outputs[-1]["data"]["text/plain"] == "42"
    finally:
        await borrower.shutdown()
        await owner.shutdown()


@skip_server
async def test_server_allocated_kernel_survives_explicit_shutdown():
    server = ServerConfig(
        base_url=os.environ["JAT_SERVER_URL"].rstrip("/"),
        token=os.getenv("JAT_SERVER_TOKEN"),
        notebook_path=f"session-{uuid.uuid4().hex}.ipynb",
        kernel_allocation="session",
    )
    config = SessionConfig(mode="server", server=server)
    session = create_session(config)
    await session.start()
    info = session.session_info()
    try:
        assert info.server_session_id and info.kernel_id
        assert not info.owns_kernel and not info.owns_session
        assert (await session.execute("value = 42", timeout=10)).status == "ok"
        await session.shutdown_kernel()
        async with create_session(config) as other:
            assert other.session_info().kernel_id == info.kernel_id
            assert (await other.execute("print(value)", timeout=10)).stdout == "42\n"
    finally:
        await session.shutdown()
        # The test server retains the session after both clients disconnect.
        headers = {"Authorization": f"token {server.token}"} if server.token else {}
        async with aiohttp.ClientSession(headers=headers) as http:
            async with http.delete(f"{server.base_url}/api/sessions/{info.server_session_id}") as r:
                r.raise_for_status()


@skip_server
async def test_server_disconnect_finishes_unlimited_execution_with_typed_error():
    session = create_session(
        SessionConfig(
            mode="server",
            server=ServerConfig(
                base_url=os.environ["JAT_SERVER_URL"].rstrip("/"),
                token=os.getenv("JAT_SERVER_TOKEN"),
            ),
        )
    )
    await session.start()
    try:
        started = asyncio.Event()

        async def on_output(outputs, _execution_count):
            if any("started" in output.get("text", "") for output in outputs):
                started.set()

        task = asyncio.create_task(
            session.execute(
                "import time\nprint('started', flush=True)\ntime.sleep(30)",
                output_callback=on_output,
            )
        )
        await asyncio.wait_for(started.wait(), timeout=3)
        await session._transport._ws.close()
        with pytest.raises(KernelDisconnectedError) as raised:
            await asyncio.wait_for(task, timeout=3)
        assert "started" in raised.value.partial_result.stdout
        assert raised.value.partial_result.outcome == "unknown"
    finally:
        await session.shutdown()


@skip_server
async def test_second_opener_preserves_first_kernel(monkeypatch):
    server = ServerConfig(
        base_url=os.environ["JAT_SERVER_URL"],
        token=os.getenv("JAT_SERVER_TOKEN"),
        notebook_path=f"race-{uuid.uuid4().hex}.ipynb",
    )
    first = create_session(SessionConfig(mode="server", server=server))
    second = create_session(SessionConfig(mode="server", server=server))
    post = second._transport._create_session_for_path

    async def delayed_post(*args, **kwargs):
        # The second client's GET found no session. Open the first one before POST.
        await first.start()
        assert (await first.execute("shared = 42", timeout=12)).status == "ok"
        return await post(*args, **kwargs)

    monkeypatch.setattr(second._transport, "_create_session_for_path", delayed_post)
    try:
        await second.start()
        assert first.session_info().kernel_id == second.session_info().kernel_id
        claimed = second.session_info().owns_session
        await second.shutdown()
        alive = await first.is_alive()
        assert (claimed, alive) == (False, True)
    finally:
        await second.shutdown()
        await first.shutdown()


@skip_server
async def test_server_message_limits_and_stdin():
    config = ServerConfig(
        base_url=os.environ["JAT_SERVER_URL"], token=os.getenv("JAT_SERVER_TOKEN")
    )
    async with create_session(SessionConfig(mode="server", server=config)) as session:
        with pytest.raises(ValueError, match="allow_stdin"):
            await session.execute("input()", allow_stdin=True)
        result = await session.execute(
            "from IPython.display import display\n"
            "display({'text/plain': 'a'*(5*1024*1024)},raw=True)",
            timeout=15,
        )
        assert result.status == "ok"
        assert len(result.outputs[0]["data"]["text/plain"]) == 5 * 1024 * 1024
    config.max_message_bytes = 64 * 1024
    async with create_session(SessionConfig(mode="server", server=config)) as session:
        with pytest.raises(KernelDisconnectedError, match="exceeds"):
            await session.execute(
                "from IPython.display import display\ndisplay({'text/plain':'x'*131072},raw=True)",
                timeout=10,
            )


@skip_server
@pytest.mark.parametrize("collaboration", ["disabled", "required"])
async def test_new_server_notebook_kernel_metadata(collaboration):
    from agent_jupyter_toolkit.notebook import NotebookWorkspace, NotebookWorkspaceConfig

    if collaboration == "required" and "JAT_COLLAB_URL" not in os.environ:
        pytest.skip("Needs collaboration")
    prefix = "JAT_SERVER" if collaboration == "disabled" else "JAT_COLLAB"
    config = NotebookWorkspaceConfig(
        mode="server",
        base_url=os.environ[f"{prefix}_URL"],
        token=os.getenv(f"{prefix}_TOKEN"),
        collaboration_mode=collaboration,
    )
    async with NotebookWorkspace(config) as workspace:
        path = f"metadata-{uuid.uuid4().hex}.ipynb"
        session = await workspace.open(path)
        metadata = await session.doc.get_metadata()
        assert metadata["kernelspec"]["name"] == "python3"
        assert metadata["language_info"]["name"] == "python"
        if collaboration == "required":
            # The server keeps watching the file after the last client leaves.
            # Check the autosave and let the isolated server root own cleanup.
            await session.doc.wait_until_persisted(metadata=metadata)
        else:
            assert await workspace.delete(path)
