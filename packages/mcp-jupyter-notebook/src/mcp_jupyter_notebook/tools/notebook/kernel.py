"""Kernel and runtime MCP tools for notebook sessions."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from mcp.types import ToolAnnotations

from agent_jupyter_toolkit.actions import NotebookActions
from mcp_jupyter_notebook._mcp import Context, FastMCP

from .common import get_manager, get_session, shared_action


def register_kernel_tools(
    mcp: FastMCP,
    *,
    check_package_availability_fn: Any,
    ensure_packages_with_report_fn: Any,
    get_session_info_fn: Any,
) -> None:
    """Register kernel, package, and introspection tools."""

    @mcp.tool(
        title="Install Packages",
        annotations=ToolAnnotations(
            title="Install Packages",
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=True,
        ),
    )
    async def notebook_packages_install(
        packages: list[str],
        ctx: Context,
        notebook_path: str | None = None,
        track: bool = True,
    ) -> dict[str, Any]:
        """Install Python packages into the kernel environment.

        When track=True (default), installed packages and their resolved versions
        are recorded in the notebook metadata under 'agent_dependencies', making
        the notebook self-documenting and reproducible.
        """
        session = get_session(ctx, notebook_path)
        await ctx.info(f"Installing packages: {', '.join(packages)}")
        report = await session.install_packages(packages, track=track)
        return {
            "ok": report.get("success", False),
            "packages": packages,
            "report": report.get("report", {}),
            "tracked": report.get("tracked", []),
        }

    @mcp.tool(
        title="Uninstall Packages",
        annotations=ToolAnnotations(
            title="Uninstall Packages",
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=True,
            open_world_hint=True,
        ),
    )
    async def notebook_packages_uninstall(
        packages: list[str],
        ctx: Context,
        notebook_path: str | None = None,
        untrack: bool = True,
    ) -> dict[str, Any]:
        """Uninstall Python packages from the kernel environment.

        When untrack=True (default), the packages are also removed from the
        notebook's dependency manifest in metadata.
        """
        session = get_session(ctx, notebook_path)
        await ctx.info(f"Uninstalling packages: {', '.join(packages)}")
        report = await session.uninstall_packages(packages, untrack=untrack)
        return {
            "ok": report.get("success", False),
            "packages": packages,
            "report": report.get("report", {}),
            "untracked": report.get("untracked", []),
        }

    @mcp.tool(
        title="Check Package Availability",
        annotations=ToolAnnotations(
            title="Check Package Availability",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    @shared_action("packages_check")
    async def notebook_packages_check(
        packages: list[str],
        ctx: Context,
        notebook_path: str | None = None,
    ) -> dict[str, Any]:
        return await NotebookActions(
            get_manager(ctx), check_package_availability_fn=check_package_availability_fn
        ).packages_check(packages=packages, notebook_path=notebook_path)

    @mcp.tool(
        title="List Tracked Dependencies",
        annotations=ToolAnnotations(
            title="List Tracked Dependencies",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    @shared_action("dependencies_list")
    async def notebook_dependencies_list(
        ctx: Context,
        notebook_path: str | None = None,
    ) -> dict[str, Any]:
        return await NotebookActions(get_manager(ctx)).dependencies_list(
            notebook_path=notebook_path
        )

    @mcp.tool(
        title="Interrupt Kernel",
        annotations=ToolAnnotations(
            title="Interrupt Kernel",
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    async def notebook_kernel_interrupt(
        ctx: Context,
        notebook_path: str | None = None,
    ) -> dict[str, Any]:
        """Interrupt the running kernel execution."""
        session = get_session(ctx, notebook_path)
        await ctx.info("Interrupting kernel")
        try:
            await session.kernel.interrupt()
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    @mcp.tool(
        title="Kernel Info",
        annotations=ToolAnnotations(
            title="Kernel Info",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    @shared_action("kernel_info")
    async def notebook_kernel_info(
        ctx: Context,
        notebook_path: str | None = None,
    ) -> dict[str, Any]:
        return await NotebookActions(get_manager(ctx)).kernel_info(notebook_path=notebook_path)

    @mcp.tool(
        title="Session Info",
        annotations=ToolAnnotations(
            title="Session Info",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    @shared_action("session_info")
    async def notebook_session_info(
        ctx: Context,
        notebook_path: str | None = None,
    ) -> dict[str, Any]:
        return await NotebookActions(
            get_manager(ctx), get_session_info_fn=get_session_info_fn
        ).session_info(notebook_path=notebook_path)

    @mcp.tool(
        title="Inspect Object",
        annotations=ToolAnnotations(
            title="Inspect Object",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    @shared_action("inspect")
    async def notebook_inspect(
        code: str,
        cursor_pos: int,
        ctx: Context,
        notebook_path: str | None = None,
        detail_level: int = 0,
    ) -> dict[str, Any]:
        return await NotebookActions(get_manager(ctx)).inspect(
            code=code, cursor_pos=cursor_pos, notebook_path=notebook_path, detail_level=detail_level
        )

    @mcp.tool(
        title="Code Completion",
        annotations=ToolAnnotations(
            title="Code Completion",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    @shared_action("complete")
    async def notebook_complete(
        code: str,
        cursor_pos: int,
        ctx: Context,
        notebook_path: str | None = None,
    ) -> dict[str, Any]:
        return await NotebookActions(get_manager(ctx)).complete(
            code=code, cursor_pos=cursor_pos, notebook_path=notebook_path
        )

    @mcp.tool(
        title="Check Code Completeness",
        annotations=ToolAnnotations(
            title="Check Code Completeness",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    @shared_action("code_is_complete")
    async def notebook_code_is_complete(
        code: str,
        ctx: Context,
        notebook_path: str | None = None,
    ) -> dict[str, Any]:
        return await NotebookActions(get_manager(ctx)).code_is_complete(
            code=code, notebook_path=notebook_path
        )

    @mcp.tool(
        title="Execution History",
        annotations=ToolAnnotations(
            title="Execution History",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    async def notebook_kernel_history(
        ctx: Context,
        notebook_path: str | None = None,
        n: int = 10,
        output: bool = False,
        raw: bool = True,
    ) -> dict[str, Any]:
        """Retrieve recent execution history from the kernel."""
        session = get_session(ctx, notebook_path)
        result = await session.kernel.history(n=n, output=output, raw=raw)
        return {
            "ok": result.status == "ok",
            "entries": [asdict(entry) for entry in result.history],
        }

    @mcp.tool(
        title="Restart Kernel",
        annotations=ToolAnnotations(
            title="Restart Kernel",
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    async def notebook_kernel_restart(
        ctx: Context,
        notebook_path: str | None = None,
    ) -> dict[str, Any]:
        """Restart the Jupyter kernel, clearing all state."""
        session = get_session(ctx, notebook_path)
        await ctx.info("Restarting kernel")
        try:
            await session.kernel.restart()
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    @mcp.tool(
        title="Create Kernel Subshell",
        annotations=ToolAnnotations(
            title="Create Kernel Subshell",
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def notebook_subshell_create(
        ctx: Context,
        notebook_path: str | None = None,
    ) -> dict[str, Any]:
        """Create a subshell when the kernel advertises subshell support."""
        session = get_session(ctx, notebook_path)
        try:
            subshell_id = await session.kernel.create_subshell()
            return {"ok": True, "subshell_id": subshell_id}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    @mcp.tool(
        title="List Kernel Subshells",
        annotations=ToolAnnotations(
            title="List Kernel Subshells",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    async def notebook_subshell_list(
        ctx: Context,
        notebook_path: str | None = None,
    ) -> dict[str, Any]:
        """List subshells when the kernel advertises subshell support."""
        session = get_session(ctx, notebook_path)
        try:
            subshell_ids = await session.kernel.list_subshells()
            return {"ok": True, "subshell_ids": subshell_ids}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    @mcp.tool(
        title="Delete Kernel Subshell",
        annotations=ToolAnnotations(
            title="Delete Kernel Subshell",
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def notebook_subshell_delete(
        subshell_id: str,
        ctx: Context,
        notebook_path: str | None = None,
    ) -> dict[str, Any]:
        """Delete a kernel subshell by ID."""
        session = get_session(ctx, notebook_path)
        try:
            await session.kernel.delete_subshell(subshell_id)
            return {"ok": True, "subshell_id": subshell_id}
        except Exception as exc:
            return {"ok": False, "subshell_id": subshell_id, "error": str(exc)}

    @mcp.tool(
        title="Kernel Debug Request",
        annotations=ToolAnnotations(
            title="Kernel Debug Request",
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def notebook_debug_request(
        request: dict[str, Any],
        ctx: Context,
        notebook_path: str | None = None,
    ) -> dict[str, Any]:
        """Send a Debug Adapter Protocol request to a capable kernel."""
        session = get_session(ctx, notebook_path)
        try:
            response = await session.kernel.debug(request)
            return {"ok": response.get("success", True), "response": response}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    @mcp.tool(
        title="Kernel Debug Events",
        annotations=ToolAnnotations(
            title="Kernel Debug Events",
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    async def notebook_debug_events(
        ctx: Context,
        notebook_path: str | None = None,
    ) -> dict[str, Any]:
        """Subscribe and consume pending DAP events. Poll before execution or initialize first."""
        session = get_session(ctx, notebook_path)
        try:
            return {"ok": True, **await session.kernel.debug_events()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
