"""Resolve only the shared Python modules consumed by an independent package."""

import ast
import io
from pathlib import Path
import tokenize


def _is_plugin_shared_import(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.ImportFrom)
        and node.level == 2
        and (node.module or "").startswith("_shared.")
    )


def shared_imports(source: str, *, inside_shared: bool = False) -> set[str]:
    modules = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ImportFrom):
            continue
        if _is_plugin_shared_import(node):
            modules.add(node.module.removeprefix("_shared.").split(".")[0])
        elif inside_shared and node.level == 1 and node.module:
            modules.add(node.module.split(".")[0])
    return modules


def rewrite_shared_imports(source: str) -> str:
    """Keep formatting and rewrite real imports at any indentation."""
    lines = source.splitlines(keepends=True)
    imports = {
        (node.lineno, len(lines[node.lineno - 1].encode()[:node.col_offset].decode()))
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom) and _is_plugin_shared_import(node)
    }
    tokens = iter(tokenize.generate_tokens(io.StringIO(source).readline))
    dots = []
    for token in tokens:
        if token.start in imports:
            dots.append(next(tokens).start)
    for row, column in reversed(dots):
        line = lines[row - 1]
        separator = " " if line[:column].endswith("from") else ""
        lines[row - 1] = line[:column] + separator + line[column + 1:]
    return "".join(lines)


def shared_files(directory: Path, modules: set[str]) -> list[Path]:
    root = directory.parent / "_shared"
    pending = set(modules)
    resolved = set()
    while pending:
        name = pending.pop()
        if name in resolved:
            continue
        if not name.isidentifier():
            raise ValueError("Invalid shared module name")
        path = root / (name + ".py")
        resolved.add(name)
        pending.update(shared_imports(path.read_text(encoding="utf-8"), inside_shared=True))
    return [root / (name + ".py") for name in sorted(resolved)]
