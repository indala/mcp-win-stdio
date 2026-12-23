# `httpcore` (>=1.0.0,<2.0.0; API snapshot inspected on `1.0.9`)

> Low-level async HTTP connection pool and network backend used to pin resolved IPs against DNS rebinding/SSRF during CIMD fetches.

## Package Metadata

| Property | Details |
| :--- | :--- |
| **Category** | Third-Party Runtime |
| **Version Constraint** | `>=1.0.0,<2.0.0` (installed snapshot: `1.0.9`) |
| **Declared / Referenced In** | `pyproject.toml` (`mcp-win-stdio`) |
| **Repo Imports (1)** | `import httpcore (src/mcp_win_stdio/core/tunnel_auth/cimd.py)` |

## Symbols Used Directly in `mcp-win-stdio`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `httpcore.AnyIOBackend` | `class` · Init: `()`<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpcore.AsyncConnectionPool` | `class` · Init: `(ssl_context: 'ssl.SSLContext \| None' = None, proxy: 'Proxy \| None' = None, max_connections: 'int \| None' = 10, max_keepalive_connections: 'int \| None' = None, keepalive_expiry: 'float \| None' = None, http1: 'boo...`<br>A connection pool for making HTTP requests.<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpcore.AsyncNetworkBackend` | `class` · Init: `()`<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpcore.AsyncNetworkStream` | `class` · Init: `()`<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpcore.NetworkError` | `class`<br>Common base class for all non-exit exceptions.<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpcore.ProtocolError` | `class`<br>Common base class for all non-exit exceptions.<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpcore.ProxyError` | `class`<br>Common base class for all non-exit exceptions.<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpcore.Request` | `class` · Init: `(method: 'bytes \| str', url: 'URL \| bytes \| str', *, headers: 'HeaderTypes' = None, content: 'bytes \| typing.Iterable[bytes] \| typing.AsyncIterable[bytes] \| None' = None, extensions: 'Extensions \| None' = None)...`<br>An HTTP request.<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpcore.Response` | `class` · Init: `(status: 'int', *, headers: 'HeaderTypes' = None, content: 'bytes \| typing.Iterable[bytes] \| typing.AsyncIterable[bytes] \| None' = None, extensions: 'Extensions \| None' = None) -> 'None'`<br>An HTTP response.<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpcore.TimeoutException` | `class`<br>Common base class for all non-exit exceptions.<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpcore.URL` | `class` · Init: `(url: 'bytes \| str' = '', *, scheme: 'bytes \| str' = b'', host: 'bytes \| str' = b'', port: 'int \| None' = None, target: 'bytes \| str' = b'') -> 'None'`<br>Represents the URL against which an HTTP request may be made.<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |

## Key Public Functions, Classes & Variables

### `httpcore`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| **`class AnyIOBackend`** | `class` · Init: `()` |
| **`class AsyncConnectionPool`** | `class` · Init: `(ssl_context: 'ssl.SSLContext \| None' = None, proxy: 'Proxy \| None' = None, max_connections: 'int \| None' = 10, max_keepalive_connections: 'int \| None' = None, keepalive_expiry: 'float \| None' = None, http1: 'boo...`<br>A connection pool for making HTTP requests. |
| **`class AsyncNetworkBackend`** | `class` · Init: `()` |
| **`class AsyncNetworkStream`** | `class` · Init: `()` |
| **`class ConnectError`** | `class`<br>Common base class for all non-exit exceptions. |
| **`class ConnectTimeout`** | `class`<br>Common base class for all non-exit exceptions. |
| **`class NetworkError`** | `class`<br>Common base class for all non-exit exceptions. |
| **`class ProtocolError`** | `class`<br>Common base class for all non-exit exceptions. |
| **`class ProxyError`** | `class`<br>Common base class for all non-exit exceptions. |
| **`class ReadTimeout`** | `class`<br>Common base class for all non-exit exceptions. |
| **`class Request`** | `class` · Init: `(method: 'bytes \| str', url: 'URL \| bytes \| str', *, headers: 'HeaderTypes' = None, content: 'bytes \| typing.Iterable[bytes] \| typing.AsyncIterable[bytes] \| None' = None, extensions: 'Extensions \| None' = None)...`<br>An HTTP request. |
| **`class Response`** | `class` · Init: `(status: 'int', *, headers: 'HeaderTypes' = None, content: 'bytes \| typing.Iterable[bytes] \| typing.AsyncIterable[bytes] \| None' = None, extensions: 'Extensions \| None' = None) -> 'None'`<br>An HTTP response. |
| **`class TimeoutException`** | `class`<br>Common base class for all non-exit exceptions. |
| **`class URL`** | `class` · Init: `(url: 'bytes \| str' = '', *, scheme: 'bytes \| str' = b'', host: 'bytes \| str' = b'', port: 'int \| None' = None, target: 'bytes \| str' = b'') -> 'None'`<br>Represents the URL against which an HTTP request may be made. |
