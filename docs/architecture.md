# MWS Architecture: Current-State Guide

This document describes the architecture of `mcp-win-stdio` (MWS) as implemented
in this repository. It covers the gateway, built-in and foreign MCP servers,
request execution, session context, permissions, tunnels, workflows, and
engineering support features. It is an architecture guide, not a substitute for
the live MCP schemas: installed packages and optional integrations can change
which child servers and tools are available.

For the complete child-tool catalog and per-tool descriptions, see
[tools-reference.md](tools-reference.md). For security controls and explicit
guarantees and limitations, see
[security-architecture.md](security-architecture.md). For remote access
configuration, see [tunnel-and-remote-access.md](tunnel-and-remote-access.md).

## 1. System at a glance

MWS separates **client-facing gateway orchestration** from **child-server
capability execution**. An MCP client connects to one MWS gateway. The gateway
discovers capabilities, exposes a compact set of meta-tools, and starts the
selected built-in or configured foreign MCP server only when needed. Each child
server remains an independent MCP process and package.

```mermaid
flowchart TD
    Client[MCP client / IDE / agent] -->|local stdio| Gateway[mws gateway]
    WebClient[Remote web MCP client] -->|Streamable HTTP tunnel| Bridge[Tunnel bridge]
    Bridge --> Gateway
    Gateway --> Discovery[Server discovery and tool catalog]
    Gateway --> Policy[Permission mode and tool scope]
    Gateway --> Context[Transport-session context]
    Policy --> Router[Tool/resource/prompt router]
    Context --> Router
    Router --> Pool[Lazy child-process pool]
    Pool --> Builtins[Built-in MCP packages]
    Pool --> Foreign[Configured foreign MCP processes]
    Builtins --> Caps[Terminal, Git, DB, Office, SSH, code, docs, architecture]
    Foreign --> ThirdParty[User-configured stdio MCP servers]
    Gateway --> Engineering[Planning and evidence reports]
    Gateway --> Workflows[Saved workflows and bounded parallel execution]
    Gateway --> Artifacts[Artifact reader]
```

The gateway is an orchestration and policy boundary, **not** a kernel sandbox.
When write-capable tools are enabled, child processes and local tools operate
with the host user's operating-system privileges. The gateway's permission and
scope controls constrain which MCP operations are exposed; they do not
virtualize or remove the underlying OS permissions.

### Main architectural properties

- **One client connection, many servers:** clients use the MWS gateway instead
  of configuring every child server independently.
- **On-demand discovery and startup:** schemas can be searched and inspected
  without loading every child schema into the model context; selected child
  servers are started on first use and pooled.
- **Independent packages and processes:** each built-in child server is
  separately packaged and can be launched directly as well as through MWS.
- **Session-scoped context:** active workspace aliases, database connections,
  SSH hosts, workbooks, and terminal context are associated with a transport
  session rather than shared through child-server globals.
- **Local-first transport:** `mws server` normally uses stdio and opens no
  network listener. Remote access is an explicit tunnel mode.
- **Explicit operational limits:** permission modes, tool scope filters,
  timeouts/concurrency controls, output shaping, and session separation
  constrain gateway behavior.

## 2. Repository and runtime boundaries

The core distribution is `mcp-win-stdio`; it contains the `mws` command,
gateway, discovery/catalog logic, process supervision, context, workflow
support, planning/reporting, and tunnel bridge. The `packages/` directory
contains independently distributable built-in MCP servers. The server
implementations live under each package's `src/mcp_win_stdio/<server>/`
directory; package CLIs and module entry points are separate from the gateway
server.

```mermaid
flowchart TD
    Client["MCP client"] --> Gateway["mws server<br/>Core gateway"]

    subgraph GatewayRuntime["Gateway runtime"]
        Gateway --> Discovery["Discovery, catalog & schemas"]
        Gateway --> Policy["Permissions, scope & context"]
        Gateway --> Router["Routing & child supervision"]
        Gateway --> Features["Workflows & engineering reports"]
        Gateway --> Tunnel["Optional Streamable HTTP bridge"]
    end

    Router --> Pool["Lazy child-process pool"]
    Pool --> Builtins["Built-in package processes"]
    Pool --> Foreign["Foreign stdio processes"]
```

