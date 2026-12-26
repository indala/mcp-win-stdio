"""TypeScript/JavaScript symbol parser adapter backed by the TypeScript Compiler API.

Both ``find_symbols()`` and ``validate_syntax()`` execute ``ts.createSourceFile``
inside a controlled Node.js subprocess (source passed over binary UTF-8
``stdin``, JSON returned over binary UTF-8 ``stdout``, strict timeout, no
temporary files or shell).

Offset handling:
  TypeScript AST positions (``node.getStart()``, ``node.getEnd()``) are UTF-16
  code-unit offsets. The Node helper converts them to Unicode code-point offsets
  before returning them to Python so supplementary Unicode characters (such as
  emoji) never shift replacement boundaries.

Supported declarations and nesting contract:
  - Top-level and namespace/module declarations: ``class``, ``interface``,
    ``type_alias``, ``function``, ``variable`` (arrow functions and function
    expressions initialized in a ``const``/``let``/``var`` are classified as
    ``function``).
  - Class and interface members: ``method``, ``property``, ``constructor``,
    getters and setters (matched as ``method`` or ``property``).
  - Nested traversal (without duplicate emissions): descends into
    ``function`` declarations, ``method``/accessor/``constructor`` bodies,
    ``arrow``/``function`` expression bodies, ``object`` literals
    (``PropertyAssignment``, ``ShorthandPropertyAssignment``, object
    ``MethodDeclaration`` and accessors), statement blocks, control-flow blocks
    (``if``/``else``, ``try``/``catch``/``finally``, loops, ``switch``), and
    ``return``/expression/type-assertion wrappers around those constructs.
  - Parent scoping accepts either the immediate enclosing symbol name (e.g.
    ``"outer"``) or the full dot-qualified chain (e.g. ``"Billing.Invoice"``).

Unsupported constructs:
  - Destructured variable bindings (e.g. ``const { a, b } = obj``).
  - Computed property names (e.g. ``[sym]() {}``).
  - Anonymous functions or classes with no binding name.
  - Individual disambiguation of overloaded method/function signatures beyond
    matching all overloads sharing the same name and parent.
  - Declarations nested inside arbitrary call-expression arguments (e.g.
    callbacks passed directly to ``foo(() => { ... })``).
  - Semantic/type-checking diagnostics beyond ``sf.parseDiagnostics``.

If ``node`` or the ``typescript`` package is unavailable, both operations fail
explicitly rather than falling back to approximate parsing or unvalidated edits.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Set

from mcp_win_stdio.explorer.parsers import SymbolMatch, normalize_line_endings

_TS_AST_SCRIPT = r"""
const fs = require("fs");
const path = require("path");

const mode = process.argv[1]; // "validate" | "find"
const tsPath = process.argv[2];
const fileName = process.argv[3] || "file.ts";

let ts;
try {
  ts = tsPath ? require(tsPath) : require("typescript");
} catch (err) {
  process.stdout.write(JSON.stringify({ unavailable: true, error: String(err) }));
  process.exit(0);
}

const source = fs.readFileSync(0, "utf8");
const ext = path.extname(fileName).toLowerCase();
const scriptKind =
  ext === ".tsx" ? ts.ScriptKind.TSX :
  ext === ".jsx" ? ts.ScriptKind.JSX :
  (ext === ".js" || ext === ".mjs" || ext === ".cjs") ? ts.ScriptKind.JS :
  ts.ScriptKind.TS;

const sf = ts.createSourceFile(fileName, source, ts.ScriptTarget.Latest, true, scriptKind);
const diagnostics = (sf.parseDiagnostics || []).map((d) => {
  const pos = typeof d.start === "number"
    ? sf.getLineAndCharacterOfPosition(d.start)
    : { line: 0, character: 0 };
  return {
    code: d.code,
    line: pos.line + 1,
    column: pos.character + 1,
    message: ts.flattenDiagnosticMessageText(d.messageText, " "),
  };
});

