"""Notebook file operations used by :mod:`agent_jupyter_toolkit.notebook.workspace`."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

import aiohttp
import nbformat

from .config import local_notebook_path

log = logging.getLogger(__name__)

NotebookInfo = dict[str, Any]
IsOpen = Callable[[str], bool]


class WorkspaceFileBackend(Protocol):
    """Storage operations needed by a notebook workspace."""

    async def ensure_notebook(self, path: str) -> bool: ...

    async def list_notebooks(
        self, directory: str, recursive: bool, is_open: IsOpen
    ) -> list[NotebookInfo]: ...

    async def validate_delete(self, path: str) -> bool: ...

    async def delete_notebook(self, path: str) -> bool: ...


class LocalWorkspaceFiles:
    """Discover, create, and delete notebooks on the local filesystem."""

    async def ensure_notebook(self, path: str) -> bool:
        notebook_path = local_notebook_path(path)
        if notebook_path.exists():
            return False
        notebook_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with notebook_path.open("x", encoding="utf-8") as stream:
                nbformat.write(nbformat.v4.new_notebook(), stream)
        except FileExistsError:
            return False
        log.info("Created notebook: %s", notebook_path)
        return True

    async def list_notebooks(
        self, directory: str, recursive: bool, is_open: IsOpen
    ) -> list[NotebookInfo]:
        root = local_notebook_path(directory)
        if not root.is_dir():
            return []

        pattern = "**/*.ipynb" if recursive else "*.ipynb"
        results: list[NotebookInfo] = []
        for path in sorted(root.glob(pattern)):
            if path.is_symlink() or not path.is_file():
                continue
            relative = (
                str(path.relative_to(Path.cwd())) if path.is_relative_to(Path.cwd()) else str(path)
            )
            results.append(
                {
                    "path": relative,
                    "name": path.name,
                    "is_open": is_open(str(path)),
                }
            )
        return results

    async def validate_delete(self, path: str) -> bool:
        target = local_notebook_path(path, deleting=True)
        if not target.exists():
            return False
        if not target.is_file():
            raise ValueError("Deletion requires a regular notebook file")
        doc = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or not isinstance(doc.get("nbformat"), int):
            raise ValueError("Invalid notebook document")
        cells = "cells" if doc["nbformat"] >= 4 else "worksheets"
        if not isinstance(doc.get(cells), list) or not isinstance(doc.get("metadata"), dict):
            raise ValueError("Invalid notebook document")
        return True

    async def delete_notebook(self, path: str) -> bool:
        if not await self.validate_delete(path):
            return True
        notebook_path = local_notebook_path(path, deleting=True)
        try:
            notebook_path.unlink(missing_ok=True)
        except OSError as exc:
            raise RuntimeError(f"Failed to delete {notebook_path}: {exc}") from exc
        log.info("Deleted local notebook: %s", notebook_path)
        return True


def server_delete_path(path: str) -> str:
    """Reject ambiguous Contents paths before normalizing the workspace key."""
    path = path.strip("/")
    if (
        not path.lower().endswith(".ipynb")
        or "\\" in path
        or any(part in {"", ".", ".."} for part in path.split("/"))
    ):
        raise ValueError("Deletion requires an unambiguous .ipynb path")
    return path


class ServerWorkspaceFiles:
    """Discover and delete notebooks through the Jupyter Contents API."""

    def __init__(
        self,
        base_url: str | None,
        *,
        token: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/") if base_url else None
        self._headers = dict(headers or {})
        if token:
            self._headers["Authorization"] = f"Token {token}"

    async def ensure_notebook(self, path: str) -> bool:
        # The document transport owns remote creation and its startup checks.
        return False

    async def list_notebooks(
        self, directory: str, recursive: bool, is_open: IsOpen
    ) -> list[NotebookInfo]:
        path = "" if directory == "." else directory
        results: list[NotebookInfo] = []
        async with aiohttp.ClientSession(headers=self._headers) as session:
            await self._fetch_contents(session, path, results, recursive, is_open)
        return results

    async def validate_delete(self, path: str) -> bool:
        url = self._contents_url(server_delete_path(path))
        async with aiohttp.ClientSession(headers=self._headers) as session:
            async with session.get(url, params={"content": "0"}) as response:
                if response.status == 404:
                    return False
                if response.status != 200:
                    await self._raise_response_error("GET", url, response)
                model = await response.json()
                if model.get("type") != "notebook":
                    raise ValueError("Contents target is not a notebook")
                return True

    async def delete_notebook(self, path: str) -> bool:
        if not await self.validate_delete(path):
            return True
        url = self._contents_url(path)
        async with aiohttp.ClientSession(headers=self._headers) as session:
            async with session.delete(url) as response:
                if response.status == 204:
                    log.info("Deleted server notebook: %s", path)
                    return True
                if response.status == 404:
                    log.debug("Server notebook already absent: %s", path)
                    return True
                await self._raise_response_error("DELETE", url, response)
        raise AssertionError("unreachable")

    async def _fetch_contents(
        self,
        session: aiohttp.ClientSession,
        path: str,
        results: list[NotebookInfo],
        recursive: bool,
        is_open: IsOpen,
    ) -> None:
        url = self._contents_url(path)
        async with session.get(url, params={"content": "1"}) as response:
            if response.status != 200:
                await self._raise_response_error("GET", url, response)
            data = await response.json()

        if data.get("type") != "directory":
            return
        for item in data.get("content", []):
            if item.get("type") == "notebook":
                notebook_path = str(item["path"])
                results.append(
                    {
                        "path": notebook_path,
                        "name": item["name"],
                        "is_open": is_open(notebook_path),
                    }
                )
            elif item.get("type") == "directory" and recursive:
                await self._fetch_contents(
                    session,
                    str(item["path"]),
                    results,
                    recursive,
                    is_open,
                )

    def _contents_url(self, path: str) -> str:
        """Build a Contents URL while retaining path separators and escaping data."""
        if self._base_url is None:
            raise RuntimeError("base_url is required in server mode")
        encoded_path = quote(path.strip("/"), safe="/")
        return f"{self._base_url}/api/contents/{encoded_path}"

    @staticmethod
    async def _raise_response_error(
        method: str, url: str, response: aiohttp.ClientResponse
    ) -> None:
        text = await response.text()
        raise RuntimeError(f"{method} {url} failed ({response.status}): {text}")


def create_workspace_file_backend(
    mode: str,
    *,
    base_url: str | None,
    token: str | None,
    headers: dict[str, str] | None,
) -> WorkspaceFileBackend:
    """Create the file backend corresponding to workspace mode."""
    if mode == "local":
        return LocalWorkspaceFiles()
    return ServerWorkspaceFiles(base_url, token=token, headers=headers)
