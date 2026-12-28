/**
 * Pure, zero-dependency state-machine engine for interactive CLI simulators.
 * Designed so every interactive `mws` menu is driven by declarative flow definitions
 * instead of hardcoded JSX per command.
 */

export type TunnelProvider = "cloudflare" | "ngrok" | "direct";
export type TunnelAuthMode = "oauth" | "bearer" | "none";
export type TunnelSecurityMode = "read_only" | "read_write";
export type TunnelMfaPolicy = "pin_only" | "pin_or_totp" | "totp_required" | "pin_and_totp";

export interface TunnelSimState {
  scope: "Workspace" | "Global";
  configPath: string;
  provider: TunnelProvider;
  auth_mode: TunnelAuthMode;
  mode: TunnelSecurityMode;
  host: string;
  port: number;
  domain: string;
  public_url: string;
  ssl_certfile: string;
  ssl_keyfile: string;
  token: string;
  mfa_policy: TunnelMfaPolicy;
  stateless_http: boolean;
  allow_sensitive_reads: boolean;
  saved: boolean;
}

export interface TerminalHistoryEntry {
  id: number;
  kind: "input" | "output" | "info" | "warning" | "error";
  text: string;
}

export interface TerminalOptionDef<S> {
  /** Key shown in brackets, e.g. "1", "2", "6", "Q". */
  key: string;
  /** Human-readable label rendered in the simulated menu. */
  label: (state: S) => string;
  /** When false, this option is hidden (e.g. [6] hidden unless auth_mode === "bearer"). */
  visibleWhen?: (state: S) => boolean;
  /** Optional hint shown in the UI inspector explaining conditional behavior. */
  note?: (state: S) => string | undefined;
  /** Executes the option or starts a sub-prompt. */
  action: (state: S) => TerminalTransitionResult<S>;
}

export interface TerminalSubPrompt<S> {
  id: string;
  prompt: string;
  placeholder?: string;
  onSubmit: (rawInput: string, state: S) => TerminalTransitionResult<S>;
}

export interface TerminalTransitionResult<S> {
  nextState: S;
  messages?: Omit<TerminalHistoryEntry, "id">[];
  subPrompt?: TerminalSubPrompt<S> | null;
  exited?: boolean;
  /** Optional short explanation of what changed (shown as a callout below the terminal). */
  annotation?: string;
}

export interface TerminalFlowDef<S> {
  id: string;
  command: string;
  title: string;
  initialState: () => S;
  /** Optional pre-menu step (e.g. Direct HTTPS setup prompt when direct mode has no certs). */
  initialPrompt?: (state: S) => TerminalSubPrompt<S> | null;
  renderHeader: (state: S) => string[];
  options: TerminalOptionDef<S>[];
  promptText: string;
  /** Converts current interactive state into the equivalent non-interactive Agent CLI command. */
  toAgentCommand: (state: S) => string;
  /** Handles unrecognized input at the main menu prompt. */
  onInvalidInput?: (raw: string, state: S) => TerminalTransitionResult<S>;
}

export interface TerminalSession<S> {
  flowId: string;
  state: S;
  history: TerminalHistoryEntry[];
  activePrompt: TerminalSubPrompt<S> | null;
  exited: boolean;
  lastAnnotation: string | null;
  nextEntryId: number;
}

function appendMessages<S>(
  session: TerminalSession<S>,
  messages: Omit<TerminalHistoryEntry, "id">[] = []
): { history: TerminalHistoryEntry[]; nextEntryId: number } {
  let id = session.nextEntryId;
  const appended: TerminalHistoryEntry[] = messages.map((m) => ({
    id: id++,
    ...m,
  }));
  return {
    history: [...session.history, ...appended],
    nextEntryId: id,
  };
}

export function createTerminalSession<S>(flow: TerminalFlowDef<S>): TerminalSession<S> {
  const initialState = flow.initialState();
  const initialPrompt = flow.initialPrompt ? flow.initialPrompt(initialState) : null;
  return {
    flowId: flow.id,
    state: initialState,
    history: [],
    activePrompt: initialPrompt,
    exited: false,
    lastAnnotation: null,
    nextEntryId: 1,
  };
}

export function getVisibleOptions<S>(
  flow: TerminalFlowDef<S>,
  state: S
): TerminalOptionDef<S>[] {
  return flow.options.filter((opt) => (opt.visibleWhen ? opt.visibleWhen(state) : true));
}