if (mode === "validate") {
  process.stdout.write(JSON.stringify({ unavailable: false, diagnostics }));
  process.exit(0);
}

const query = JSON.parse(process.argv[4] || "{}");
const targetName = query.symbol_name;
const targetType = query.symbol_type || "any";
const targetParent = query.parent === undefined ? null : query.parent;
const includeDecorators = query.include_decorators !== false;

function getDecorators(node) {
  if (typeof ts.canHaveDecorators === "function" && ts.canHaveDecorators(node)) {
    return ts.getDecorators(node) || [];
  }
  return node.decorators || [];
}

function getModifiers(node) {
  if (typeof ts.canHaveModifiers === "function" && ts.canHaveModifiers(node)) {
    return ts.getModifiers(node) || [];
  }
  return (node.modifiers || []).filter((m) => !ts.isDecorator || !ts.isDecorator(m));
}

function getNameText(nameNode) {
  if (!nameNode) return null;
  if (ts.isIdentifier(nameNode) || ts.isStringLiteral(nameNode) || ts.isNumericLiteral(nameNode)) {
    return nameNode.text;
  }
  if (ts.isPrivateIdentifier && ts.isPrivateIdentifier(nameNode)) {
    return nameNode.text;
  }
  return null;
}

function parentMatches(parentChain) {
  if (targetParent === null) return true;
  if (parentChain.length === 0) return false;
  return parentChain[parentChain.length - 1] === targetParent || parentChain.join(".") === targetParent;
}

function getNodeStart(node, includeDec) {
  const decorators = getDecorators(node);
  const hasDec = decorators.length > 0;
  if (includeDec || !hasDec) {
    return { start: node.getStart(sf), hasDec };
  }
  // Skip decorator tokens and begin at the first non-decorator modifier or keyword/name.
  const mods = getModifiers(node).filter((m) => !ts.isDecorator || !ts.isDecorator(m));
  if (mods.length > 0) {
    return { start: mods[0].getStart(sf), hasDec };
  }
  const children = node.getChildren(sf);
  for (const child of children) {
    if (child.kind === ts.SyntaxKind.SyntaxList) {
      for (const sub of child.getChildren(sf)) {
        if (!ts.isDecorator || !ts.isDecorator(sub)) {
          return { start: sub.getStart(sf), hasDec };
        }
      }
      continue;
    }
    if (!ts.isDecorator || !ts.isDecorator(child)) {
      return { start: child.getStart(sf), hasDec };
    }
  }
  return { start: node.getStart(sf), hasDec };
}

function lineIndentAt(offset) {
  const lineStart = source.lastIndexOf("\n", Math.max(0, offset - 1)) + 1;
  const prefix = source.slice(lineStart, offset);
  const trimmed = prefix.replace(/^[ \t]*/, "");
  return prefix.slice(0, prefix.length - trimmed.length);
}

const surrogatePairStarts = [];
for (let i = 0; i < source.length - 1; i++) {
  const c1 = source.charCodeAt(i);
  if (c1 >= 0xD800 && c1 <= 0xDBFF) {
    const c2 = source.charCodeAt(i + 1);
    if (c2 >= 0xDC00 && c2 <= 0xDFFF) {
      surrogatePairStarts.push(i);
      i++; // Skip paired low surrogate.
    }
  }
}

function utf16ToCodePointOffset(utf16Offset) {
  if (surrogatePairStarts.length === 0) return utf16Offset;
  let lo = 0;
  let hi = surrogatePairStarts.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (surrogatePairStarts[mid] < utf16Offset) {
      lo = mid + 1;
    } else {
      hi = mid;
    }
  }
  return utf16Offset - lo;
}

const matches = [];

function visitVariableDeclarationList(declList, fullSpanNode, parentChain) {
  const decls = declList.declarations;
  for (const decl of decls) {
    const name = getNameText(decl.name);
    if (!name) continue;
    const init = decl.initializer;
    const isFn = !!init && (ts.isArrowFunction(init) || ts.isFunctionExpression(init));
    const actualType = isFn ? "function" : "variable";
    const spanNode = decls.length === 1 ? fullSpanNode : decl;
    emit(name, actualType, spanNode, spanNode, parentChain);
    if (init) {
      visit(init, [...parentChain, name]);
    }
  }
}

