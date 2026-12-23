# `typing-extensions` (>=4.6.0; API snapshot inspected on `4.16.0`)

> Typing backports and extensions (`TypedDict`) used by `mcp-win-stdio-terminal` for structured sequential step schemas.

## Package Metadata

| Property | Details |
| :--- | :--- |
| **Category** | Third-Party Runtime |
| **Version Constraint** | `>=4.6.0` (installed snapshot: `4.16.0`) |
| **Declared / Referenced In** | `packages/mcp-win-stdio-terminal/pyproject.toml` |
| **Repo Imports (1)** | `from typing_extensions import TypedDict (packages/mcp-win-stdio-terminal/src/mcp_win_stdio/terminal/server.py)` |

## Symbols Used Directly in `mcp-win-stdio`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `typing_extensions.TypedDict` | `function` · Params: `(typename, fields=sentinel, /, *, total=True, closed=None, extra_items=NoExtraItems, **kwargs)`<br>A simple typed namespace. At runtime it is equivalent to a plain dict.<br>**Used in:** `packages/mcp-win-stdio-terminal/src/mcp_win_stdio/terminal/server.py` |

## Key Public Functions, Classes & Variables

### `typing_extensions`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `TypedDict()` | `function` · Params: `(typename, fields=sentinel, /, *, total=True, closed=None, extra_items=NoExtraItems, **kwargs)`<br>A simple typed namespace. At runtime it is equivalent to a plain dict. |
| `NotRequired()` | `function` · Params: `(*args, **kwds)`<br>Special typing construct to mark a TypedDict key as potentially missing. |
| `Required()` | `function` · Params: `(*args, **kwds)`<br>Special typing construct to mark a TypedDict key as required. |
| `Literal()` | `function` · Params: `(*args, **kwds)`<br>Special typing form to define literal types (a.k.a. value types). |
| `Annotated()` | `function` · Params: `(*args, **kwds)`<br>Add context-specific metadata to a type. |
