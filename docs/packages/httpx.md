# `httpx` (>=0.27.0,<1.0.0; API snapshot inspected on `0.29.0`)

> Async HTTP client library with custom transport support used for SSRF-safe Client ID Metadata Document (CIMD) fetching in tunnel auth.

## Package Metadata

| Property | Details |
| :--- | :--- |
| **Category** | Third-Party Runtime |
| **Version Constraint** | `>=0.27.0,<1.0.0` (installed snapshot: `0.29.0`) |
| **Declared / Referenced In** | `pyproject.toml` (`mcp-win-stdio`) |
| **Repo Imports (1)** | `import httpx (src/mcp_win_stdio/core/tunnel_auth/cimd.py)` |

## Symbols Used Directly in `mcp-win-stdio`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `httpx.AsyncBaseTransport` | `class` · Init: `()`<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpx.AsyncByteStream` | `class` · Init: `()`<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpx.AsyncClient` | `class` · Init: `(*, auth: 'AuthTypes \| None' = None, params: 'QueryParamTypes \| None' = None, headers: 'HeaderTypes \| None' = None, cookies: 'CookieTypes \| None' = None, verify: 'ssl.SSLContext \| str \| bool' = True, cert: 'Cert...`<br>An asynchronous HTTP client, with connection pooling, HTTP/2, redirects,<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpx.HTTPError` | `class` · Init: `(message: 'str') -> 'None'`<br>Base class for `RequestError` and `HTTPStatusError`.<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpx.Headers` | `class` · Init: `(headers: 'HeaderTypes \| None' = None, encoding: 'str \| None' = None) -> 'None'`<br>HTTP headers, as a case-insensitive multi-dict.<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpx.Request` | `class` · Init: `(method: 'str', url: 'URL \| str', *, params: 'QueryParamTypes \| None' = None, headers: 'HeaderTypes \| None' = None, cookies: 'CookieTypes \| None' = None, content: 'RequestContent \| None' = None, data: 'RequestDat...`<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpx.Response` | `class` · Init: `(status_code: 'int', *, headers: 'HeaderTypes \| None' = None, content: 'ResponseContent \| None' = None, text: 'str \| None' = None, html: 'str \| None' = None, json: 'typing.Any' = None, stream: 'SyncByteStream \| A...`<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpx.Timeout` | `class` · Init: `(timeout: 'TimeoutTypes \| UnsetType' = <httpx._config.UnsetType object at 0x000001C57BAB3620>, *, connect: 'None \| float \| UnsetType' = <httpx._config.UnsetType object at 0x000001C57BAB3620>, read: 'None \| float \...`<br>Timeout configuration.<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |
| `httpx.TimeoutException` | `class` · Init: `(message: 'str', *, request: 'Request \| None' = None) -> 'None'`<br>The base class for timeout errors.<br>**Used in:** `src/mcp_win_stdio/core/tunnel_auth/cimd.py` |

## Key Public Functions, Classes & Variables

### `httpx`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| **`class AsyncBaseTransport`** | `class` · Init: `()` |
| **`class AsyncByteStream`** | `class` · Init: `()` |
| **`class AsyncClient`** | `class` · Init: `(*, auth: 'AuthTypes \| None' = None, params: 'QueryParamTypes \| None' = None, headers: 'HeaderTypes \| None' = None, cookies: 'CookieTypes \| None' = None, verify: 'ssl.SSLContext \| str \| bool' = True, cert: 'Cert...`<br>An asynchronous HTTP client, with connection pooling, HTTP/2, redirects, |
| **`class Client`** | `class` · Init: `(*, auth: 'AuthTypes \| None' = None, params: 'QueryParamTypes \| None' = None, headers: 'HeaderTypes \| None' = None, cookies: 'CookieTypes \| None' = None, verify: 'ssl.SSLContext \| str \| bool' = True, cert: 'Cert...`<br>An HTTP client, with connection pooling, HTTP/2, redirects, cookie persistence, etc. |
| **`class ConnectError`** | `class` · Init: `(message: 'str', *, request: 'Request \| None' = None) -> 'None'`<br>Failed to establish a connection. |
| **`class ConnectTimeout`** | `class` · Init: `(message: 'str', *, request: 'Request \| None' = None) -> 'None'`<br>Timed out while connecting to the host. |
| **`class HTTPError`** | `class` · Init: `(message: 'str') -> 'None'`<br>Base class for `RequestError` and `HTTPStatusError`. |
| **`class Headers`** | `class` · Init: `(headers: 'HeaderTypes \| None' = None, encoding: 'str \| None' = None) -> 'None'`<br>HTTP headers, as a case-insensitive multi-dict. |
| **`class Limits`** | `class` · Init: `(*, max_connections: 'int \| None' = None, max_keepalive_connections: 'int \| None' = None, keepalive_expiry: 'float \| None' = 5.0) -> 'None'`<br>Configuration for limits to various client behaviors. |
| **`class ReadTimeout`** | `class` · Init: `(message: 'str', *, request: 'Request \| None' = None) -> 'None'`<br>Timed out while receiving data from the host. |
| **`class Request`** | `class` · Init: `(method: 'str', url: 'URL \| str', *, params: 'QueryParamTypes \| None' = None, headers: 'HeaderTypes \| None' = None, cookies: 'CookieTypes \| None' = None, content: 'RequestContent \| None' = None, data: 'RequestDat...` |
| **`class RequestError`** | `class` · Init: `(message: 'str', *, request: 'Request \| None' = None) -> 'None'`<br>Base class for all exceptions that may occur when issuing a `.request()`. |
| **`class Response`** | `class` · Init: `(status_code: 'int', *, headers: 'HeaderTypes \| None' = None, content: 'ResponseContent \| None' = None, text: 'str \| None' = None, html: 'str \| None' = None, json: 'typing.Any' = None, stream: 'SyncByteStream \| A...` |
| **`class Timeout`** | `class` · Init: `(timeout: 'TimeoutTypes \| UnsetType' = <httpx._config.UnsetType object at 0x000001C57BAB3620>, *, connect: 'None \| float \| UnsetType' = <httpx._config.UnsetType object at 0x000001C57BAB3620>, read: 'None \| float \...`<br>Timeout configuration. |
| **`class TimeoutException`** | `class` · Init: `(message: 'str', *, request: 'Request \| None' = None) -> 'None'`<br>The base class for timeout errors. |
| **`class TransportError`** | `class` · Init: `(message: 'str', *, request: 'Request \| None' = None) -> 'None'`<br>Base class for all exceptions that occur at the level of the Transport API. |
| **`class URL`** | `class` · Init: `(url: 'URL \| str' = '', **kwargs: 'typing.Any') -> 'None'`<br>url = httpx.URL("HTTPS://jo%40email.com:a%20secret@müller.de:1234/pa%20th?search=ab#anchorlink") |