This separation matters operationally:

1. A package being present in source control does not by itself mean it is
   installed in an environment or visible in a particular gateway process.
2. The gateway inventory is dynamic: discovery reflects installed packages,
   enabled foreign servers, and current scope restrictions.
3. The child-tool count is separate from the gateway meta-tool count.
4. A child package can be run standalone with `mws run <server>`; normal client
   operation goes through `mws server`.

The core package supports Python 3.11 or newer. Windows 10/11 is the primary
target; some features and packages have their own external dependencies or
platform support. Optional dependencies include Office applications for COM
automation, Git and GitHub CLI, OpenSSH, Node.js/TypeScript compiler, and a
tunnel provider binary. Refer to package documentation for feature-specific
requirements.

## 3. Entrypoints and operating modes

The Python module entry point `python -m mcp_win_stdio` calls the core CLI.
Installed users generally invoke `mws`.

| Mode | Purpose |
|---|---|
| `mws server` | Start the client-facing dynamic MCP gateway over local stdio. |
| `mws list` | Discover installed built-in and configured plugin servers. |
| `mws run <server>` | Start one child MCP server directly, outside gateway routing. |
| `mws guide [client]` | Print client-specific connection/configuration guidance without writing client config. |
| `mws mcp ...` | View, add, edit, enable, disable, or remove foreign stdio MCP definitions. |
| `mws tunnel ...` | Start a remote-access bridge and configure its authentication/MFA behavior. |

The primary connection for desktop MCP hosts is `mws server`. Foreign MCP
configuration is separate from the built-in package inventory. Custom Python
MCP scripts may be placed in the user plugins directory and discovered as
servers.

## 4. Gateway API: the 18 meta-tools

The gateway exposes a small, stable set of operations rather than advertising
all child tools at startup. The following is the 18-tool gateway surface
documented by the repository. Child-server tools are separate and are normally
invoked through `call_tool`.

| Gateway tool | Role |
|---|---|
| `list_servers` | List discovered servers; optionally include their tools for a selected inventory. |
| `search_tools` | Find tools by query and optional server constraint without loading every schema into context. |
| `describe_tool` | Retrieve the full schema/description of a selected child tool. |
| `call_tool` | Route one explicit server/tool invocation through gateway controls. |
| `parallel_execute` | Execute a bounded set of child calls, including dependency-linked work, through the gateway. |
| `manage_context` | Set, inspect, or clear supported session context such as active DB connection, SSH host, workspace, or workbook. |
| `read_artifact` | Read a generated or registered artifact through the gateway's artifact interface. |
| `plan_engineering_task` | Convert an engineering objective into a staged, capability-aware plan; planning only. |
| `create_engineering_report` | Validate supplied evidence/findings/test results and write paired Markdown and JSON report artifacts. |
| `list_workflows` | List reusable saved workflow definitions. |
| `save_workflow` | Validate and persist a reusable workflow definition. |
| `run_workflow` | Execute a saved workflow through normal gateway routing and policy checks. |
| `delete_workflow` | Remove a saved workflow definition. |
| `list_server_resources` | List resources exposed by a selected MCP server. |
| `read_server_resource` | Read a resource exposed by a selected MCP server. |
| `list_server_resource_templates` | List resource templates exposed by a selected MCP server. |
| `list_server_prompts` | List prompts exposed by a selected MCP server. |
| `get_server_prompt` | Retrieve a prompt exposed by a selected MCP server. |

The gateway functions are complementary: discovery selects a capability,
description supplies its schema, and execution invokes it. Resource and prompt
operations are capability proxies, not alternate ways to execute a tool.

