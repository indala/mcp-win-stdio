import { describe, it } from "node:test";
import assert from "node:assert/strict";
import {
  applyTerminalInput,
  createDefaultTunnelSimState,
  createTerminalSession,
  formatTunnelAgentCommand,
  getVisibleOptions,
  resetTerminalSession,
} from "../src/lib/terminal-engine.ts";
import {
  createConfigFlow,
  createInstallFlow,
  createMcpFlow,
  createTunnelFlow,
  createUninstallFlow,
} from "../src/lib/terminal-flows.ts";

const sampleTunnelFlow = {
  id: "tunnel",
  command: "mws tunnel",
  title: "MWS Remote Tunnel Pre-Flight Configuration",
  initialState: () => createDefaultTunnelSimState(),
  renderHeader: (s) => [
    `Tunnel Type: ${s.provider.toUpperCase()}`,
    `Auth Mode: ${s.auth_mode.toUpperCase()}`,
    `MFA Policy: ${s.mfa_policy}`,
  ],
  promptText: "Select an option [1-9, Q]: ",
  toAgentCommand: formatTunnelAgentCommand,
  options: [
    {
      key: "1",
      label: () => "Start Tunnel with these settings",
      action: (s) => ({
        nextState: s,
        messages: [{ kind: "output", text: "Starting tunnel..." }],
        exited: true,
      }),
    },
    {
      key: "2",
      label: (s) => `Change Tunnel Type (currently: ${s.provider})`,
      action: (s) => ({
        nextState: s,
        subPrompt: {
          id: "provider",
          prompt: "Select [1] cloudflare [2] ngrok [3] direct: ",
          onSubmit: (raw, cur) => {
            const map = { "1": "cloudflare", "2": "ngrok", "3": "direct" };
            const next = map[raw];
            if (!next) {
              return {
                nextState: cur,
                messages: [{ kind: "error", text: `Invalid provider '${raw}'.` }],
              };
            }
            return {
              nextState: { ...cur, provider: next },
              messages: [{ kind: "info", text: `Provider set to ${next}.` }],
              annotation: `Provider changed to ${next}.`,
            };
          },
        },
      }),
    },
    {
      key: "5",
      label: (s) => `Cycle Auth Mode (currently: ${s.auth_mode})`,
      action: (s) => {
        const order = ["oauth", "bearer", "none"];
        const next = order[(order.indexOf(s.auth_mode) + 1) % order.length];
        return {
          nextState: {
            ...s,
            auth_mode: next,
            mode: next === "none" ? "read_only" : s.mode,
          },
          annotation: `Auth mode cycled to ${next}.`,
        };
      },
    },
    {
      key: "6",
      label: (s) => `Set Custom Bearer Token (${s.token ? "Set" : "Auto-generate"})`,
      visibleWhen: (s) => s.auth_mode === "bearer",
      action: (s) => ({
        nextState: { ...s, token: "custom" },
      }),
    },
    {
      key: "7",
      label: (s) =>
        s.provider === "direct"
          ? "Setup / Manage Direct HTTPS Certificates"
          : `Set ngrok Custom Domain (${s.domain || "Auto"})`,
      visibleWhen: (s) => s.provider === "direct" || s.provider === "ngrok",
      action: (s) => ({ nextState: s }),
    },
    {
      key: "9",
      label: (s) => `Change MFA Policy (currently: ${s.mfa_policy})`,
      action: (s) => {
        if (s.auth_mode !== "oauth") {
          return {
            nextState: s,
            messages: [
              {
                kind: "warning",
                text: `MFA policy '${s.mfa_policy}' cannot be changed when auth_mode is '${s.auth_mode}'.`,
              },
            ],
          };
        }
        return {
          nextState: { ...s, mfa_policy: "pin_or_totp" },
        };
      },
    },
    {
      key: "Q",
      label: () => "Cancel & Exit",
      action: (s) => ({
        nextState: s,
        messages: [{ kind: "info", text: "Operation cancelled." }],
        exited: true,
      }),
    },
  ],
};

