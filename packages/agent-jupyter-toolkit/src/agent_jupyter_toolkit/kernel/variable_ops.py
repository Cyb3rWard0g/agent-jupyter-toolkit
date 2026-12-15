"""
Central registry for variable operation code templates (variable ops) for multiple languages.

This module provides a registry system for storing language-specific code templates
that can be used to perform variable operations like listing, getting, and setting
variables in different kernel languages.
"""


class VariableOpsRegistry:
    """
    Registry for storing language-specific code templates for variable operations.

    Supports 'list', 'get', and 'set' operations across different programming languages.
    """

    def __init__(self) -> None:
        """Initialize an empty registry."""
        self.ops: dict[str, dict[str, str]] = {}

    def register(
        self,
        language: str,
        list_code: str,
        get_code: str,
        set_code: str,
        *,
        list_detailed_code: str | None = None,
    ) -> None:
        """
        Register code templates for a programming language.

        Args:
            language: The programming language identifier (e.g., "python", "r")
            list_code: Code template to list all variables
            get_code: Code template reading the name from inputs
            set_code: Code template reading the name and value from inputs
            list_detailed_code: Optional code template to list variables with metadata
        """
        ops = {
            "list": list_code,
            "get": get_code,
            "set": set_code,
        }
        if list_detailed_code:
            ops["list_detailed"] = list_detailed_code
        self.ops[language] = ops

    def get(self, language: str, op: str) -> str:
        """
        Retrieve a code template for a specific language and operation.

        Args:
            language: The programming language identifier
            op: The operation type ("list", "get", or "set")

        Returns:
            The code template string

        Raises:
            ValueError: If the language or operation is not registered
        """
        if language not in self.ops or op not in self.ops[language]:
            raise ValueError(f"No code template for {op} in language {language}")
        return self.ops[language][op]


# Global registry instance with pre-registered Python operations
VARIABLE_OPS = VariableOpsRegistry()

_LIST = """
import sys
from types import ModuleType

items = [
    (name, value) for name, value in list(namespace.items())
    if not name.startswith("_")
    and name not in {"In", "Out", "get_ipython", "exit", "quit", "open"}
    and not isinstance(value, ModuleType)
    and not callable(value)
]
"""

VARIABLE_OPS.register(
    "python",
    list_code=_LIST + "result = [name for name, _ in items]",
    get_code="""
name = inputs["name"]
result = {"found": name in namespace, "value": namespace.get(name)}
""",
    set_code="""
namespace[inputs["name"]] = inputs["value"]
result = True
""",
    list_detailed_code=_LIST
    + """
result = [
    {"name": name, "type": [type(obj).__module__, type(obj).__qualname__],
     "size": sys.getsizeof(obj)}
    for name, obj in items
]
""",
)