## 5. Discovery and tool-catalog lifecycle

Discovery separates **what is installed/configured** from **what the client
needs to see now**:

1. The gateway discovers built-in servers and configured custom/foreign MCP
   servers.
2. Server names are canonicalized and checked against collisions. Built-in,
   plugin, and foreign entries are not allowed to silently shadow one another.
3. The catalog obtains tool metadata and supports server listing, text search,
   and detailed schema lookup.
4. Tool schemas are loaded on demand, avoiding a large initial model context.
5. Scope filters and permission mode can constrain the exposed inventory.
6. On a call, the process pool starts or reuses the requested child process.

The catalog is an index and routing aid, not the security authority. An
operation still passes through execution-time permission, scope, context, and
process checks. Child tool schemas may change with package versions; clients
should inspect the live schema rather than assume a tool signature from a
static list.

The `docs/tools-reference.md` inventory records the repository's built-in
package catalog and tool families. Its package counts are a snapshot of the
documented release and do not include foreign servers or imply that all
packages are installed in every deployment.

## 6. End-to-end tool-call lifecycle

The typical child-tool call proceeds as follows:

```mermaid
sequenceDiagram
    actor Client
    participant GW as MWS gateway
    participant Catalog as Discovery/catalog
    participant Policy as Permission/scope/context
    participant Pool as Process pool
    participant Child as Child MCP server
    Client->>GW: call_tool(server, tool, arguments)
    GW->>Catalog: Resolve server and tool metadata
    Catalog-->>GW: Canonical target and schema
    GW->>Policy: Check mode, scope, session and context
    Policy-->>GW: Allow or reject
    GW->>Pool: Get or start child process
    Pool->>Child: MCP initialize / request
    Child-->>Pool: Tool result or MCP error
    Pool-->>GW: Result
    GW->>GW: Normalize, bound and redact output as configured
    GW-->>Client: MCP tool result
```

At a high level, the gateway resolves the target against discovery, validates
the call using available metadata, applies permission and scope restrictions,
establishes the transport-derived session context, and dispatches through the
process pool. The child returns an MCP result or protocol error, which is
returned through the gateway. Process supervision handles child health,
shutdown, timeouts, and recovery according to the pool/supervisor policies.

Every registered gateway operation has an invocation-time policy declaration
in `core/gateway_authorization.py`. `GatewayMCPServer.call_tool()` checks that
policy before a handler runs; this is separate from the child-tool authorization
performed at `call_tool` dispatch and covers gateway operations that can change
session state, save or delete workflows, create reports, read artifacts, or
expose resources and prompts. Missing policies, permission modes, trusted
session identity, or authentication and principal context fail closed.

The gateway boundary also normalizes non-standard internal
`{"type": "json", "data": ...}` content blocks to standard MCP text content
before returning `call_tool`, `parallel_execute`, and `run_workflow` results.
This preserves mixed text, image, resource, and JSON payloads for remote MCP
clients while retaining the operation's MCP error metadata.

**Session identity is transport-derived.** On modern stream transports the MCP
SDK may create a request-level connection for each request while retaining a
connection-scoped outbound object. The gateway associates a stable internal
session identity with that stream lifetime. It does not accept a caller-
supplied session ID or an unvalidated request header as identity. In ordinary
single-client stdio mode, a default session may be used; when a request context
exists but no trusted transport identity can be established, the request is
rejected rather than sharing another client's state.

Result shaping and redaction are context-safety measures, not guarantees that
arbitrary secret-looking text can always be detected. The documented controls
mask configured secret-named environment values and common structured token
patterns; arbitrary unprefixed secrets printed by a child are not guaranteed to
be identified.

## 7. Child processes, pooling, and supervision

Built-in and foreign MCP servers communicate with the gateway through stdio
subprocesses. The pool avoids starting every server at gateway startup:

- A child is selected and started on demand.
- Subsequent calls can reuse the managed process.
- The gateway owns lifecycle management rather than delegating child lifecycle
  to the MCP client.
