"""Keep code blocks in documentation identical to the source they quote.

A block is written as

    <!-- snippet: src/db.py::check_ident -->
    ```python
    ```

`python tools/sync_doc_snippets.py` fills (or refreshes) every block from the named function, class or method;
`--check` fails when a block no longer matches (the unit test and CI use it), so the guide cannot quietly rot.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = [ROOT / "INSTRUCTION.md"]
BLOCK = re.compile(r"(<!-- snippet: (?P<ref>\S+) -->\n```python\n)(?P<body>.*?)(```)", re.S)


def extract(ref: str) -> str:
    """Source of `path::Symbol` or `path::Class.method`, decorators included, dedented."""
    rel, _, symbol = ref.partition("::")
    source = (ROOT / rel).read_text(encoding="utf-8")
    nodes: list[ast.AST] = list(ast.parse(source).body)
    found: ast.AST | None = None
    for part in symbol.split("."):
        found = next(
            (
                n
                for n in nodes
                if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and n.name == part
            ),
            None,
        )
        if found is None:
            raise LookupError(f"{ref}: cannot find {part!r}")
        nodes = list(getattr(found, "body", []))
    assert isinstance(found, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    start = min([found.lineno, *(d.lineno for d in found.decorator_list)])
    lines = source.splitlines()[start - 1 : found.end_lineno]
    return textwrap.dedent("\n".join(lines)).rstrip() + "\n"


def sync(path: Path, write: bool) -> list[str]:
    """Returns the refs whose block is out of date (and rewrites them when `write`)."""
    text = path.read_text(encoding="utf-8")
    stale: list[str] = []

    def replace(m: re.Match[str]) -> str:
        want = extract(m["ref"])
        if m["body"] != want:
            stale.append(m["ref"])
        return m[1] + want + m[4]

    new = BLOCK.sub(replace, text)
    if write and new != text:
        path.write_text(new, encoding="utf-8")
    return stale


def count_blocks(path: Path) -> int:
    return len(BLOCK.findall(path.read_text(encoding="utf-8")))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="fail instead of rewriting")
    args = ap.parse_args(argv)
    bad = 0
    for doc in DOCS:
        if not doc.exists():
            continue
        stale = sync(doc, write=not args.check)
        n = count_blocks(doc)
        if args.check and stale:
            print(f"{doc.name}: {len(stale)} stale snippet(s): {', '.join(stale)}", file=sys.stderr)
            bad = 1
        else:
            print(f"{doc.name}: {n} snippets {'in sync' if args.check else 'synced'}")
    return bad


if __name__ == "__main__":
    raise SystemExit(main())
