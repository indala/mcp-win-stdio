# `mcp-win-stdio` Packages Index (Agent Reference)

Master index of all **46** third-party PyPI packages, development/build tools, external CLIs/system dependencies, and legacy entries referenced across `mcp-win-stdio` (v0.6.1, `requires-python = ">=3.11"`). Click any package name to open its symbol-level reference (`Function Name / Variable` | `Attributes & Description`).

> Also see [`docs/packages/README.md`](./README.md) for category summaries and [`docs/README.md`](../README.md) for architecture & guide docs.

---

## 1. Master Index (All Packages & External Tools)

| Package | Category | Version / Prerequisite | Used By (`mcp-win-stdio`) | Key Symbols / Commands |
| :--- | :--- | :--- | :--- | :--- |
| [`mcp`](./mcp.md) | Runtime (PyPI) | `>=2.0.0` (`dev >=2.3.0`; snapshot `2.3.0`) | All 12 packages | `MCPServer`, `FastMCP`, `Context`, `TransportSecuritySettings`, `CallToolResult`, `Tool` |
| [`pyyaml`](./pyyaml.md) | Runtime (PyPI) | `>=6.0.4` | `mcp-win-stdio` (core) | `safe_load()`, `safe_dump()`, `YAMLError` |
| [`httpx`](./httpx.md) | Runtime (PyPI) | `>=0.27.0,<1.0.0` *(snapshot `0.29.0`)* | `core` (`tunnel_auth/cimd.py`) | `AsyncClient`, `AsyncBaseTransport`, `AsyncByteStream`, `Request`, `Response`, `Timeout` |
| [`httpcore`](./httpcore.md) | Runtime (PyPI) | `>=1.0.0,<2.0.0` *(snapshot `1.0.9`)* | `core` (`tunnel_auth/cimd.py`) | `AsyncConnectionPool`, `AnyIOBackend`, `AsyncNetworkBackend`, `URL`, `Request`, `Response` |
| [`PyJWT`](./pyjwt.md) | Runtime (PyPI) | `>=2.8.0` *(snapshot `2.15.1`)* | `core` (`tunnel_auth/cimd.py`) | `jwt.decode()`, `jwt.get_unverified_header()`, `RSAAlgorithm`, `ECAlgorithm`, `OKPAlgorithm` |
| [`qrcode`](./qrcode.md) | Runtime (PyPI) | `>=7.4.2` *(snapshot `8.3.1`)* | `core` (`cli.py`) | `QRCode`, `constants.ERROR_CORRECT_M` |
| [`jsonschema`](./jsonschema.md) | Runtime (PyPI) | `>=4.0.0` | `core` (`workflows.py`) | `Draft202012Validator`, `validate()`, `ValidationError` |
| [`starlette`](./starlette.md) | Runtime (PyPI) | `>=0.27.0` | `core` (`hub`, `tunnel`, `tunnel_auth`) | `Starlette`, `Request`, `JSONResponse`, `HTMLResponse`, `RedirectResponse`, `BaseHTTPMiddleware`, `Route`, `BackgroundTask` |
| [`uvicorn`](./uvicorn.md) | Runtime (PyPI) | `>=0.23.0` | `core` (`cli.py`, `tunnel`) | `uvicorn.run()`, `Config`, `Server` |
| [`cryptography`](./cryptography.md) | Runtime (PyPI) | `>=42.0.0` (root) / `>=3.3.0` (`ssh`) | `core`, `ssh` | `x509.CertificateBuilder`, `rsa.generate_private_key()`, `hashes`, `serialization`, `NameOID` |
| [`pydantic`](./pydantic.md) | Transitive (PyPI) | Via `mcp` *(snapshot `2.14.4`)* | `core` (`server.py`), `terminal` | `Field` |
| [`typing-extensions`](./typing-extensions.md) | Runtime (PyPI) | `>=4.6.0` *(snapshot `4.16.0`)* | `terminal` | `TypedDict` |
| [`pandas`](./pandas.md) | Runtime (PyPI) | `>=2.0.0` | `excel`, `excel-db` | `DataFrame`, `Series`, `read_excel()`, `read_csv()`, `merge()`, `concat()` |
| [`openpyxl`](./openpyxl.md) | Runtime (PyPI) | `>=3.1.0` | `excel`, `excel-db` | `Workbook`, `load_workbook()`, `styles`, `chart`, `formatting.rule`, `Table` |
| [`rapidfuzz`](./rapidfuzz.md) | Runtime (PyPI) | `>=3.0.0` | `excel`, `explorer` | `fuzz.ratio()`, `fuzz.WRatio()`, `process.extract()` |
| [`python-docx`](./python-docx.md) | Runtime (PyPI) | `>=1.1.0` | `word` | `Document()`, `Inches`, `Pt`, `RGBColor`, `WD_ORIENT`, `WD_ALIGN_PARAGRAPH`, `nsmap` |
| [`lxml`](./lxml.md) | Runtime (PyPI) | `>=5.0.0` *(snapshot `6.2.1`)* | `word` (`engine/`, `operations/`) | `etree.SubElement`, `etree.QName`, `etree.fromstring`, `etree.XMLSyntaxError`, `etree._Element` |
| [`pywin32`](./pywin32.md) | Runtime (PyPI) | `>=306` (Windows) | `core`, `excel`, `word` | `win32com.client.DispatchEx()`, `pythoncom.CoInitialize()`, `win32cred`, `win32crypt`, `pywintypes.com_error` |
| [`pathspec`](./pathspec.md) | Runtime (PyPI) | `>=0.12.0` | `explorer` | `PathSpec.from_lines()`, `GitIgnoreSpec` |
| [`psycopg2-binary`](./psycopg2-binary.md) | Runtime (PyPI) | `>=2.9.0` | `core`, `db` | `connect()`, `RealDictCursor`, `execute_batch()`, `extensions` |
| [`pymysql`](./pymysql.md) | Runtime (PyPI) | `>=1.1.0` | `core`, `db` | `connect()`, `DictCursor`, `Connection`, `Cursor` |
| [`sqlglot`](./sqlglot.md) | Runtime (PyPI) | `>=30.38.0` *(snapshot `30.40.0`)* | `db` | `sqlglot.parse_one()`, `sqlglot.tokenize()`, `exp.*`, `SqlglotError` |
| [`sqlalchemy`](./sqlalchemy.md) | Runtime (PyPI) | `>=2.0.0` | `excel-db` | `create_engine()`, `text()`, `Engine`, `Connection` |
| [`paramiko`](./paramiko.md) | Runtime (PyPI) | `>=3.0.0` | `core`, `ssh` | `SSHClient`, `AutoAddPolicy`, `SSHConfig`, `SFTPClient`, `Channel` |
| [`networkx`](./networkx.md) | Runtime (PyPI) | `>=3.2.1` (`arch`) / `>=3.0` (`rag`) | `arch`, `rag` | `MultiDiGraph`, `DiGraph`, `shortest_path()` |
| [`numpy`](./numpy.md) | Runtime (PyPI) | `>=1.24.0` | `excel-db`, `rag` | `ndarray`, `array()`, `dot()`, `linalg` |
| [`playwright`](./playwright.md) | Runtime (PyPI) | `>=1.40.0` | `core`, `rag` | `async_playwright()`, `Browser`, `BrowserContext`, `Page`, `Locator` |
| [`scikit-learn`](./scikit-learn.md) | Optional (PyPI) | Optional (`sklearn`) | `rag` | `TfidfVectorizer`, `cosine_similarity()` |
| [`tomli`](./tomli.md) | Legacy (Removed) | Superseded by stdlib `tomllib` (`py>=3.11`) | None | `load()`, `loads()`, `TOMLDecodeError` |
| [`beautifulsoup4`](./beautifulsoup4.md) | Legacy (Removed) | No longer declared or imported | None | `BeautifulSoup`, `Tag`, `NavigableString` |
| [`pytest`](./pytest.md) | Dev / Test (PyPI) | `>=8.0.0` | `tests/` | `pytest.fixture`, `pytest.raises()`, `pytest.mark`, `pytest.skip()` |
| [`pytest-asyncio`](./pytest-asyncio.md) | Dev / Test (PyPI) | `>=0.23.0` | `uv.lock` | `@pytest.mark.asyncio`, `asyncio_mode` |
| [`ruff`](./ruff.md) | Dev / Lint (PyPI) | `>=0.9.0` | `pyproject.toml` | `ruff check`, `ruff format`, `[tool.ruff.lint]` |
| [`build`](./build.md) | Dev / Build (PyPI) | `>=1.2.0` | `pyproject.toml`, `uv.lock` | `python -m build`, `ProjectBuilder` |
| [`twine`](./twine.md) | Dev / Build (PyPI) | `>=5.0.0` | `pyproject.toml`, `uv.lock` | `twine upload`, `twine check` |
| [`hatchling`](./hatchling.md) | Build Backend | `>=1.25.0` | All `pyproject.toml` files | `hatchling.build`, `build_wheel()`, `build_sdist()` |
| [`git`](./git.md) | External CLI | `winget install Git.Git` | `git`, `explorer`, `core` | `git status`, `diff`, `log`, `commit`, `branch`, `worktree`, `GIT_TERMINAL_PROMPT` |
| [`gh`](./gh.md) | External CLI | `winget install GitHub.cli` | `git`, `core` | `gh pr`, `gh issue`, `gh run`, `gh api`, `gh auth`, `GH_PROMPT_DISABLED` |
| [`cloudflared`](./cloudflared.md) | External CLI | `winget install Cloudflare.cloudflared` | `core` (`tunnel.py`, `cli.py`) | `cloudflared tunnel --url`, `--version`, `api.trycloudflare.com` |
| [`ngrok`](./ngrok.md) | External CLI | `winget install Ngrok.Ngrok` | `core` (`tunnel.py`, `cli.py`) | `ngrok http`, `--domain`, `ngrok config add-authtoken` |
| [`Node.js & tsc`](./nodejs-tsc.md) | External CLI | `winget install OpenJS.NodeJS` | `tsc`, `core` (`process_pool.py`) | `node`, `tsc --watch --noEmit`, `npx tsc` |
| [`Shell Runtimes`](./shells.md) | External CLI | OS shells / optional installs | `terminal` | `powershell`, `pwsh`, `cmd`, `bash` (Git Bash), `wsl`, `sh`, `zsh` |
| [`PostgreSQL CLI`](./postgresql-cli.md) | External CLI | PostgreSQL on `PATH` | `db`, `core` (`cli.py`) | `pg_dump`, `psql`, `PGPASSWORD` |
| [`MySQL CLI`](./mysql-cli.md) | External CLI | MySQL/MariaDB on `PATH` | `db`, `core` (`cli.py`) | `mysqldump`, `mysql` |
| [`Package & System Runners`](./package-managers.md) | External CLI | OS / toolchain | `core` (`installer.py`, `external_updater.py`) | `uv`, `uvx`, `pip`, `winget`, `brew`, `taskkill`, `cmd.exe` |
| [`Remote SSH Tools`](./ssh-remote-tools.md) | Remote Host CLIs | Target SSH hosts | `ssh` | `systemctl`, `docker`, `pm2`, `journalctl`, `dpkg-query`/`rpm`/`apk`/`apt`/`npm`/`pip` |

