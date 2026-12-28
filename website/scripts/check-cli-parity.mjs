/**
 * Lightweight zero-dependency parity check comparing website terminal-flows.ts
 * and website/src/data/cli.ts against src/mcp_win_stdio/cli.py.
 *
 * Run with: node scripts/check-cli-parity.mjs
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "..", "..");

const cliPyPath = path.join(repoRoot, "src", "mcp_win_stdio", "cli.py");
const flowsPath = path.join(repoRoot, "website", "src", "lib", "terminal-flows.ts");
const cliDataPath = path.join(repoRoot, "website", "src", "data", "cli.ts");

const cliPy = fs.readFileSync(cliPyPath, "utf8");
const flowsSrc = fs.readFileSync(flowsPath, "utf8");
const cliDataSrc = fs.readFileSync(cliDataPath, "utf8");

let failures = 0;

function check(label, ok, detail = "") {
  if (ok) {
    console.log(`PASS  ${label}`);
  } else {
    console.error(`FAIL  ${label}${detail ? ` — ${detail}` : ""}`);
    failures++;
  }
}

// 1. Verify key 0.6.2 tunnel argparse flags exist in BOTH cli.py and website/src/data/cli.ts
const requiredTunnelFlags = [
  "--type",
  "--mode",
  "--auth",
  "--port",
  "--domain",
  "--public-url",
  "--mfa-policy",
  "--refresh-policy",
  "--client-refresh-policies",
  "--stateless-http",
  "--allow-sensitive-reads",
  "--yes",
];

for (const flag of requiredTunnelFlags) {
  const inPy = cliPy.includes(`"${flag}"`);
  const inData = cliDataSrc.includes(flag);
  check(`tunnel flag ${flag}`, inPy && inData, `in cli.py=${inPy}, in cli.ts=${inData}`);
}

// 2. Verify --stateless-http remains one-way in cli.py (no --no-stateless-http)
const hasNoStateless = cliPy.includes("--no-stateless-http");
check(
  "one-way --stateless-http invariant",
  !hasNoStateless,
  "cli.py now defines --no-stateless-http — update Agent View docs!"
);

// 3. Verify conditional [6] and [7] markers in cli.py and terminal-flows.ts
check(
  "tunnel [6] conditional on bearer",
  cliPy.includes('if auth_mode == "bearer":') &&
    flowsSrc.includes('s.auth_mode === "bearer"'),
  "mismatch in [6] visibility guard"
);
check(
  "tunnel [7] conditional on direct/ngrok",
  cliPy.includes('if provider == "direct":') &&
    cliPy.includes('elif provider == "ngrok":') &&
    flowsSrc.includes('s.provider === "direct" || s.provider === "ngrok"'),
  "mismatch in [7] visibility guard"
);

// 4. Verify interactive menu flows exist in terminal-flows.ts
for (const flowId of ["tunnel", "config", "mcp", "install", "uninstall"]) {
  check(
    `flow '${flowId}' defined`,
    flowsSrc.includes(`id: "${flowId}"`),
    `missing id: "${flowId}" in terminal-flows.ts`
  );
}

// 5. Verify install default=11 and uninstall default=10 match cli.py
check(
  "install default prompt [default: 11]",
  cliPy.includes("[default: 11]:") && flowsSrc.includes("[default: 11]:"),
  "install default mismatch"
);
check(
  "uninstall default prompt [default: 10]",
  cliPy.includes("[default: 10]:") && flowsSrc.includes("[default: 10]:"),
  "uninstall default mismatch"
);

// 6. Verify 0.6.2 uninstall omission of terminal is still true in cli.py
const uninstallSectionMatch = cliPy.match(/def cmd_uninstall[\s\S]{0,1400}/);
const uninstallHasTerminal = uninstallSectionMatch
  ? uninstallSectionMatch[0].includes('print("  [10] terminal')
  : false;
check(
  "uninstall menu matches 0.6.2 (omits terminal)",
  !uninstallHasTerminal,
  "cli.py cmd_uninstall now includes terminal — update uninstallFlow & docs!"
);

if (failures > 0) {
  console.error(`\nParity check failed: ${failures} mismatch(es).`);
  process.exit(1);
}
console.log("\nAll CLI parity checks passed.");