- Each operation acquires a process lease. The pool records active leases and
  pending requests so idle reaping cannot terminate a process that is in use.
- A lifecycle generation and shutdown coordination prevent queued acquisitions
  or in-progress startups from registering a process after pool shutdown begins.
- Windows process cleanup uses Job Objects where available so descendants can
  be cleaned up with their managed server.
- Process supervision tracks process state and handles failed/unavailable
  children rather than treating discovery metadata as proof that a process is
  healthy.
- Foreign MCP processes use the same gateway routing boundary after their
  definition has been validated and enabled.

Standalone launch (`mws run <server>`) is useful for independent operation and
diagnostics, but it does not represent the normal gateway process-pool path.
Child-process isolation is a process boundary, not a privilege boundary:
children inherit the host account's effective authority unless constrained by
the operating system or their own implementation.

## 8. Permission modes, scopes, and safety boundaries

MWS has permission ceilings that apply at the gateway boundary:

- **`read_only`** allows only tools classified by the gateway as safe reads.
  It is the default mode for remote tunnels. Foreign MCP tools fail closed in
  this mode because MWS cannot statically establish that third-party tools are
  read-only.
- **`read_write`** allows mutating operations where otherwise permitted and
  enables foreign MCP proxy calls. Remote access in this mode requires
  authentication.
- **Tool scope filters** can allow/disallow servers and allow/disallow tools.
  They apply to the exposed gateway surface and calls, not just discovery
  presentation.

Other defenses include canonical-name collision checks, explicit child-process
management, argument/schema validation, output/context size controls, and
structured secret redaction. These defenses are layered and should not be
interpreted as a general sandbox.

Gateway meta-tools are also governed by explicit invocation-time policies.
Policies distinguish discovery, session mutation, report writing, artifact
reads, capability proxies, and workflow operations. Explicit
`disallow_tools` entries targeting a gateway tool or `gateway.<tool>` are
honored. Under a scoped request, workflow access distinguishes `project` and
`global` scopes: restricted callers need an explicit grant for global
workflows, and workflow execution authorizes the resolved workflow scope before
dispatch.

Important operational limitations:

- A `read_write` local terminal, file, Git, SSH, or database tool can still act
  with the host user's privileges.
- `MWS_TERMINAL_ALLOWED_ROOTS` must be configured by an administrator when a
  terminal path allowlist is required; it is not an implicit OS sandbox.
- Office COM tools require locally installed Office applications.
- Tunnel providers require their corresponding executable and configuration.
- Some filesystem symlink/junction protections and tests depend on Windows
  privileges.
- Redaction does not promise detection of arbitrary secrets in free-form output.

See `SECURITY.md` and `docs/security-architecture.md` for the detailed threat
model and per-control behavior.

## 9. Session context and user configuration

MWS uses a session context to carry selections that would otherwise be awkward
to repeat on each tool call. Supported context categories include database
connection, SSH host, workspace, and workbook; Terminal also uses session-
isolated shell/environment context and Workspace Aliases. Context is selected
and managed through the gateway and attached to the trusted transport session.
It is not a global mutable state shared across unrelated MCP clients.

Session context is distinct from:

- Persistent server definitions and user preferences.
- Child-process-local state maintained by an individual package.
- Workflow definitions and engineering report artifacts.
- A caller's untrusted request arguments or headers.

