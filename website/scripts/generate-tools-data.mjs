import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "../..");
const pyprojectPath = path.join(repoRoot, "pyproject.toml");
const toolsRefPath = path.join(repoRoot, "docs", "tools-reference.md");
const outDir = path.join(__dirname, "..", "src", "data", "generated");
const outPath = path.join(outDir, "tools-catalog.json");
const releaseOutPath = path.join(outDir, "release.json");

async function resolveReleaseVersion() {
  let localVersion = "0.0.0";
  if (fs.existsSync(pyprojectPath)) {
    const pyproject = fs.readFileSync(pyprojectPath, "utf8");
    const match = pyproject.match(/^version\s*=\s*"([^"]+)"/m);
    if (match) {
      localVersion = match[1].trim();
    }
  }

  // Optionally check PyPI when explicitly enabled or building on Vercel
  if (process.env.VERCEL || process.env.FETCH_PYPI_VERSION === "true") {
    try {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 3500);
      const res = await fetch("https://pypi.org/pypi/mcp-win-stdio/json", {
        signal: controller.signal,
      });
      clearTimeout(timeout);
      if (res.ok) {
        const data = await res.json();
        const pypiVersion = data?.info?.version;
        if (typeof pypiVersion === "string" && pypiVersion.trim()) {
          return { version: pypiVersion.trim(), source: "pypi" };
        }
      }
    } catch {
      // Fall back silently to pyproject.toml
    }
  }

  return { version: localVersion, source: "pyproject.toml" };
}

const PKG_TO_SLUG = {
  "mcp-win-stdio-git": "git",
  "mcp-win-stdio-excel": "excel",
  "mcp-win-stdio-db": "db",
  "mcp-win-stdio-ssh": "ssh",
  "mcp-win-stdio-word": "word",
  "mcp-win-stdio-explorer": "explorer",
  "mcp-win-stdio-tsc": "tsc",
  "mcp-win-stdio-rag": "rag",
  "mcp-win-stdio-excel-db": "excel-db",
  "mcp-win-stdio-arch": "arch",
  "mcp-win-stdio-terminal": "terminal",
};

const raw = fs.readFileSync(toolsRefPath, "utf8");
const lines = raw.split(/\r?\n/);

const servers = [];
let currentServer = null;

for (const line of lines) {
  const headingMatch = line.match(
    /^###\s+\d+\.\s+(.+?)\s+\(`(mcp-win-stdio-[a-z-]+)`\)\s+—\s+(\d+)\s+Tools?/i
  );
  if (headingMatch) {
    if (currentServer) servers.push(currentServer);
    const [, title, pkg, declaredCount] = headingMatch;
    const slug = PKG_TO_SLUG[pkg] ?? pkg.replace(/^mcp-win-stdio-/, "");
    currentServer = {
      slug,
      pkg,
      title: title.trim(),
      declaredTools: Number(declaredCount),
      categories: [],
      notes: [],
    };
    continue;
  }

  if (!currentServer) continue;

  const catMatch = line.match(/^\*\s+\*\*([^*]+)\*\*:\s*(.*)$/);
  if (catMatch) {
    const [, categoryName, rest] = catMatch;
    const tools = [];
    const itemRegex = /`([a-z][a-z0-9_]+)`(?:\s*\(([^)]+)\))?/g;
    let m;
    while ((m = itemRegex.exec(rest)) !== null) {
      const name = m[1];
      const desc = m[2] ? m[2].trim() : "";
      if (
        [
          "node_modules",
          ".next",
          "dist",
          ".git",
          "gh",
          "pg_dump",
          "mysqldump",
          "psql",
          "mysql",
          "feature",
        ].includes(name)
      ) {
        continue;
      }
      if (!tools.some((t) => t.name === name)) {
        tools.push({ name, note: desc });
      }
    }
    currentServer.categories.push({
      name: categoryName.trim(),
      summary: rest.trim(),
      tools,
    });
    continue;
  }

  const nestedMatch = line.match(/^\s+\*\s+`([a-z][a-z0-9_]+)`:\s*(.+)$/);
  if (nestedMatch && currentServer.categories.length > 0) {
    const [, name, desc] = nestedMatch;
    const lastCat = currentServer.categories[currentServer.categories.length - 1];
    if (!lastCat.tools.some((t) => t.name === name)) {
      lastCat.tools.push({ name, note: desc.trim().replace(/\.$/, "") });
    }
    continue;
  }

  if (line.trim() && !line.startsWith("---") && !line.startsWith("#")) {
    const plainTool = line.match(/^\*\s+\*\*([^*]+)\*\*:\s*`([a-z][a-z0-9_]+)`\s+for\s+(.+)$/);
    if (!plainTool) {
      currentServer.notes.push(line.trim());
    }
  }
}

if (currentServer) servers.push(currentServer);

const seenSlugs = new Set();
const seenPackages = new Set();
for (const srv of servers) {
  if (seenSlugs.has(srv.slug)) {
    throw new Error(`Duplicate server slug in tools reference: ${srv.slug}`);
  }
  if (seenPackages.has(srv.pkg)) {
    throw new Error(`Duplicate package in tools reference: ${srv.pkg}`);
  }
  seenSlugs.add(srv.slug);
  seenPackages.add(srv.pkg);

  srv.parsedTools = srv.categories.reduce((acc, c) => acc + c.tools.length, 0);
  if (srv.parsedTools !== srv.declaredTools) {
    throw new Error(
      `Tool count mismatch for ${srv.pkg}: heading declares ${srv.declaredTools}, ` +
        `but the reference lists ${srv.parsedTools}. Update docs/tools-reference.md.`,
    );
  }
}

if (servers.length === 0) {
  throw new Error('No built-in servers were found in docs/tools-reference.md.');
}

const totalDeclared = servers.reduce((acc, s) => acc + s.declaredTools, 0);
const totalParsed = servers.reduce((acc, s) => acc + s.parsedTools, 0);
const release = await resolveReleaseVersion();

fs.mkdirSync(outDir, { recursive: true });
fs.writeFileSync(releaseOutPath, JSON.stringify(release, null, 2));
fs.writeFileSync(
  outPath,
  JSON.stringify(
    {
      generatedFrom: "docs/tools-reference.md",
      version: release.version,
      totalServers: servers.length,
      totalDeclaredTools: totalDeclared,
      totalParsedTools: totalParsed,
      servers,
    },
    null,
    2
  )
);

console.log(`✓ Release version: v${release.version} (source: ${release.source})`);
console.log(`✓ Wrote ${path.relative(repoRoot, outPath)} (${servers.length} servers indexed from docs/tools-reference.md).`);