function emit(name, actualType, spanNode, decNode, parentChain, allowTypes) {
  if (name !== targetName) return;
  const okType = targetType === "any" || targetType === actualType || (allowTypes && allowTypes.includes(targetType));
  if (!okType) return;
  if (!parentMatches(parentChain)) return;

  const { start, hasDec } = getNodeStart(decNode || spanNode, includeDecorators);
  const end = spanNode.getEnd();
  const sPos = sf.getLineAndCharacterOfPosition(start);
  const ePos = sf.getLineAndCharacterOfPosition(Math.max(start, end - 1));

  matches.push({
    name,
    symbol_type: actualType,
    parent: parentChain.length > 0 ? parentChain.join(".") : null,
    start_offset: utf16ToCodePointOffset(start),
    end_offset: utf16ToCodePointOffset(end),
    start_line: sPos.line + 1,
    end_line: ePos.line + 1,
    indent: lineIndentAt(start),
    has_decorators: hasDec,
    language: "typescript",
  });
}

function visit(node, parentChain) {
  if (!node) return;

  if (ts.isClassDeclaration(node) || ts.isClassExpression(node)) {
    const name = getNameText(node.name);
    if (ts.isClassDeclaration(node) && name) {
      emit(name, "class", node, node, parentChain);
    }
    const nextParent = name ? [...parentChain, name] : parentChain;
    node.members.forEach((m) => visit(m, nextParent));
    return;
  }

  if (ts.isInterfaceDeclaration(node)) {
    const name = getNameText(node.name);
    if (name) {
      emit(name, "interface", node, node, parentChain);
    }
    const nextParent = name ? [...parentChain, name] : parentChain;
    node.members.forEach((m) => visit(m, nextParent));
    return;
  }

  if (ts.isTypeAliasDeclaration(node)) {
    const name = getNameText(node.name);
    if (name) {
      emit(name, "type_alias", node, node, parentChain);
    }
    return;
  }

  if (ts.isModuleDeclaration(node)) {
    const name = getNameText(node.name);
    const nextParent = name ? [...parentChain, name] : parentChain;
    if (node.body) {
      if (ts.isModuleBlock(node.body)) {
        node.body.statements.forEach((s) => visit(s, nextParent));
      } else {
        visit(node.body, nextParent);
      }
    }
    return;
  }

  if (ts.isFunctionDeclaration(node)) {
    const name = getNameText(node.name);
    if (name) {
      emit(name, "function", node, node, parentChain);
    }
    const nextParent = name ? [...parentChain, name] : parentChain;
    if (node.body) {
      visit(node.body, nextParent);
    }
    return;
  }

  if (ts.isMethodDeclaration(node) || ts.isMethodSignature(node)) {
    const name = getNameText(node.name);
    if (name) {
      emit(name, "method", node, node, parentChain);
    }
    if (ts.isMethodDeclaration(node) && node.body) {
      const nextParent = name ? [...parentChain, name] : parentChain;
      visit(node.body, nextParent);
    }
    return;
  }

  if (ts.isGetAccessorDeclaration(node) || ts.isSetAccessorDeclaration(node)) {
    const name = getNameText(node.name);
    if (name) {
      emit(name, "method", node, node, parentChain, ["property"]);
    }
    if (node.body) {
      const nextParent = name ? [...parentChain, name] : parentChain;
      visit(node.body, nextParent);
    }
    return;
  }

  if (ts.isConstructorDeclaration(node)) {
    emit("constructor", "method", node, node, parentChain);
    if (node.body) {
      visit(node.body, [...parentChain, "constructor"]);
    }
    return;
  }

  if (ts.isPropertyDeclaration(node) || ts.isPropertySignature(node)) {
    const name = getNameText(node.name);
    if (name) {
      emit(name, "property", node, node, parentChain);
    }
    if (ts.isPropertyDeclaration(node) && node.initializer) {
      const nextParent = name ? [...parentChain, name] : parentChain;
      visit(node.initializer, nextParent);
    }
    return;
  }

  if (ts.isVariableStatement(node)) {
    visitVariableDeclarationList(node.declarationList, node, parentChain);
    return;
  }

  if (ts.isVariableDeclarationList(node)) {
    visitVariableDeclarationList(node, node, parentChain);
    return;
  }

  if (ts.isArrowFunction(node) || ts.isFunctionExpression(node)) {
    // Binding owner (variable/property/assignment) already emitted this function.
    if (node.body) {
      visit(node.body, parentChain);
    }
    return;
  }

  if (ts.isObjectLiteralExpression(node)) {
    for (const prop of node.properties) {
      if (ts.isPropertyAssignment(prop)) {
        const propName = getNameText(prop.name);
        if (propName) {
          emit(propName, "property", prop, prop, parentChain);
        }
        if (prop.initializer) {
          const nextParent = propName ? [...parentChain, propName] : parentChain;
          visit(prop.initializer, nextParent);
        }
      } else if (ts.isShorthandPropertyAssignment(prop)) {
        const propName = getNameText(prop.name);
        if (propName) {
          emit(propName, "property", prop, prop, parentChain);
        }
      } else if (
        ts.isMethodDeclaration(prop) ||
        ts.isGetAccessorDeclaration(prop) ||
        ts.isSetAccessorDeclaration(prop)
      ) {
        visit(prop, parentChain);
      }
    }
    return;
  }

  if (ts.isBlock(node)) {
    node.statements.forEach((s) => visit(s, parentChain));
    return;
  }

  if (ts.isIfStatement(node)) {
    visit(node.expression, parentChain);
    visit(node.thenStatement, parentChain);
    if (node.elseStatement) visit(node.elseStatement, parentChain);
    return;
  }

  if (ts.isTryStatement(node)) {
    visit(node.tryBlock, parentChain);
    if (node.catchClause) visit(node.catchClause.block, parentChain);
    if (node.finallyBlock) visit(node.finallyBlock, parentChain);
    return;
  }

  if (ts.isForStatement(node)) {
    if (node.initializer) visit(node.initializer, parentChain);
    if (node.condition) visit(node.condition, parentChain);
    if (node.incrementor) visit(node.incrementor, parentChain);
    visit(node.statement, parentChain);
    return;
  }

  if (ts.isForInStatement(node) || ts.isForOfStatement(node)) {
    visit(node.initializer, parentChain);
    visit(node.expression, parentChain);
    visit(node.statement, parentChain);
    return;
  }

  if (ts.isWhileStatement(node) || ts.isDoStatement(node)) {
    visit(node.expression, parentChain);
    visit(node.statement, parentChain);
    return;
  }

  if (ts.isSwitchStatement(node)) {
    visit(node.expression, parentChain);
    node.caseBlock.clauses.forEach((clause) => {
      if (ts.isCaseClause(clause)) visit(clause.expression, parentChain);
      clause.statements.forEach((s) => visit(s, parentChain));
    });
    return;
  }

  if (ts.isReturnStatement(node) || ts.isExpressionStatement(node) || ts.isExportAssignment(node)) {
    if (node.expression) visit(node.expression, parentChain);
    return;
  }

  if (
    ts.isParenthesizedExpression(node) ||
    ts.isAsExpression(node) ||
    ts.isTypeAssertionExpression(node) ||
    (ts.isSatisfiesExpression && ts.isSatisfiesExpression(node))
  ) {
    visit(node.expression, parentChain);
    return;
  }

  if (ts.isSourceFile(node)) {
    node.statements.forEach((s) => visit(s, parentChain));
  }
}

