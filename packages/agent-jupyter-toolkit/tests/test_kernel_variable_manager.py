import base64
import json
import queue
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from jupyter_client import AsyncKernelClient

from agent_jupyter_toolkit.kernel import SessionConfig, create_session
from agent_jupyter_toolkit.kernel.variables import VariableManager

pytestmark = pytest.mark.asyncio


async def test_kernel_variable_manager():
    sess = create_session(SessionConfig(mode="local", kernel_name="python3"))
    await sess.start()
    try:
        var_mgr = VariableManager(sess)
        # Create variable
        await sess.execute("x = 123")
        var_list = await var_mgr.list()
        assert "x" in var_list
        # Get variable
        value = await var_mgr.get("x")
        assert value == 123 or str(value) == "123"
        detailed = await var_mgr.list(detailed=True)
        x = next(item for item in detailed if item["name"] == "x")
        assert x["type"] == ["builtins", "int"]
        assert isinstance(x["size"], int)
        assert "_ajt_describe_variables" not in await var_mgr.list()
    finally:
        await sess.shutdown()


async def test_variable_set_rejects_lossy_values_and_kernel_errors():
    session = SimpleNamespace(execute=AsyncMock())
    manager = VariableManager(session)

    with pytest.raises(TypeError, match="JSON-compatible"):
        await manager.set("value", object())
    session.execute.assert_not_awaited()

    session.execute.return_value = SimpleNamespace(status="error", stderr="assignment failed")
    with pytest.raises(RuntimeError, match="assignment failed"):
        await manager.set("value", {"ok": True})


async def test_no_assignment_payload_in_broadcast():
    async with create_session() as session:
        observer = AsyncKernelClient()
        observer.load_connection_file(session.session_info().connection_file)
        observer.start_channels()
        try:
            await observer.wait_for_ready(timeout=12)
            marker = {"password": "SYNTHETIC_VALUE_ONLY"}
            encoded = base64.b64encode(json.dumps(marker, separators=(",", ":")).encode()).decode()
            await session.execute("canary = 1", timeout=6)
            await VariableManager(session).set("_mcp_pg_params", marker)
            await session.execute("quiet_control = 1", silent=True, store_history=False, timeout=6)
            inputs = []
            while True:
                try:
                    msg = await observer.get_iopub_msg(timeout=0.6)
                except queue.Empty:
                    break
                if msg["msg_type"] == "execute_input":
                    inputs.append(msg["content"]["code"])
            assert "canary = 1" in inputs
            assert "quiet_control = 1" not in inputs
            assert not any(encoded in source or marker["password"] in source for source in inputs)
        finally:
            observer.stop_channels()


async def test_variable_listing_does_not_mutate_user_namespace():
    async with create_session() as session:
        await session.execute("json = 123\nuser_vars = 42\n_ajt_describe_variables = 99", timeout=8)
        manager = VariableManager(session)
        await manager.list()
        await manager.list(detailed=True)
        result = await session.execute(
            "print(json == 123, user_vars == 42, globals().get('_ajt_describe_variables') == 99)",
            timeout=8,
        )
        assert result.stdout.strip() == "True True True"


async def test_inspection_preserves_variables_and_history():
    from agent_jupyter_toolkit.utils.packages import check_package_availability

    async with create_session() as session:
        manager = VariableManager(session)
        await session.execute(
            "import math\nstatus = 7\np = 11\nx = None\nclass Row: pass\nrow = Row()"
        )
        before = (await session.history(n=1)).history
        assert await manager.lookup("x") == (True, None)
        assert await manager.lookup("missing") == (False, None)
        assert await check_package_availability(session, ["ipykernel"]) == {"ipykernel": True}
        assert await manager.get("status") == 7
        assert await manager.get("p") == 11
        names = await manager.list()
        assert "row" in names and not {"In", "Out", "math", "PKGS"}.intersection(names)
        assert (await session.history(n=1)).history == before
