# `pydantic` (Transitive via `mcp`; API snapshot inspected on `2.14.4`)

> Data validation and schema annotation library (`Field`) imported directly for MCP tool parameter metadata in the root gateway and terminal server.

## Package Metadata

| Property | Details |
| :--- | :--- |
| **Category** | Third-Party Runtime (Transitive) |
| **Version Constraint** | `Transitive via `mcp`` (installed snapshot: `2.14.4`) |
| **Declared / Referenced In** | Transitive dependency of `mcp` |
| **Repo Imports (2)** | `from pydantic import Field (src/mcp_win_stdio/server/server.py)`; `from pydantic import Field (packages/mcp-win-stdio-terminal/src/mcp_win_stdio/terminal/server.py)` |

## Symbols Used Directly in `mcp-win-stdio`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `pydantic.Field` | `function` · Params: `(default: 'Any' = PydanticUndefined, *, default_factory: 'Callable[[], Any] \| Callable[[dict[str, Any]], Any] \| None' = PydanticUndefined, alias: 'str \| None' = PydanticUndefined, alias_priority: 'int \| None' = Py...`<br>!!! abstract "Usage Documentation"<br>**Used in:** `src/mcp_win_stdio/server/server.py`, `packages/mcp-win-stdio-terminal/src/mcp_win_stdio/terminal/server.py` |

## Key Public Functions, Classes & Variables

### `pydantic`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| **`class BaseModel`** | `class` · Init: `(**data: 'Any') -> 'None'`<br>!!! abstract "Usage Documentation" |
| `Field()` | `function` · Params: `(default: 'Any' = PydanticUndefined, *, default_factory: 'Callable[[], Any] \| Callable[[dict[str, Any]], Any] \| None' = PydanticUndefined, alias: 'str \| None' = PydanticUndefined, alias_priority: 'int \| None' = Py...`<br>!!! abstract "Usage Documentation" |
| **`class ConfigDict`** | `class`<br>A TypedDict for configuring Pydantic behaviour. |
| **`class ValidationError`** | `class` · Init: `(title, line_errors, input_type='python', hide_input=False)` |
