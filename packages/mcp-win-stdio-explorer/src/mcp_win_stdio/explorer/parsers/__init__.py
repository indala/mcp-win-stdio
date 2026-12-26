"""Parser adapter interfaces and registry for AST-based symbol replacement."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import FrozenSet, List, Literal, Optional, Protocol

SymbolType = Literal[
    "any",
    "function",
    "class",
    "method",
    "variable",
    "property",
    "interface",
    "type_alias",
]

VALID_SYMBOL_TYPES: FrozenSet[str] = frozenset(
    {
        "any",
        "function",
        "class",
        "method",
        "variable",
        "property",
        "interface",
        "type_alias",
    }
)


@dataclass(frozen=True)
class SymbolMatch:
    """Exact source span for a discovered symbol declaration."""

    name: str
    symbol_type: str
    parent: Optional[str]
    start_offset: int
    end_offset: int
    start_line: int
    end_line: int
    indent: str
    has_decorators: bool
    language: str


class SymbolParserAdapter(Protocol):
    """Contract implemented by language-specific symbol parser adapters."""

    language: str
    extensions: FrozenSet[str]

    def find_symbols(
        self,
        source: str,
        file_path: Path,
        symbol_name: str,
        symbol_type: str = "any",
        parent: Optional[str] = None,
        include_decorators: bool = True,
    ) -> List[SymbolMatch]:
        """Return matching symbol declarations with exact source character offsets."""
        ...

    def validate_syntax(self, source: str, file_path: Path) -> Optional[str]:
        """Return an error message if ``source`` has invalid syntax, else None."""
        ...

    def format_replacement(
        self,
        new_code: str,
        target_indent: str,
        line_ending: str,
    ) -> str:
        """Apply conservative indentation & line-ending alignment to ``new_code``."""
        ...


def normalize_line_endings(text: str, line_ending: str) -> str:
    """Align line endings in ``text`` to ``line_ending`` without touching other chars."""
    if line_ending == "\r\n":
        return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    if line_ending == "\n":
        return text.replace("\r\n", "\n").replace("\r", "\n")
    return text


def get_adapters() -> List[SymbolParserAdapter]:
    """Return all registered symbol parser adapters."""
    from mcp_win_stdio.explorer.parsers.python_parser import PythonSymbolAdapter
    from mcp_win_stdio.explorer.parsers.typescript_parser import TypeScriptSymbolAdapter

    return [PythonSymbolAdapter(), TypeScriptSymbolAdapter()]


def get_parser_for_path(path: Path) -> Optional[SymbolParserAdapter]:
    """Return the parser adapter supporting ``path``'s extension, or None."""
    ext = path.suffix.lower()
    for adapter in get_adapters():
        if ext in adapter.extensions:
            return adapter
    return None
