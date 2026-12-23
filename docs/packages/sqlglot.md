# `sqlglot` (>=30.38.0; API snapshot inspected on `30.40.0`)

> SQL parser, tokenizer, and AST inspector used by `mcp-win-stdio-db` for read-only/DML safety classification and query validation.

## Package Metadata

| Property | Details |
| :--- | :--- |
| **Category** | Third-Party Runtime |
| **Version Constraint** | `>=30.38.0` (installed snapshot: `30.40.0`) |
| **Declared / Referenced In** | `packages/mcp-win-stdio-db/pyproject.toml` |
| **Repo Imports (3)** | `import sqlglot (packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py)`; `from sqlglot import exp (packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py)`; `from sqlglot.errors import SqlglotError (packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py)` |

## Symbols Used Directly in `mcp-win-stdio`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `sqlglot.parse_one` | `function` · Params: `(sql: 'str', read: 'DialectType' = None, dialect: 'DialectType' = None, into: 'exp.IntoType \| None' = None, **opts: 'Unpack[ParserNoDialectArgs]') -> 'Expr'`<br>Parses the given SQL string and returns a syntax tree.<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.tokenize` | `function` · Params: `(sql: 'str', read: 'DialectType' = None, dialect: 'DialectType' = None) -> 'list[Token]'`<br>Tokenizes the given SQL string.<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.ErrorLevel.RAISE` | `variable` · Type: `ErrorLevel`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.errors.SqlglotError` | `class`<br>Common base class for all non-exit exceptions.<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.CTE` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.Column` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.Delete` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.EQ` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.Expression` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.Identifier` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.Insert` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.Join` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.Merge` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.Star` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.Table` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.TableAlias` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.TruncateTable` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.Update` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |
| `sqlglot.exp.Where` | `class` · Init: `(**args: 'object') -> 'None'`<br>**Used in:** `packages/mcp-win-stdio-db/src/mcp_win_stdio/db/server.py` |

## Key Public Functions, Classes & Variables

### `sqlglot`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `parse()` | `function` · Params: `(sql: 'str', read: 'DialectType' = None, dialect: 'DialectType' = None, **opts: 'Unpack[ParserNoDialectArgs]') -> 'list[Expr \| None]'`<br>Parses the given SQL string into a collection of syntax trees, one per parsed SQL statement. |
| `parse_one()` | `function` · Params: `(sql: 'str', read: 'DialectType' = None, dialect: 'DialectType' = None, into: 'exp.IntoType \| None' = None, **opts: 'Unpack[ParserNoDialectArgs]') -> 'Expr'`<br>Parses the given SQL string and returns a syntax tree. |
| `tokenize()` | `function` · Params: `(sql: 'str', read: 'DialectType' = None, dialect: 'DialectType' = None) -> 'list[Token]'`<br>Tokenizes the given SQL string. |
| `transpile()` | `function` · Params: `(sql: 'str', read: 'DialectType' = None, write: 'DialectType' = None, identity: 'bool' = True, error_level: 'ErrorLevel \| None' = None, **opts: 'Unpack[GeneratorArgs]') -> 'list[str]'`<br>Parses the given SQL string in accordance with the source dialect and returns a list of SQL strings transformed |
| **`class ErrorLevel`** | `class` · Init: `(*values)`<br>This is used for creating Enum classes where `auto()` is the string form |

### `sqlglot.errors`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| **`class SqlglotError`** | `class`<br>Common base class for all non-exit exceptions. |
| **`class ParseError`** | `class` · Init: `(message: 'str', errors: 'list[dict[str, t.Any]] \| None' = None)`<br>Common base class for all non-exit exceptions. |
| **`class TokenError`** | `class` · Init: `(message: 'str', start: 'int \| None' = None, end: 'int \| None' = None)`<br>Error raised when tokenizing fails. |
