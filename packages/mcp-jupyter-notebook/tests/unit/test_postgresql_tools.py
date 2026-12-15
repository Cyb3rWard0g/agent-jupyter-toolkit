"""PostgreSQL tools with a synthetic database driver."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent_jupyter_toolkit.kernel import create_session
from agent_jupyter_toolkit.kernel.hooks import kernel_hooks
from mcp_jupyter_notebook._mcp import FastMCP
from mcp_jupyter_notebook.tools import postgresql, register_postgresql_tools


def test_register_postgresql_tools_registers_expected_tools():
    mcp = FastMCP("test")
    register_postgresql_tools(mcp)

    tool_names = {t.name for t in mcp._tool_manager.list_tools()}

    assert "postgresql_connect" in tool_names
    assert "postgresql_test_connection" in tool_names
    assert "postgresql_close" in tool_names
    assert "postgresql_query_to_df" in tool_names
    assert "postgresql_schema_list_tables" in tool_names
    assert "postgresql_schema_list_columns" in tool_names
    assert "postgresql_schema_tree" in tool_names
    assert "postgresql_reset" in tool_names


@pytest.mark.asyncio
async def test_database_setup_keeps_credentials_out_of_history_hooks_and_globals(monkeypatch):
    server = FastMCP("test")
    register_postgresql_tools(server)
    tools = {t.name: t.fn for t in server._tool_manager.list_tools()}
    ctx = SimpleNamespace(info=AsyncMock())
    marker = "SYNTHETIC_MARKER"
    recorded = []
    monkeypatch.setattr(
        postgresql, "ensure_packages_with_report", AsyncMock(return_value={"success": True})
    )
    async with create_session() as kernel:
        session = SimpleNamespace(kernel=kernel)
        monkeypatch.setattr(postgresql, "_get_session", lambda *_: session)

        async def visible(_session, code, **kwargs):
            recorded.append(code)
            result = await kernel.execute(code, **kwargs)
            assert result.status == "ok"
            return SimpleNamespace(
                cell_index=0, stdout=result.stdout, stderr=result.stderr, status=result.status
            )

        monkeypatch.setattr(postgresql, "invoke_code_cell", visible)
        await kernel.execute("""
import sys, types
class FakeConnection:
    def close(self): pass
sys.modules['psycopg'] = types.SimpleNamespace(connect=lambda *args, **kwargs: FakeConnection())
_params = 'untouched'
""")
        kernel_hooks.register_before_execute_hook(recorded.append)
        try:
            reply = await tools["postgresql_connect"](
                ctx=ctx,
                dsn=f"postgresql://user:{marker}@localhost/db",
                test_query=None,
                prefer_agent_data_toolkit=False,
            )
            assert reply["ok"] and marker not in str(reply)
            assert marker not in str(recorded)
            assert marker not in str((await kernel.history(n=5)).history)
            check = await kernel.execute(
                "print(_params, '_mcp_pg_params' in globals(), '_explicit_dsn' in globals())"
            )
            assert check.stdout.strip() == "untouched False False"
            assert (await tools["postgresql_close"](ctx=ctx))["ok"]
            assert not (await tools["postgresql_connect"](ctx=ctx, connection_name="bad()"))["ok"]
        finally:
            kernel_hooks.unregister_before_execute_hook(recorded.append)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "options", [{"dsn": "synthetic"}, {"password": "synthetic"}, {"use_mcp_env_dsn": True}]
)
async def test_borrowed_kernel_does_not_receive_credentials(monkeypatch, options):
    server = FastMCP("test")
    register_postgresql_tools(server)
    kernel = SimpleNamespace(
        session_info=lambda: SimpleNamespace(owns_kernel=False), execute=AsyncMock()
    )
    monkeypatch.setattr(postgresql, "_get_session", lambda *_: SimpleNamespace(kernel=kernel))
    install = AsyncMock()
    monkeypatch.setattr(postgresql, "ensure_packages_with_report", install)
    result = await server._tool_manager._tools["postgresql_connect"].fn(
        ctx=SimpleNamespace(info=AsyncMock()), **options
    )
    assert not result["ok"] and "borrowed kernel" in result["error"]
    assert "synthetic" not in str(result)
    kernel.execute.assert_not_awaited()
    install.assert_not_awaited()