The user configuration root is `%USERPROFILE%\.mcp-win-stdio\` (equivalent to
`~/.mcp-win-stdio/` in cross-platform documentation). The foreign server
registry is `foreign_mcp.json`, following the common `mcpServers` shape:
`command`, `args`, optional `env`, `cwd`, `description`, and `disabled`.
Custom Python MCP scripts may live under `plugins\`. Audit logs are stored
under `logs\audit.jsonl`. Workflow and report data are stored separately from
the foreign-server configuration; engineering reports are written under the
project's `.mws/reports/engineering/` directory.

Artifacts are atomic JSON files and are tied to the trusted session and
authenticated principal that created them. Handles contain 128 bits of
randomness and retain only legacy-denial compatibility for shorter historical
handle patterns. `read_artifact` verifies the stored ownership metadata before
reading or updating access time; an artifact cannot be read by another principal
or transport session. Artifact expiry and directory-size pruning remain bounded
and run independently of result payload reads.

Protect user configuration when modifying server definitions. Add/edit
operations validate a candidate foreign server by starting it and checking
MCP initialization and tool discovery before saving. Names that collide with
built-in, plugin, or existing foreign servers are rejected.

## 10. Foreign MCP servers and custom plugins

Foreign MCP support extends the gateway without adding a package to this
repository:

1. The user defines a stdio command and arguments in `foreign_mcp.json`.
2. Management commands can validate the server before persisting it.
3. Disabled entries are not exposed as active servers.
4. Enabled entries appear in discovery and are launched by the gateway's
   process manager when used.
5. Their tools and supported MCP resources/prompts are proxied through the
   gateway.
6. Permission and scope checks still apply; foreign tool calls fail closed in
   `read_only` mode because the gateway cannot infer their effects.

Python plugins are standalone MCP scripts in the user plugins directory and
are discovered similarly. This mechanism is distinct from installing one of
the published built-in packages.

## 11. Parallel execution and concurrency

`parallel_execute` is the gateway's batch orchestration operation. It accepts a
bounded collection of child calls and dependency relationships, constructs an
execution order, and runs ready independent calls concurrently subject to the
gateway's limits. The documented maximum is 32 calls per batch.

Concurrency depends on the target tools, not merely on whether two calls are
in different JSON objects:

- Independent calls to different servers can overlap.
- Calls to one server overlap only for tools explicitly audited as parallel
  safe.
- Unknown tools remain serialized rather than being assumed safe.
- Every call still passes through the ordinary routing, permission, scope, and
  session-context checks.
- Dependency-linked calls wait for their prerequisites.

The batch scheduler is not a bypass around `call_tool`; it orchestrates
multiple normal gateway operations. Use saved workflows for reusable sequences
and `parallel_execute` for bounded execution batches.

Batch and workflow result payloads are normalized at the gateway boundary.
Soft-failure payloads with error status or non-empty error text are reflected
as MCP `isError: true` results, so dependent workflow steps do not proceed when
a prerequisite reports failure.

## 12. Workflows

Workflow support provides reusable chains of gateway operations. A workflow is
saved, listed, run, or deleted through the gateway's workflow tools. Definitions
are preflight-validated before execution, and their constituent child calls
remain subject to normal gateway policy and server availability.

Workflows do not make a child tool safe, elevate permissions, or remove the
need to inspect destructive operations. A workflow run can fail because a
dependency is missing, a child server is unavailable, an input is invalid, or
the active permission/scope configuration denies a step. See the workflow
schema and gateway tools for the exact definition format.

## 13. Engineering planning and evidence reports

MWS includes an engineering planning and reporting path in addition to
capability routing:

### `plan_engineering_task`

The planner classifies an engineering objective and maps investigation stages
to installed server capabilities. A ready plan contains ranked tool
recommendations, stage dependencies/safety boundaries, and a `plan_id` for
traceability. If intent cannot be classified confidently, it returns
`needs_clarification` instead of silently choosing a task type.

Planning is **planning only**. It does not execute child tools, run commands,
modify files, or query databases. An agent or operator reviews the plan,
discovers exact schemas, and separately approves/invokes operations with
`call_tool`.

### `create_engineering_report`

The report writer accepts supplied evidence, findings, test outcomes, and
unresolved questions and writes paired Markdown and JSON artifacts under
`.mws/reports/engineering/`. It validates source references as existing
project-relative paths with line ranges; findings must link to submitted
evidence IDs. Planned stage IDs may be supplied to associate evidence with a
plan.

The report records the evidence provided; it does not independently repeat the
investigation or run tests. Submitted evidence is explicitly marked as not
independently verified. Test outcomes are stored separately from tool
observations.

## 14. MCP resources, resource templates, and prompts

The gateway exposes proxy operations for server resources, resource templates,
and prompts in addition to tool calls. These capabilities are discovered and
read from a selected server through the relevant proxy operation. They preserve
the distinction between:

- **Tools**, which execute operations and may have side effects.
- **Resources**, which expose addressable server data.
- **Resource templates**, which describe parameterized resource locations.
- **Prompts**, which expose server-provided prompt templates/content.

The proxy capability is conditional on the child server implementing that MCP
surface. A server with no resources or prompts does not gain them by being
registered with MWS.

## 15. Remote access and tunnel architecture

Local MWS operation is stdio by default. `mws tunnel` bridges a remote MCP
client to the gateway using Streamable HTTP and a configured tunnel provider
or HTTPS setup. It adds a network/authentication boundary; it is not enabled
implicitly by `mws server`.

Documented authentication options include bearer authentication and OAuth 2.0
PKCE. OAuth can use a host-owner approval PIN and configurable TOTP MFA
policies; TOTP secrets are protected with Windows DPAPI on Windows. The tunnel
defaults to `read_only`; `read_write` requires authentication. First-time TOTP
enrollment requires an interactive terminal and a compatible authenticator.
Cloudflare/ngrok (or other supported provider configuration) requires the
corresponding executable and setup.

Authentication answers who can connect; permission mode and tool scope answer
what operations are exposed. These controls are complementary. Consult
`docs/tunnel-and-remote-access.md` for setup, flow, and operational procedures.

Tunnel middleware derives the request principal and authentication state from
the selected auth provider, clones the tool-scope filter for request lifetime,
and exposes permission, principal, authentication, and session context through
request-scoped context variables. Scope filters are revoked after streaming
responses finish. The gateway therefore does not rely on caller-supplied
identity fields or shared mutable authorization state.

## 16. Built-in child-server portfolio

The repository documents 11 independently packaged child servers, with 267
built-in tools in the documented inventory. The inventory excludes the 18 MWS
gateway meta-tools and any foreign MCP tools. Counts may change as packages
evolve; the live catalog is authoritative for a running installation.

| Distribution / server | Documented tools | Architectural role and capability families |
|---|---:|---|
| `mcp-win-stdio-terminal` | 11 | Session-isolated local command execution, supported shells, environment handling, workspace aliases, and managed persistent process sessions. |
| `mcp-win-stdio-git` | 46 | Local Git lifecycle, repository aliases/bookmarks, history/diff/branch/stash operations, and GitHub CLI workflows for PRs, issues, releases, and Actions. |
| `mcp-win-stdio-explorer` | 25 | Filesystem/code discovery, token-safe directory trees, AST outlines, search, project dependency graph, and atomic multi-file refactoring. |
| `mcp-win-stdio-excel` | 45 | Workbook inspection and querying, transformations, formatting, formulas, reconciliation, and optional Excel COM automation. |
| `mcp-win-stdio-word` | 30 | Word document creation/formatting, typography and geometry, tables/templates, and optional Office/PDF automation. |
| `mcp-win-stdio-db` | 37 | PostgreSQL/MySQL connections, schema inspection/diffs, guarded query execution, diagnostics, administration, import/export, and backups. |
| `mcp-win-stdio-ssh` | 34 | Multi-host connection management, remote commands/jobs/PTYs, service and package operations, SFTP, and port-forwarding capabilities. |
| `mcp-win-stdio-tsc` | 12 | TypeScript project diagnostics, multi-project/background watchers, caching, and actionable fixes. |
| `mcp-win-stdio-rag` | 11 | Web crawling, local/remote repository indexing, and hybrid lexical/semantic-style retrieval (BM25 + TF-IDF). |
| `mcp-win-stdio-excel-db` | 11 | Database-to-workbook streaming, chunked writes/upserts, and cross-source joins/reconciliation. |
| `mcp-win-stdio-arch` | 5 | Architecture/vertical blueprint diagrams, execution tracing, and ERD generation. |

The exact operation names, parameter descriptions, and further breakdown by
server are maintained in [tools-reference.md](tools-reference.md). Package
README files document package-specific requirements and standalone usage. For
example, Excel/Word COM functionality needs the corresponding desktop Office
application; GitHub operations require `gh` authentication; database features
require suitable drivers and database credentials; SSH features require
reachable hosts and valid credentials.

## 17. End-to-end usage patterns

### Discover and call one child tool

1. Use `list_servers` or `search_tools` to find an installed capability.
2. Use `describe_tool` to inspect the exact current schema.
3. Call it with an explicit server and tool through `call_tool`.
4. The gateway enforces current mode/scope/session rules and starts or reuses
   the child process.
5. The child result is returned to the MCP client.

### Run an engineering investigation

1. Submit the objective to `plan_engineering_task`.
2. Review its staged recommendations and safety boundaries.
3. Inspect the selected tool schemas.
4. Execute the approved investigation through normal gateway calls.
5. Submit evidence references, findings, test outcomes, and open questions to
   `create_engineering_report`.

### Expose a foreign stdio MCP

1. Add the server definition through `mws mcp add` or the supported config
   workflow.
2. Validate initialization and tool listing before saving.
3. Enable the server and confirm it appears in discovery.
4. Inspect schemas and call through MWS; remote read-write usage requires
   authentication, and foreign calls are not available in `read_only`.

### Perform bounded parallel work

1. Discover exact tools and determine which calls are independent.
2. Represent dependencies in one `parallel_execute` batch.
3. The scheduler runs eligible calls subject to the batch/concurrency limits
   and tool-specific parallel-safety classifications.
4. Each result or failure is reported through the gateway; dependencies are
   not treated as successful when prerequisites fail.

## 18. Development, tests, and package quality

The repository's contributor guidance describes these baseline checks:

```powershell
python -m ruff check .
python -m pytest tests/
python scripts/build_all.py
twine check dist/*
```

The package build process supports independent distributions as well as the
core gateway. Root and package manifests define entry points, dependencies, and
build metadata; package-specific tests live alongside the shared `tests/`
suite. Consult `CONTRIBUTING.md`, `pyproject.toml`, and each package manifest
when changing packaging or validation behavior.

Architecture changes should preserve the following invariants:

- One client-facing gateway can discover and route to independently installed
  child servers.
- Discovery does not imply a child is currently running or healthy.
- Every tool call, including calls inside workflows and parallel batches,
  remains subject to gateway execution controls.
- Registered gateway operations require an explicit invocation-time policy;
  missing policy or authorization context fails closed.
- Session identity is based on trusted transport state, not caller-provided
  identity strings.
- Process leases and lifecycle generations protect process reuse and shutdown
  from concurrent startup, retirement, and acquisition races.
- Artifact handles require matching principal and session ownership.
- User configuration is preserved unless the user explicitly changes it.
- Read-only mode must fail closed for third-party tools whose effects cannot
  be classified.
- A subprocess boundary is not a host OS sandbox.
- Static tool counts are snapshots; live server schemas are authoritative.

## 19. Related documentation

- [Complete MCP Servers & Tools Reference](tools-reference.md) — tool counts,
  exact names, and per-server families.
- [Security Architecture & Defense-in-Depth](security-architecture.md) —
  threat model, permission enforcement, redaction, and limitations.
- [Tunnel and Remote Access](tunnel-and-remote-access.md) — tunnel setup,
  authentication, MFA, and remote client configuration.
- [Project Auto-Configuration Guide](project_auto_config_guide.md) — project
  configuration support.
- [Contributing](../CONTRIBUTING.md) — development environment, tests, and
  repository contribution practices.
