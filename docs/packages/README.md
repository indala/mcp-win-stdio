# External & Third-Party Packages Reference (`mcp-win-stdio`)

Agent reference index for every PyPI package, dev/build tool, and external CLI/system dependency used in `mcp-win-stdio` (v0.6.1, `requires-python = ">=3.11"`). Each `.md` file provides two-column reference tables (**Function Name / Variable** | **Attributes & Description**).

## 1. Third-Party Runtime PyPI Packages

| Package | Version, Scope & Purpose |
| :--- | :--- |
| [`mcp`](./mcp.md) | `>=2.0.0` (`dev >=2.3.0`; symbol snapshot: `2.3.0`)<br>Core Model Context Protocol (MCP) Python SDK for server creation, `@mcp.tool()` registration, transport security, and protocol types across all 12 workspace packages. |
| [`pyyaml`](./pyyaml.md) | `>=6.0.4`<br>YAML parsing and serialization for Hub configuration (`hub.yaml`) and registry profiles. |
| [`httpx`](./httpx.md) | `>=0.27.0,<1.0.0` *(snapshot: `0.29.0`)*<br>Async HTTP client with custom transport support for SSRF-safe CIMD document fetching in tunnel auth. |
| [`httpcore`](./httpcore.md) | `>=1.0.0,<2.0.0` *(snapshot: `1.0.9`)*<br>Low-level async connection pool and network backend used to pin resolved IPs during CIMD fetches. |
| [`PyJWT`](./pyjwt.md) | `>=2.8.0` *(snapshot: `2.15.1`)*<br>JWT decoding, header inspection, and JWK algorithm verification (`RS*`, `ES*`, `EdDSA`) for tunnel CIMD client authentication. |
| [`qrcode`](./qrcode.md) | `>=7.4.2` *(snapshot: `8.3.1`)*<br>Terminal QR code generator used by `mws` CLI to render tunnel/pairing URLs. |
| [`jsonschema`](./jsonschema.md) | `>=4.0.0`<br>JSON Schema Draft 2020-12 validation (`Draft202012Validator`) for workflow definitions and tool arguments. |
| [`starlette`](./starlette.md) | `>=0.27.0`<br>ASGI app routing, HTTP middleware (`BaseHTTPMiddleware`), request/response primitives, and background tasks for the HTTP Hub, Tunnel, and OAuth/Bearer auth. |
| [`uvicorn`](./uvicorn.md) | `>=0.23.0`<br>ASGI HTTP/HTTPS server running the Streamable HTTP MCP bridge and tunnel endpoints. |
| [`cryptography`](./cryptography.md) | `>=42.0.0` (root) / `>=3.3.0` (`ssh`)<br>Self-signed X.509 certificate & RSA private key generation for `mws tunnel` direct HTTPS mode and SSH key handling. |
| [`pydantic`](./pydantic.md) | Transitive via `mcp` *(snapshot: `2.14.4`)*<br>Imported directly (`Field`) for MCP tool parameter metadata in the root gateway and `terminal` server. |
| [`typing-extensions`](./typing-extensions.md) | `>=4.6.0` *(snapshot: `4.16.0`)*<br>Typing backports (`TypedDict`) used by `mcp-win-stdio-terminal` for sequential step schemas. |
| [`pandas`](./pandas.md) | `>=2.0.0`<br>Tabular DataFrame queries, Excel/CSV I/O, data profiling, cleaning, and SQL-backed transformations. |
| [`openpyxl`](./openpyxl.md) | `>=3.1.0`<br>Excel `.xlsx` workbook authoring, cell styling, conditional formatting, charts, Excel tables, and coordinate helpers. |
| [`rapidfuzz`](./rapidfuzz.md) | `>=3.0.0`<br>High-speed fuzzy string matching for Excel key reconciliation and Explorer typo-tolerant file search. |
| [`python-docx`](./python-docx.md) | `>=1.1.0`<br>Word `.docx` document creation, layout/margins, typography, images, tables, and XML namespace inspection. |
| [`lxml`](./lxml.md) | `>=5.0.0` *(snapshot: `6.2.1`)*<br>Fast XML/OOXML parser (`lxml.etree`) powering Word Engine v2 anchors, text mapping, validation, and run-preserving edits. |
| [`pywin32`](./pywin32.md) | `>=306` (Windows only)<br>Windows COM automation (`Excel.Application`, `Word.Application`), `pythoncom`, Credential Manager (`win32cred`), DPAPI encryption (`win32crypt`), and `pywintypes.com_error`. |
| [`pathspec`](./pathspec.md) | `>=0.12.0`<br>`.gitignore` gitwildmatch pattern matching for token-safe directory traversal in Explorer. |
| [`psycopg2-binary`](./psycopg2-binary.md) | `>=2.9.0`<br>PostgreSQL database adapter, dict cursors (`RealDictCursor`), and batch execution (`execute_batch`). |
| [`pymysql`](./pymysql.md) | `>=1.1.0`<br>Pure-Python MySQL / MariaDB client driver and `DictCursor` support. |
| [`sqlglot`](./sqlglot.md) | `>=30.38.0` *(snapshot: `30.40.0`)*<br>SQL parser, tokenizer, and AST inspector used by `mcp-win-stdio-db` for read-only/DML safety classification. |
| [`sqlalchemy`](./sqlalchemy.md) | `>=2.0.0`<br>SQL engine abstraction (`create_engine`, `text`) for Excel-to-DB streaming, upserting, and dataset reconciliation. |
| [`paramiko`](./paramiko.md) | `>=3.0.0`<br>Pure-Python SSHv2 connections, `~/.ssh/config` parsing (`SSHConfig`), interactive PTY channels, SFTP, and port forwarding. |
| [`networkx`](./networkx.md) | `>=3.2.1` (`arch`) / `>=3.0` (`rag`)<br>Link-graph trees in RAG and directed multigraph (`MultiDiGraph`) architecture modeling/tracing in Arch. |
| [`numpy`](./numpy.md) | `>=1.24.0`<br>Numerical arrays and vector computations for RAG hybrid search and Excel-DB streaming. |
| [`playwright`](./playwright.md) | `>=1.40.0`<br>Headless Chromium automation (`async_playwright`) for crawling JS-rendered documentation in RAG. |
| [`scikit-learn`](./scikit-learn.md) | Optional (`sklearn`)<br>Optional TF-IDF vectorization (`TfidfVectorizer`) and `cosine_similarity` scoring in RAG hybrid search. |