describe("terminal-engine", () => {
  it("tracks mfa_policy and public_url in initialState", () => {
    const state = createDefaultTunnelSimState();
    assert.equal(state.mfa_policy, "pin_only");
    assert.equal(state.public_url, "");
  });

  it("hides [6] in oauth mode and shows it in bearer mode", () => {
    let session = createTerminalSession(sampleTunnelFlow);
    const keysOauth = getVisibleOptions(sampleTunnelFlow, session.state).map((o) => o.key);
    assert.equal(keysOauth.includes("6"), false);

    session = applyTerminalInput(sampleTunnelFlow, session, "5");
    assert.equal(session.state.auth_mode, "bearer");
    const keysBearer = getVisibleOptions(sampleTunnelFlow, session.state).map((o) => o.key);
    assert.equal(keysBearer.includes("6"), true);
  });

  it("hides [7] for cloudflare and shows it for ngrok and direct", () => {
    let session = createTerminalSession(sampleTunnelFlow);
    assert.equal(
      getVisibleOptions(sampleTunnelFlow, session.state).some((o) => o.key === "7"),
      true
    );

    session = applyTerminalInput(sampleTunnelFlow, session, "2");
    assert.ok(session.activePrompt);
    session = applyTerminalInput(sampleTunnelFlow, session, "1");
    assert.equal(session.state.provider, "cloudflare");
    assert.equal(
      getVisibleOptions(sampleTunnelFlow, session.state).some((o) => o.key === "7"),
      false
    );
  });

  it("blocks [9] MFA policy changes outside oauth mode", () => {
    let session = createTerminalSession(sampleTunnelFlow);
    session = applyTerminalInput(sampleTunnelFlow, session, "5"); // bearer
    session = applyTerminalInput(sampleTunnelFlow, session, "9");
    assert.equal(session.state.mfa_policy, "pin_only");
    assert.equal(session.history.at(-1)?.kind, "warning");
  });

  it("handles invalid input, exit, and reset", () => {
    let session = createTerminalSession(sampleTunnelFlow);
    session = applyTerminalInput(sampleTunnelFlow, session, "z");
    assert.equal(session.history.at(-1)?.kind, "error");

    session = applyTerminalInput(sampleTunnelFlow, session, "q");
    assert.equal(session.exited, true);

    const reset = resetTerminalSession(sampleTunnelFlow);
    assert.equal(reset.exited, false);
    assert.equal(reset.history.length, 0);
  });

  it("formats Agent View command with one-way --stateless-http flag", () => {
    const statefulCmd = formatTunnelAgentCommand(createDefaultTunnelSimState());
    assert.equal(statefulCmd.includes("--stateless-http"), false);

    const statelessCmd = formatTunnelAgentCommand(
      createDefaultTunnelSimState({ stateless_http: true, port: 9000 })
    );
    assert.ok(statelessCmd.includes("--stateless-http"));
    assert.ok(statelessCmd.includes("--port 9000"));
    assert.ok(statelessCmd.includes("--yes"));
  });
});