visit(sf, []);
process.stdout.write(JSON.stringify({ unavailable: false, diagnostics, matches }));
"""


def _resolve_typescript_module(file_path: Path) -> Optional[str]:
    """Locate an installed ``typescript`` npm package without mutating the workspace."""
    search_roots: List[Path] = []
    start_dir = file_path.resolve().parent
    search_roots.append(start_dir)
    search_roots.extend(start_dir.parents)

    # Also check ancestor folders of this module (e.g. monorepo website/node_modules/typescript).
    mod_dir = Path(__file__).resolve().parent
    search_roots.extend([mod_dir, *mod_dir.parents])

    seen: Set[Path] = set()
    for root in search_roots:
        if root in seen:
            continue
        seen.add(root)
        for rel in (("node_modules", "typescript"), ("website", "node_modules", "typescript")):
            candidate = root.joinpath(*rel)
            if (candidate / "package.json").is_file():
                return str(candidate)
    return None


def _run_ts_ast(
    mode: str,
    source: str,
    file_path: Path,
    query: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run the TypeScript compiler API helper via Node.js over stdin/stdout."""
    node_exe = shutil.which("node")
    if not node_exe:
        return {
            "unavailable": True,
            "error": (
                "Full TypeScript AST parser unavailable: 'node' executable not found. "
                "Refusing to perform approximate parsing or unvalidated replacement."
            ),
        }

    ts_mod = _resolve_typescript_module(file_path) or ""
    args = [node_exe, "-e", _TS_AST_SCRIPT, mode, ts_mod, str(file_path)]
    if query is not None:
        args.append(json.dumps(query))

    try:
        # Use binary mode so Windows does not translate \r\n -> \r\r\n on stdin/stdout pipes,
        # keeping TypeScript AST character offsets aligned 1:1 with the Python source string.
        proc = subprocess.run(
            args,
            input=source.encode("utf-8"),
            capture_output=True,
            timeout=10,
            check=False,
        )
    except Exception as exc:
        return {
            "unavailable": True,
            "error": (
                "Full TypeScript AST parser unavailable: "
                f"failed to invoke Node TypeScript compiler API ({exc})."
            ),
        }

    stdout_text = proc.stdout.decode("utf-8", errors="replace")
    stderr_text = proc.stderr.decode("utf-8", errors="replace")

    if proc.returncode != 0:
        err_detail = (stderr_text or stdout_text or "").strip()
        return {
            "unavailable": True,
            "error": (
                "TypeScript compiler API helper failed "
                f"(exit {proc.returncode}): {err_detail or 'unknown error'}"
            ),
        }

    try:
        payload = json.loads(stdout_text)
    except json.JSONDecodeError as exc:
        return {
            "unavailable": True,
            "error": f"TypeScript compiler API helper returned invalid JSON: {exc}",
        }

    if payload.get("unavailable"):
        return {
            "unavailable": True,
            "error": (
                "Full TypeScript AST parser unavailable: 'typescript' compiler package "
                "not found. Install 'typescript' or ensure node_modules/typescript is resolvable."
            ),
        }

    return payload


