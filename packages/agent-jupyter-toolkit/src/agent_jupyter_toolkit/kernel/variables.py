"""
Variable management utilities for kernel subsystem.

This module provides utilities for managing variables in Jupyter kernels,
including setting, getting, and listing variables across different programming
languages. It uses the session interface for code execution.

Example:
    ```python
    from agent_jupyter_toolkit.kernel.session import create_session
    from agent_jupyter_toolkit.kernel.variables import VariableManager

    session = await create_session()
    var_manager = VariableManager(session)

    # Set a variable
    await var_manager.set("my_var", [1, 2, 3])

    # Get a variable
    value = await var_manager.get("my_var")

    # List all variables
    vars_list = await var_manager.list()
    ```
"""

import json
import keyword
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .session import Session

from .python_helper import run_python_helper
from .types import VariableDescription
from .variable_ops import VARIABLE_OPS


class VariableManager:
    """
    Language-agnostic variable manager for kernel variable operations.

    This class provides a high-level interface for setting, getting, and listing
    variables in a kernel session. It handles serialization and uses appropriate
    code templates for different programming languages.

    Attributes:
        session: The kernel session used for code execution
        language: Programming language of the target kernel
    """

    def __init__(self, session: "Session", language: str = "python"):
        """
        Initialize the variable manager.

        Args:
            session: Active kernel session for code execution
            language: Programming language (currently only "python" supported)
        """
        self.session = session
        self.language = language

    @staticmethod
    def _validate_variable_name(name: str) -> None:
        if not isinstance(name, str) or not name.isidentifier() or keyword.iskeyword(name):
            raise ValueError(f"Invalid variable name: {name!r}")

    async def set(self, name: str, value: Any, mimetype: str | None = None) -> None:
        """
        Set a variable in the kernel as its native Python object.

        This method serializes the value appropriately and executes code
        to assign it to the specified variable name in the kernel namespace.

        Args:
            name: Variable name to assign
            value: Python object to assign
            mimetype: Optional transfer type. Only ``application/json`` is
                supported by the language-neutral assignment contract.

        Raises:
            Exception: If the variable assignment fails
        """
        self._validate_variable_name(name)
        if mimetype not in (None, "application/json"):
            raise ValueError(f"Unsupported variable transfer mimetype: {mimetype!r}")

        try:
            json.dumps(value, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise TypeError("VariableManager.set only accepts JSON-compatible values") from exc
        await run_python_helper(
            self.session,
            VARIABLE_OPS.get(self.language, "set"),
            inputs={"name": name, "value": value},
        )

    async def lookup(self, name: str) -> tuple[bool, Any]:
        """Retrieve a JSON value and distinguish a missing name from a bound None."""
        self._validate_variable_name(name)
        data = await run_python_helper(
            self.session, VARIABLE_OPS.get(self.language, "get"), inputs={"name": name}
        )
        return data["found"], data["value"]

    async def get(self, name: str) -> Any:
        """Return a JSON-compatible value, or None when the name is absent."""
        _, value = await self.lookup(name)
        return value

    async def list(self, *, detailed: bool = False) -> list[str] | list[VariableDescription]:
        """List user data, optionally including Python type and shallow size."""
        op = "list_detailed" if detailed else "list"
        payload = await run_python_helper(self.session, VARIABLE_OPS.get(self.language, op))
        if not isinstance(payload, list):
            raise RuntimeError("Variable listing returned an unexpected JSON value")
        return payload