---

## 2. Reverse Lookup: By `mcp-win-stdio` Workspace Package

| Workspace Package | External & Third-Party Dependencies Used |
| :--- | :--- |
| **`mcp-win-stdio`** *(core CLI, Hub, Tunnel)* | [`mcp`](./mcp.md), [`pyyaml`](./pyyaml.md), [`httpx`](./httpx.md), [`httpcore`](./httpcore.md), [`PyJWT`](./pyjwt.md), [`qrcode`](./qrcode.md), [`jsonschema`](./jsonschema.md), [`starlette`](./starlette.md), [`uvicorn`](./uvicorn.md), [`cryptography`](./cryptography.md), [`pydantic`](./pydantic.md), [`pywin32`](./pywin32.md), [`psycopg2-binary`](./psycopg2-binary.md), [`pymysql`](./pymysql.md), [`paramiko`](./paramiko.md), [`playwright`](./playwright.md), [`cloudflared`](./cloudflared.md), [`ngrok`](./ngrok.md), [`git`](./git.md), [`gh`](./gh.md), [`Package & System Runners`](./package-managers.md) |
| **`mcp-win-stdio-arch`** | [`mcp`](./mcp.md), [`networkx`](./networkx.md) |
| **`mcp-win-stdio-db`** | [`mcp`](./mcp.md), [`psycopg2-binary`](./psycopg2-binary.md), [`pymysql`](./pymysql.md), [`sqlglot`](./sqlglot.md), [`PostgreSQL CLI`](./postgresql-cli.md), [`MySQL CLI`](./mysql-cli.md) |
| **`mcp-win-stdio-excel`** | [`mcp`](./mcp.md), [`pandas`](./pandas.md), [`openpyxl`](./openpyxl.md), [`rapidfuzz`](./rapidfuzz.md), [`pywin32`](./pywin32.md) |
| **`mcp-win-stdio-excel-db`** | [`mcp`](./mcp.md), [`pandas`](./pandas.md), [`openpyxl`](./openpyxl.md), [`sqlalchemy`](./sqlalchemy.md), [`numpy`](./numpy.md) |
| **`mcp-win-stdio-explorer`** | [`mcp`](./mcp.md), [`pathspec`](./pathspec.md), [`rapidfuzz`](./rapidfuzz.md), [`git`](./git.md) |
| **`mcp-win-stdio-git`** | [`mcp`](./mcp.md), [`git`](./git.md), [`gh`](./gh.md) |
| **`mcp-win-stdio-rag`** | [`mcp`](./mcp.md), [`networkx`](./networkx.md), [`numpy`](./numpy.md), [`playwright`](./playwright.md), [`scikit-learn`](./scikit-learn.md) |
| **`mcp-win-stdio-ssh`** | [`mcp`](./mcp.md), [`paramiko`](./paramiko.md), [`cryptography`](./cryptography.md), [`Remote SSH Tools`](./ssh-remote-tools.md) |
| **`mcp-win-stdio-terminal`** | [`mcp`](./mcp.md), [`typing-extensions`](./typing-extensions.md), [`pydantic`](./pydantic.md), [`Shell Runtimes`](./shells.md) |
| **`mcp-win-stdio-tsc`** | [`mcp`](./mcp.md), [`Node.js & tsc`](./nodejs-tsc.md) |
| **`mcp-win-stdio-word`** | [`mcp`](./mcp.md), [`python-docx`](./python-docx.md), [`lxml`](./lxml.md), [`pywin32`](./pywin32.md) |
| **Root Dev / Test / Build (`tests/`, `pyproject.toml`)** | [`pytest`](./pytest.md), [`pytest-asyncio`](./pytest-asyncio.md), [`ruff`](./ruff.md), [`build`](./build.md), [`twine`](./twine.md), [`hatchling`](./hatchling.md) |