def _template_interior_lines(code: str) -> Set[int]:
    """Return 1-indexed continuation lines inside template literals so indentation stays intact."""
    interior: Set[int] = set()
    n = len(code)
    i = 0
    line = 1
    in_template = False
    template_brace_stack: List[int] = []
    brace_depth = 0

    while i < n:
        ch = code[i]
        nxt = code[i + 1] if i + 1 < n else ""

        if in_template:
            if ch == "\\":
                i += 1
                if i < n and code[i] == "\n":
                    line += 1
                    interior.add(line)
                i += 1
                continue
            if ch == "`":
                in_template = False
                i += 1
                continue
            if ch == "$" and nxt == "{":
                template_brace_stack.append(brace_depth)
                brace_depth += 1
                in_template = False
                i += 2
                continue
            if ch == "\n":
                line += 1
                interior.add(line)
            i += 1
            continue

        if ch == "/" and nxt == "/":
            while i < n and code[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i < n and not (code[i] == "*" and i + 1 < n and code[i + 1] == "/"):
                if code[i] == "\n":
                    line += 1
                i += 1
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n:
                if code[i] == "\\":
                    i += 2
                    continue
                if code[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch == "`":
            in_template = True
            i += 1
            continue
        if ch == "{":
            brace_depth += 1
        elif ch == "}":
            brace_depth = max(0, brace_depth - 1)
            if template_brace_stack and brace_depth == template_brace_stack[-1]:
                template_brace_stack.pop()
                in_template = True
        elif ch == "\n":
            line += 1
        i += 1

    return interior


class TypeScriptSymbolAdapter:
    """Symbol parser adapter for TypeScript/JavaScript using the real TypeScript AST."""

    language: str = "typescript"
    extensions: FrozenSet[str] = frozenset({".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"})

    def find_symbols(
        self,
        source: str,
        file_path: Path,
        symbol_name: str,
        symbol_type: str = "any",
        parent: Optional[str] = None,
        include_decorators: bool = True,
    ) -> List[SymbolMatch]:
        payload = _run_ts_ast(
            mode="find",
            source=source,
            file_path=file_path,
            query={
                "symbol_name": symbol_name,
                "symbol_type": symbol_type,
                "parent": parent,
                "include_decorators": include_decorators,
            },
        )
        if payload.get("unavailable"):
            raise RuntimeError(str(payload.get("error", "TypeScript compiler API unavailable.")))

        diagnostics = payload.get("diagnostics") or []
        if diagnostics:
            first = diagnostics[0]
            raise ValueError(
                f"TypeScript syntax error TS{first.get('code')} at "
                f"line {first.get('line')}, col {first.get('column')}: "
                f"{first.get('message')}"
            )

        raw_matches = payload.get("matches") or []
        return [
            SymbolMatch(
                name=str(m["name"]),
                symbol_type=str(m["symbol_type"]),
                parent=str(m["parent"]) if m.get("parent") is not None else None,
                start_offset=int(m["start_offset"]),
                end_offset=int(m["end_offset"]),
                start_line=int(m["start_line"]),
                end_line=int(m["end_line"]),
                indent=str(m["indent"]),
                has_decorators=bool(m["has_decorators"]),
                language=str(m["language"]),
            )
            for m in raw_matches
        ]

    def validate_syntax(self, source: str, file_path: Path) -> Optional[str]:
        """Validate TypeScript/JavaScript syntax using the TypeScript compiler API."""
        payload = _run_ts_ast(mode="validate", source=source, file_path=file_path)
        if payload.get("unavailable"):
            return str(payload.get("error", "Full TypeScript syntax validation unavailable."))

        diagnostics = payload.get("diagnostics") or []
        if diagnostics:
            first = diagnostics[0]
            return (
                f"TypeScript syntax error TS{first.get('code')} at "
                f"line {first.get('line')}, col {first.get('column')}: "
                f"{first.get('message')}"
            )
        return None

    def format_replacement(
        self,
        new_code: str,
        target_indent: str,
        line_ending: str,
    ) -> str:
        """Conservatively align indentation of ``new_code`` without corrupting template literals."""
        code = normalize_line_endings(new_code, line_ending)
        if not code.strip():
            return code

        interior_lines = _template_interior_lines(code)
        lines = code.splitlines(keepends=True)
        first_idx = 0
        for idx, line in enumerate(lines):
            if line.strip():
                first_idx = idx
                break
        first_line = lines[first_idx]
        first_indent = first_line[: len(first_line) - len(first_line.lstrip(" \t"))]

        out_lines: List[str] = []
        for idx, line in enumerate(lines):
            line_no = idx + 1
            if not line.strip():
                out_lines.append(line)
                continue
            if line_no in interior_lines:
                out_lines.append(line)
                continue
            if first_indent and line.startswith(first_indent):
                stripped_line = line[len(first_indent) :]
            else:
                stripped_line = line

            if idx == first_idx:
                out_lines.append(stripped_line)
            else:
                out_lines.append(target_indent + stripped_line)

        return "".join(out_lines)