describe("tunnelFlow (production flow)", () => {
  it("runs Direct HTTPS pre-menu prompt for Y path and n path", () => {
    const flow = createTunnelFlow({ provider: "direct", ssl_certfile: "", public_url: "" });

    // Y path sets public_url and TLS cert paths
    let yesSession = createTerminalSession(flow);
    assert.equal(yesSession.activePrompt?.id, "direct-https-setup");
    yesSession = applyTerminalInput(flow, yesSession, "Y");
    assert.equal(yesSession.activePrompt, null);
    assert.ok(yesSession.state.public_url.startsWith("https://"));
    assert.ok(yesSession.state.ssl_certfile.endsWith("server.crt"));

    // n path skips cert setup and falls through to [1-9, Q] menu
    let noSession = createTerminalSession(flow);
    assert.equal(noSession.activePrompt?.id, "direct-https-setup");
    noSession = applyTerminalInput(flow, noSession, "n");
    assert.equal(noSession.activePrompt, null);
    assert.equal(noSession.state.ssl_certfile, "");
    assert.equal(noSession.state.public_url, "");
  });

  it("emits realistic warnings for [3], [5], and [9] state guards", () => {
    const flow = createTunnelFlow();
    let s = createTerminalSession(flow);

    // Set MFA policy to pin_or_totp -> [5] should warn and stay oauth
    s = applyTerminalInput(flow, s, "9");
    s = applyTerminalInput(flow, s, "2");
    assert.equal(s.state.mfa_policy, "pin_or_totp");

    s = applyTerminalInput(flow, s, "5");
    assert.equal(s.state.auth_mode, "oauth");
    assert.equal(s.history.at(-1)?.kind, "warning");

    // Reset MFA policy to pin_only -> cycle oauth -> bearer -> none
    s = applyTerminalInput(flow, s, "9");
    s = applyTerminalInput(flow, s, "1");
    s = applyTerminalInput(flow, s, "5"); // bearer
    assert.equal(s.state.auth_mode, "bearer");
    assert.equal(getVisibleOptions(flow, s.state).some((o) => o.key === "6"), true);

    s = applyTerminalInput(flow, s, "5"); // none (locks read_only)
    assert.equal(s.state.auth_mode, "none");
    assert.equal(s.state.mode, "read_only");

    // [3] blocked in none mode
    s = applyTerminalInput(flow, s, "3");
    assert.equal(s.state.mode, "read_only");
    assert.equal(s.history.at(-1)?.kind, "warning");

    // [9] blocked outside oauth mode
    s = applyTerminalInput(flow, s, "9");
    assert.equal(s.state.mfa_policy, "pin_only");
    assert.equal(s.history.at(-1)?.kind, "warning");
  });

  it("renders • Scope: only once in the tunnel header", () => {
    const flow = createTunnelFlow();
    const lines = flow.renderHeader(createDefaultTunnelSimState());
    const scopeLines = lines.filter((l) => l.startsWith("• Scope:"));
    assert.equal(scopeLines.length, 1);
  });
});

describe("additional interactive CLI flows", () => {
  it("configFlow allows selecting domains and exiting via [6]", () => {
    const flow = createConfigFlow();
    let s = createTerminalSession(flow);
    s = applyTerminalInput(flow, s, "1");
    assert.equal(s.state.selectedDomain, "1");
    assert.equal(flow.toAgentCommand(s.state), "mws config db");

    s = applyTerminalInput(flow, s, "6");
    assert.equal(s.exited, true);
  });

  it("mcpFlow warns that [3] edit is interactive-only and exits via [6]", () => {
    const flow = createMcpFlow();
    let s = createTerminalSession(flow);
    s = applyTerminalInput(flow, s, "3");
    assert.equal(s.history.at(-1)?.kind, "warning");

    s = applyTerminalInput(flow, s, "6");
    assert.equal(s.exited, true);
  });

  it("installFlow exposes 12 options with default 11=all and winget note on [6] git", () => {
    const flow = createInstallFlow();
    const s0 = createTerminalSession(flow);
    assert.equal(getVisibleOptions(flow, s0.state).length, 12);
    assert.equal(flow.toAgentCommand(s0.state), "mws install all");

    const sGit = applyTerminalInput(flow, s0, "6");
    assert.equal(sGit.state.target, "git");
    assert.ok(sGit.history.some((h) => h.text.includes("winget")));
  });

  it("uninstallFlow exposes 12 options, omits terminal, and defaults to 10=all", () => {
    const flow = createUninstallFlow();
    const s0 = createTerminalSession(flow);
    const visible = getVisibleOptions(flow, s0.state);
    assert.equal(visible.length, 12);
    assert.equal(flow.toAgentCommand(s0.state), "mws uninstall all");
    assert.equal(
      visible.some((o) => o.label(s0.state).includes("terminal")),
      false
    );
  });
});