## 2. Development, Testing & Build Packages

| Package | Version, Scope & Purpose |
| :--- | :--- |
| [`pytest`](./pytest.md) | `>=8.0.0`<br>Test runner, fixtures, parametrization, exception assertions (`pytest.raises`), and skip markers. |
| [`pytest-asyncio`](./pytest-asyncio.md) | `>=0.23.0` (`uv.lock`)<br>Asyncio test execution support for `async def` tests (`@pytest.mark.asyncio`, event loop fixtures). |
| [`ruff`](./ruff.md) | `>=0.9.0`<br>Fast Python linter and formatter (`E`, `F`, `W`, `I` rules configured in root `pyproject.toml`). |
| [`build`](./build.md) | `>=1.2.0`<br>PEP 517 Python package builder (`python -m build`) producing `.whl` and `.tar.gz` distributions. |
| [`twine`](./twine.md) | `>=5.0.0`<br>PyPI distribution uploader and validator (`twine upload`, `twine check`). |
| [`hatchling`](./hatchling.md) | `>=1.25.0`<br>PEP 517 build backend used across the root package and all 11 `packages/mcp-win-stdio-*` wheels. |

## 3. External CLIs, Desktop Apps & Remote Tools

| External Package / Tool | Prerequisite & Purpose |
| :--- | :--- |
| [`git (Git CLI)`](./git.md) | `winget install --id Git.Git -e`<br>Local Git CLI used for repository inspection, diffs, commits, branching, stashing, worktrees, blame, and repo status. |
| [`gh (GitHub CLI)`](./gh.md) | `winget install --id GitHub.cli -e`<br>Official GitHub CLI used for PRs, issues, CI workflow runs, releases, gists, code search, and GitHub API requests. |
| [`cloudflared (Cloudflare Tunnel CLI)`](./cloudflared.md) | `winget install --id Cloudflare.cloudflared` (or `brew install cloudflared`)<br>Default HTTPS tunnel provider for `mws tunnel`, exposing the local Streamable HTTP MCP endpoint over `*.trycloudflare.com`. |
| [`ngrok`](./ngrok.md) | `winget install --id Ngrok.Ngrok` (or `brew install ngrok/ngrok/ngrok`)<br>Alternative HTTPS tunnel provider (`--provider ngrok`) with optional custom `--domain` support. |
| [`Node.js & TypeScript (`node`, `tsc`, `npx`)`](./nodejs-tsc.md) | `winget install --id OpenJS.NodeJS -e` / `npm install -D typescript`<br>Runs background `tsc --watch` compiler diagnostics (resolved via local `node_modules/.bin/tsc`, global `tsc`, or `npx tsc`) and Node-based child MCP servers. |
| [`Shell Runtimes (`powershell`, `pwsh`, `cmd`, `bash`, `wsl`)`](./shells.md) | Built-in OS shells / optional installs<br>Local shell runtimes resolved by `mcp-win-stdio-terminal` for session-isolated command execution and sequential steps. |
| [`PostgreSQL CLI (`pg_dump`, `psql`)`](./postgresql-cli.md) | PostgreSQL bin utilities on `PATH`<br>Optional native PostgreSQL dump/restore tools invoked by `dump_database` and `restore_database` (with SQL fallback when absent). |
| [`MySQL CLI (`mysqldump`, `mysql`)`](./mysql-cli.md) | MySQL / MariaDB client utilities on `PATH`<br>Optional native MySQL/MariaDB dump/restore utilities invoked by `dump_database` and `restore_database`. |
| [`Package & System Runners (`uv`, `pip`, `winget`, `brew`, `openssl`, `taskkill`)`](./package-managers.md) | OS / Python toolchain binaries<br>Package installation, self-updates, OS tool installation, and Windows process management. |
| [`Remote SSH Host Tools (`systemctl`, `docker`, `pm2`, `journalctl`, package managers)`](./ssh-remote-tools.md) | Installed on target Linux/Unix/Windows remote SSH hosts<br>Remote system, container, service, log, and package inspection commands executed over Paramiko SSH channels. |

## 4. Legacy / Removed Entries

Retained for link stability; no longer declared in `pyproject.toml` or imported by the codebase.

| Package | Status |
| :--- | :--- |
| [`tomli`](./tomli.md) | Superseded by standard library `tomllib` now that `requires-python = ">=3.11"`. |
| [`beautifulsoup4`](./beautifulsoup4.md) | No longer declared in `packages/mcp-win-stdio-rag/pyproject.toml` or imported. |