export function applyTerminalInput<S>(
  flow: TerminalFlowDef<S>,
  session: TerminalSession<S>,
  rawInput: string
): TerminalSession<S> {
  if (session.exited) {
    return session;
  }

  const trimmed = rawInput.trim();
  const echoEntry: Omit<TerminalHistoryEntry, "id"> = {
    kind: "input",
    text: trimmed || "(enter)",
  };

  let result: TerminalTransitionResult<S>;

  if (session.activePrompt) {
    result = session.activePrompt.onSubmit(trimmed, session.state);
  } else {
    const normalized = trimmed.toLowerCase();
    const visible = getVisibleOptions(flow, session.state);
    const matched = visible.find((opt) => opt.key.toLowerCase() === normalized);

    if (matched) {
      result = matched.action(session.state);
    } else if (flow.onInvalidInput) {
      result = flow.onInvalidInput(trimmed, session.state);
    } else {
      result = {
        nextState: session.state,
        messages: [
          {
            kind: "error",
            text: `Invalid option '${trimmed}'. Choose one of: ${visible
              .map((o) => o.key)
              .join(", ")}.`,
          },
        ],
        annotation: "Unrecognized menu option — state unchanged.",
      };
    }
  }

  const { history, nextEntryId } = appendMessages(session, [
    echoEntry,
    ...(result.messages ?? []),
  ]);

  return {
    ...session,
    state: result.nextState,
    history,
    activePrompt: result.subPrompt === undefined ? null : result.subPrompt,
    exited: result.exited ?? false,
    lastAnnotation: result.annotation ?? null,
    nextEntryId,
  };
}

export function resetTerminalSession<S>(flow: TerminalFlowDef<S>): TerminalSession<S> {
  return createTerminalSession(flow);
}

/**
 * Default initial state for `mws tunnel` simulator matching cli.py defaults
 * and including `mfa_policy` and `public_url` for Direct HTTPS / MFA lock parity.
 */
export function createDefaultTunnelSimState(
  overrides: Partial<TunnelSimState> = {}
): TunnelSimState {
  return {
    scope: "Workspace",
    configPath: "C:\\Users\\<your-profile>\\.mcp-win-stdio\\config.json",
    provider: "ngrok",
    auth_mode: "oauth",
    mode: "read_write",
    host: "127.0.0.1",
    port: 8080,
    domain: "",
    public_url: "",
    ssl_certfile: "",
    ssl_keyfile: "",
    token: "",
    mfa_policy: "pin_only",
    stateless_http: false,
    allow_sensitive_reads: false,
    saved: false,
    ...overrides,
  };
}

/**
 * Converts a TunnelSimState into the exact equivalent non-interactive `mws tunnel` command.
 * Mirrors cli.py argparse flags, including the one-way `--stateless-http` flag.
 */
export function formatTunnelAgentCommand(state: TunnelSimState): string {
  const parts: string[] = ["mws tunnel"];
  parts.push(`--type ${state.provider}`);
  parts.push(`--auth ${state.auth_mode}`);
  parts.push(`--mode ${state.auth_mode === "none" ? "read_only" : state.mode}`);
  if (state.port !== 8080) {
    parts.push(`--port ${state.port}`);
  }
  if (state.provider === "ngrok" && state.domain) {
    parts.push(`--domain ${state.domain}`);
  }
  if (state.provider === "direct") {
    if (state.public_url) {
      parts.push(`--public-url ${state.public_url}`);
    }
    if (state.ssl_certfile) {
      parts.push(`--ssl-certfile ${state.ssl_certfile}`);
    }
    if (state.ssl_keyfile) {
      parts.push(`--ssl-keyfile ${state.ssl_keyfile}`);
    }
  }
  if (state.auth_mode === "bearer" && state.token) {
    parts.push("--token <your-token>");
  }
  if (state.auth_mode === "oauth" && state.mfa_policy !== "pin_only") {
    parts.push(`--mfa-policy ${state.mfa_policy}`);
  }
  if (state.stateless_http) {
    parts.push("--stateless-http");
  }
  if (state.auth_mode === "none" && state.allow_sensitive_reads) {
    parts.push("--allow-sensitive-reads");
  }
  parts.push("--yes");
  return parts.join(" ");
}
