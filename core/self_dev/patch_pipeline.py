"""
MILO Core Self-Development — Isolated Patch Preparation & Static Verification Pipeline (M10).

Reuses MILO's existing governance and persistence primitives
(`FounderApprovalGate`, `FounderAttentionQueue`, `OSIsolationManager`, `TaskStore`,
`PromotionJournal.compute_sha256`, `core.paths`) to stage approved patches inside a
disposable snapshot, generate diffs and SHA-256 manifests, run AST/compile-only static
verification, enforce the OS-isolation gate before running generated tests, and pause
for final founder sign-off.

Security invariants:
- Never modifies trusted dev source or E:\\MILO production files during staging.
- Rejects `..` traversal, Windows NTFS junctions/reparse points, symlinks, NUL bytes,
  and external paths.
- Never executes shell commands or generated/model-authored code on the host when no
  verified OS container/VM isolation boundary is present.
"""

from __future__ import annotations

import ast
import difflib
import json
import logging
import os
import re
import stat
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..antigravity import sanitize_text
from ..paths import ACTIVE_WORKSPACE_ROOT, assert_dev_path_contained, is_production_root, is_within_directory
from ..task_store import TaskState, TaskStore
from .attention import AttentionCategory, FounderAttentionQueue
from .gate import FounderApprovalGate, cross_process_file_lock
from .isolation import OSIsolationManager, SandboxSecurityError
from .models import IsolationMode, ProposalStatus, SelfDevProposal
from .promotion import SafePromotionManager, compute_sha256

logger = logging.getLogger("milo.self_dev.patch_pipeline")

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,95}$")


class PatchPipelineError(Exception):
    """Base error for isolated patch pipeline failures."""


class PatchApprovalRequiredError(PatchPipelineError):
    """Raised when a proposal lacks explicit founder approval."""


class PatchValidationError(PatchPipelineError):
    """Raised when target paths, symlinks/junctions, diffs, or static checks fail."""


def _is_reparse_or_symlink(path: Path) -> bool:
    """Return True if path is a symlink or Windows NTFS junction / reparse point."""
    try:
        if path.is_symlink():
            return True
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            return True
        file_attrs = getattr(st, "st_file_attributes", 0)
        if file_attrs & 0x0400:  # FILE_ATTRIBUTE_REPARSE_POINT (junctions, symlinks)
            return True
    except FileNotFoundError:
        return False
    return False


def _validate_relative_target_path(rel_path: str) -> str:
    """Strictly validate a proposal target path as a safe repository-relative path."""
    raw = str(rel_path or "").strip()
    if not raw:
        raise PatchValidationError("Target path must not be empty.")
    if "\x00" in raw:
        raise PatchValidationError("Target path contains illegal NUL byte.")
    norm = raw.replace("\\", "/")
    if norm.startswith("/") or norm.startswith("~") or ":" in norm:
        raise PatchValidationError(f"Absolute or drive-qualified target path forbidden: '{rel_path}'")
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise PatchValidationError(f"Path traversal segments forbidden in target path: '{rel_path}'")
    joined = "/".join(parts)
    allowed_exact_site_targets = frozenset({
        "data/site_builds/dist/index.html",
        "data/site_builds/dist/styles.css",
        "data/site_builds/dist/app.js",
    })
    allowed_roots = ("core/", "tests/", "scripts/", "config/")
    if not joined.startswith(allowed_roots) and joined not in allowed_exact_site_targets:
        raise PatchValidationError(
            f"Target path '{joined}' must reside under one of {allowed_roots}."
        )
    return joined


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


def _apply_unified_diff_text(original: str, diff_text: str) -> str:
    """Pure-Python deterministic unified diff hunk applicator (zero shell calls)."""
    orig_lines = original.splitlines(keepends=True)
    diff_lines = diff_text.splitlines(keepends=True)
    out_lines: List[str] = []
    idx = 0
    i = 0
    saw_hunk = False
    hunk_header_re = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

    while i < len(diff_lines):
        line = diff_lines[i]
        if line.startswith("--- ") or line.startswith("+++ "):
            i += 1
            continue
        m = hunk_header_re.match(line)
        if not m:
            i += 1
            continue

        saw_hunk = True
        old_start = max(1, int(m.group(1))) - 1
        if old_start < idx or old_start > len(orig_lines):
            raise PatchValidationError(
                f"Unified diff hunk offset {old_start + 1} invalid for {len(orig_lines)}-line file."
            )
        out_lines.extend(orig_lines[idx:old_start])
        idx = old_start
        i += 1

        while i < len(diff_lines):
            hline = diff_lines[i]
            if hunk_header_re.match(hline):
                break
            if hline.startswith("\\ No newline at end of file"):
                i += 1
                continue
            prefix = hline[:1]
            body = hline[1:]
            if prefix == " ":
                if idx >= len(orig_lines) or orig_lines[idx].rstrip("\r\n") != body.rstrip("\r\n"):
                    raise PatchValidationError(
                        f"Unified diff context mismatch near line {idx + 1}."
                    )
                out_lines.append(orig_lines[idx])
                idx += 1
            elif prefix == "-":
                if idx >= len(orig_lines) or orig_lines[idx].rstrip("\r\n") != body.rstrip("\r\n"):
                    raise PatchValidationError(
                        f"Unified diff removal mismatch near line {idx + 1}."
                    )
                idx += 1
            elif prefix == "+":
                out_lines.append(body if body.endswith(("\n", "\r")) else f"{body}\n")
            else:
                raise PatchValidationError(f"Invalid unified diff hunk line prefix: {hline!r}")
            i += 1

    if not saw_hunk:
        raise PatchValidationError("Unified diff contained no valid @@ hunks.")
    out_lines.extend(orig_lines[idx:])
    return "".join(out_lines)


def _apply_python_snippet(original: str, snippet: str, rel_path: str) -> str:
    """
    Deterministically insert an indented class method or top-level function snippet
    into an existing Python module without executing code.
    """
    stripped = snippet.strip("\r\n")
    if not stripped.strip():
        raise PatchValidationError(f"Empty snippet for '{rel_path}'.")

    try:
        tree = ast.parse(original, filename=rel_path)
    except SyntaxError as exc:
        raise PatchValidationError(f"Existing target '{rel_path}' is invalid Python: {exc}") from exc

    # 1. Check if snippet replaces an existing function / endpoint (top-level or nested)
    fn_match = re.search(r"(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", stripped)
    if fn_match:
        fn_name = fn_match.group(1)
        target_node = next(
            (n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == fn_name),
            None,
        )
        if target_node is not None:
            start_line = target_node.lineno
            if target_node.decorator_list:
                start_line = min(d.lineno for d in target_node.decorator_list)
            end_line = getattr(target_node, "end_lineno", target_node.lineno)
            lines = original.splitlines(keepends=True)
            lead = lines[start_line - 1][: len(lines[start_line - 1]) - len(lines[start_line - 1].lstrip())]
            repl_lines = []
            for sl in stripped.splitlines(keepends=True):
                repl_lines.append(sl if sl.startswith(lead) else lead + sl)
            replacement = "".join(repl_lines)
            if not replacement.endswith("\n"):
                replacement += "\n"
            return "".join(lines[: start_line - 1]) + replacement + "".join(lines[end_line:])

    # 2. Check if snippet adds fields / annotations to a dataclass or class
    field_match = re.search(r"^\s{4}([A-Za-z_][A-Za-z0-9_]*)\s*:", stripped, re.M)
    if field_match and not stripped.startswith(("    def ", "    async def ")) and not re.search(r"^\s{4}(?:async\s+)?def\s+", stripped, re.M):
        class_nodes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
        if not class_nodes:
            raise PatchValidationError(f"Indented field snippet for '{rel_path}' has no target class definition.")
        target_cls = None
        for c in class_nodes:
            if "report" in c.name.lower() or c.name in stripped:
                target_cls = c
                break
        if target_cls is None:
            target_cls = class_nodes[0] if len(class_nodes) == 1 else class_nodes[-1]

        lines = original.splitlines(keepends=True)
        last_field_line = target_cls.lineno
        for item in target_cls.body:
            if isinstance(item, (ast.AnnAssign, ast.Assign, ast.Expr)):
                last_field_line = getattr(item, "end_lineno", item.lineno)
        block = stripped if stripped.endswith("\n") else stripped + "\n"
        return "".join(lines[:last_field_line]) + block + "".join(lines[last_field_line:])

    # 3. Indented method addition into last class in file
    if snippet.startswith(("    def ", "    async def ", "    @")):
        class_nodes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
        if not class_nodes:
            raise PatchValidationError(
                f"Indented method snippet for '{rel_path}' has no target class definition."
            )
        target_cls = class_nodes[-1]
        method_match = re.search(r"^\s{4}(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", stripped, re.M)
        if not method_match:
            raise PatchValidationError(f"Cannot identify method name in snippet for '{rel_path}'.")
        method_name = method_match.group(1)
        existing_methods = {
            n.name for n in target_cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        if method_name in existing_methods:
            raise PatchValidationError(
                f"Method '{target_cls.name}.{method_name}' already exists in '{rel_path}'."
            )

        lines = original.splitlines(keepends=True)
        insert_at = int(getattr(target_cls, "end_lineno", len(lines)))
        block = ("\n" if insert_at > 0 and not lines[insert_at - 1].endswith("\n") else "")
        block += "\n" + stripped + "\n"
        return "".join(lines[:insert_at]) + block + "".join(lines[insert_at:])

    # 4. Top-level function/test or module snippet addition (imports + functions)
    if not stripped.startswith("    "):
        try:
            snippet_tree = ast.parse(stripped)
            has_defs_or_imports = any(
                isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Import, ast.ImportFrom, ast.ClassDef))
                for n in snippet_tree.body
            )
            if has_defs_or_imports:
                existing_top = {
                    n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                }
                for n in snippet_tree.body:
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in existing_top:
                        raise PatchValidationError(
                            f"Top-level function '{n.name}' already exists in '{rel_path}'."
                        )
                sep = "\n\n" if original.endswith("\n") else "\n\n\n"
                return original.rstrip("\r\n") + sep + stripped + "\n"
        except SyntaxError:
            pass

    raise PatchValidationError(
        f"Unsupported patch format for '{rel_path}'. Expected unified diff or bounded Python method/function snippet."
    )


def _ast_node_matches_name(node: ast.AST, name: str) -> bool:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return node.name == name
    if isinstance(node, ast.Assign):
        return any(isinstance(t, ast.Name) and t.id == name for t in node.targets)
    if isinstance(node, ast.AnnAssign):
        return isinstance(node.target, ast.Name) and node.target.id == name
    return False


def _resolve_ast_symbol_ownership(source: str, symbol_spec: str) -> bool:
    """
    Verify symbol ownership in parsed Python AST.

    - Qualified names like `ClassName.method_name` require `ClassName` to exist in AST and
      directly own child definition `method_name` (rejects substring hits or methods on unrelated classes).
    - Unqualified names like `pong` require a matching AST definition (class, function, method, or binding)
      in the resulting module.
    """
    clean = str(symbol_spec or "").strip()
    if not clean:
        return True
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False

    parts = [p.strip() for p in clean.split(".") if p.strip()]
    if not parts:
        return False

    if len(parts) == 1:
        target = parts[0]
        return any(_ast_node_matches_name(node, target) for node in ast.walk(tree))

    def _find_chain(body: Sequence[ast.stmt], remaining: List[str]) -> bool:
        head = remaining[0]
        if len(remaining) == 1:
            return any(_ast_node_matches_name(stmt, head) for stmt in body)
        for stmt in body:
            if isinstance(stmt, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name == head:
                if _find_chain(stmt.body, remaining[1:]):
                    return True
        return False

    # Allow top-level or nested owner chain anywhere inside module scopes
    if _find_chain(tree.body, parts):
        return True
    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == parts[0]:
            if _find_chain(node.body, parts[1:]):
                return True
    return False


def _span_contains(node: ast.AST, start_line: int, end_line: int) -> bool:
    n_start = int(getattr(node, "lineno", 0))
    n_end = int(getattr(node, "end_lineno", n_start))
    return n_start <= start_line and end_line <= n_end


def _span_overlaps(node: ast.AST, start_line: int, end_line: int) -> bool:
    n_start = int(getattr(node, "lineno", 0))
    n_end = int(getattr(node, "end_lineno", n_start))
    return not (n_end < start_line or n_start > end_line)


def _find_direct_member(body: Sequence[ast.stmt], name: str) -> Optional[ast.stmt]:
    for stmt in body:
        if _ast_node_matches_name(stmt, name):
            return stmt
    return None


def _stmt_identity_signature(stmt: ast.stmt, idx: int) -> tuple[str, Any]:
    if isinstance(stmt, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        return ("def", stmt.name)
    if isinstance(stmt, ast.Assign):
        targets = tuple(t.id for t in stmt.targets if isinstance(t, ast.Name))
        if targets:
            return ("assign", targets)
    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
        return ("annassign", stmt.target.id)
    return ("stmt", idx, ast.dump(stmt, include_attributes=False))


def _verify_body_siblings_unchanged(
    orig_body: Sequence[ast.stmt],
    new_body: Sequence[ast.stmt],
    *,
    allowed_names: set[str],
    repl_start_line: int,
    repl_end_line: int,
    allow_new_method: bool,
    sym: str,
    rel_path: str,
) -> List[ast.stmt]:
    """Ensure zero unrelated sibling/module AST changes and collect explicitly newly added definitions."""
    orig_by_def: Dict[str, ast.stmt] = {}
    orig_non_defs: List[str] = []
    for s in orig_body:
        if isinstance(s, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            orig_by_def[s.name] = s
        else:
            orig_non_defs.append(ast.dump(s, include_attributes=False))

    new_by_def: Dict[str, ast.stmt] = {}
    new_non_defs: List[str] = []
    for s in new_body:
        if isinstance(s, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            new_by_def[s.name] = s
        else:
            new_non_defs.append(ast.dump(s, include_attributes=False))

    if orig_non_defs != new_non_defs:
        raise PatchValidationError(
            f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}': unrelated module/class statements changed."
        )

    for name, o_node in orig_by_def.items():
        n_node = new_by_def.get(name)
        if n_node is None:
            raise PatchValidationError(
                f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}': removed existing symbol '{name}'."
            )
        if name not in allowed_names:
            if ast.dump(o_node, include_attributes=False) != ast.dump(n_node, include_attributes=False):
                raise PatchValidationError(
                    f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}': modified unrelated sibling '{name}'."
                )

    added_defs: List[ast.stmt] = []
    for name, n_node in new_by_def.items():
        if name not in orig_by_def:
            if not allow_new_method or not isinstance(n_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                raise PatchValidationError(
                    f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}': unexpected new definition '{name}'."
                )
            if not _span_overlaps(n_node, repl_start_line, repl_end_line):
                raise PatchValidationError(
                    f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}': new method '{name}' outside changed span."
                )
            added_defs.append(n_node)
    return added_defs


def _verify_python_ast_ownership(
    original: str,
    result_text: str,
    *,
    anchor_start_line: int,
    anchor_end_line: int,
    repl_start_line: int,
    repl_end_line: int,
    sym: str,
    rel_path: str,
) -> None:
    """Enforce exact qualified AST ownership of anchor span and resulting edits without blind leaf substrings."""
    try:
        orig_tree = ast.parse(original, filename=rel_path)
        new_tree = ast.parse(result_text, filename=rel_path)
    except SyntaxError as exc:
        raise PatchValidationError(
            f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}': {exc}"
        ) from exc

    parts = [p.strip() for p in sym.split(".") if p.strip()]
    if not parts or not _resolve_ast_symbol_ownership(result_text, sym):
        raise PatchValidationError(
            f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}'."
        )

    if len(parts) >= 2:
        # Resolve exact owner chain from module root
        orig_cur: Sequence[ast.stmt] = orig_tree.body
        new_cur: Sequence[ast.stmt] = new_tree.body
        orig_owner: Optional[ast.AST] = None
        new_owner: Optional[ast.AST] = None
        for owner_part in parts[:-1]:
            o_cand = _find_direct_member(orig_cur, owner_part)
            n_cand = _find_direct_member(new_cur, owner_part)
            if not isinstance(o_cand, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) or not isinstance(
                n_cand, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
            ):
                raise PatchValidationError(
                    f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}'."
                )
            orig_owner = o_cand
            new_owner = n_cand
            orig_cur = o_cand.body
            new_cur = n_cand.body

        assert orig_owner is not None and new_owner is not None
        root_cls = parts[0]
        leaf = parts[-1]
        _verify_body_siblings_unchanged(
            orig_tree.body,
            new_tree.body,
            allowed_names={root_cls},
            repl_start_line=repl_start_line,
            repl_end_line=repl_end_line,
            allow_new_method=False,
            sym=sym,
            rel_path=rel_path,
        )
        orig_leaf = _find_direct_member(orig_owner.body, leaf)
        new_leaf = _find_direct_member(new_owner.body, leaf)
        if new_leaf is None:
            raise PatchValidationError(
                f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}'."
            )
        if orig_leaf is not None:
            if not _span_contains(orig_leaf, anchor_start_line, anchor_end_line):
                raise PatchValidationError(
                    f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}': anchor outside target span."
                )
        else:
            if not _span_contains(orig_owner, anchor_start_line, anchor_end_line):
                raise PatchValidationError(
                    f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}': anchor outside owning class '{orig_owner.name}'."
                )
            if not _span_overlaps(new_leaf, repl_start_line, repl_end_line):
                raise PatchValidationError(
                    f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}'."
                )

        added = _verify_body_siblings_unchanged(
            orig_owner.body,
            new_owner.body,
            allowed_names={leaf},
            repl_start_line=repl_start_line,
            repl_end_line=repl_end_line,
            allow_new_method=isinstance(new_owner, ast.ClassDef),
            sym=sym,
            rel_path=rel_path,
        )
        if len(added) > 1 or (orig_leaf is None and [a.name for a in added if hasattr(a, "name")] != [leaf]):
            raise PatchValidationError(
                f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}': ambiguous or unrequested definitions."
            )
        return

    # Single-part target symbol: top-level definition or unique direct class method
    target_name = parts[0]
    orig_top = _find_direct_member(orig_tree.body, target_name)
    new_top = _find_direct_member(new_tree.body, target_name)
    if new_top is not None:
        if orig_top is not None and not _span_contains(orig_top, anchor_start_line, anchor_end_line):
            raise PatchValidationError(
                f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}': anchor outside target span."
            )
        if not _span_overlaps(new_top, repl_start_line, repl_end_line):
            raise PatchValidationError(
                f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}'."
            )
        _verify_body_siblings_unchanged(
            orig_tree.body,
            new_tree.body,
            allowed_names={target_name},
            repl_start_line=repl_start_line,
            repl_end_line=repl_end_line,
            allow_new_method=(orig_top is None and isinstance(new_top, (ast.FunctionDef, ast.AsyncFunctionDef))),
            sym=sym,
            rel_path=rel_path,
        )
        return

    # Check single-part method inside an existing top-level class
    owning_cls_names = [
        cls.name
        for cls in new_tree.body
        if isinstance(cls, ast.ClassDef)
        and _find_direct_member(cls.body, target_name) is not None
        and _span_overlaps(_find_direct_member(cls.body, target_name), repl_start_line, repl_end_line)  # type: ignore[arg-type]
    ]
    if len(owning_cls_names) != 1:
        raise PatchValidationError(
            f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}'."
        )
    cls_name = owning_cls_names[0]
    orig_cls = _find_direct_member(orig_tree.body, cls_name)
    new_cls = _find_direct_member(new_tree.body, cls_name)
    if not isinstance(orig_cls, ast.ClassDef) or not isinstance(new_cls, ast.ClassDef):
        raise PatchValidationError(
            f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}'."
        )
    orig_m = _find_direct_member(orig_cls.body, target_name)
    anchor_owner = orig_m if orig_m is not None else orig_cls
    if not _span_contains(anchor_owner, anchor_start_line, anchor_end_line):
        raise PatchValidationError(
            f"AST ownership verification failed for target symbol '{sym}' in '{rel_path}': anchor outside owning scope."
        )
    _verify_body_siblings_unchanged(
        orig_tree.body,
        new_tree.body,
        allowed_names={cls_name},
        repl_start_line=repl_start_line,
        repl_end_line=repl_end_line,
        allow_new_method=False,
        sym=sym,
        rel_path=rel_path,
    )
    _verify_body_siblings_unchanged(
        orig_cls.body,
        new_cls.body,
        allowed_names={target_name},
        repl_start_line=repl_start_line,
        repl_end_line=repl_end_line,
        allow_new_method=True,
        sym=sym,
        rel_path=rel_path,
    )


def _apply_structured_edit_spec(
    original: str,
    spec: Dict[str, Any],
    rel_path: str,
    baseline_sha: str,
) -> str:
    """Apply an explicit source-anchored structured edit contract without heuristic guessing."""
    op = str(spec.get("operation") or "").strip()
    if op not in ("create_file", "replace_anchor"):
        raise PatchValidationError(f"Unsupported structured edit operation {op!r} for '{rel_path}'.")
    existing_flag = spec.get("existing_file")
    if type(existing_flag) is not bool:
        raise PatchValidationError(f"Structured edit for '{rel_path}' requires boolean 'existing_file'.")
    is_absent = baseline_sha == "__ABSENT__"
    if existing_flag and is_absent:
        raise PatchValidationError(f"Structured edit expects existing file '{rel_path}', but file is absent.")
    if (not existing_flag) and (not is_absent):
        raise PatchValidationError(f"Structured edit expects new file '{rel_path}', but file already exists.")

    exp_sha = spec.get("baseline_sha256")
    if not isinstance(exp_sha, str) or exp_sha != baseline_sha:
        raise PatchValidationError(
            f"Baseline SHA-256 mismatch for '{rel_path}': expected {exp_sha}, got {baseline_sha}."
        )

    if op == "create_file":
        if not is_absent:
            raise PatchValidationError(f"create_file cannot overwrite existing file '{rel_path}'.")
        content = spec.get("content")
        if not isinstance(content, str) or not content.strip():
            raise PatchValidationError(f"create_file for '{rel_path}' requires non-empty string 'content'.")
        return content

    if is_absent:
        raise PatchValidationError(f"replace_anchor requires an existing file '{rel_path}'.")
    anchor = spec.get("anchor_text")
    replacement = spec.get("replacement_text")
    if not isinstance(anchor, str) or not anchor or not isinstance(replacement, str):
        raise PatchValidationError(f"replace_anchor for '{rel_path}' requires non-empty 'anchor_text' and string 'replacement_text'.")
    count = original.count(anchor)
    if count != 1:
        raise PatchValidationError(
            f"Source anchor for '{rel_path}' must match uniquely (found {count} matches)."
        )
    start_idx = original.index(anchor)
    anchor_start_line = original[:start_idx].count("\n") + 1
    anchor_end_line = anchor_start_line + max(0, anchor.rstrip("\r\n").count("\n"))
    result_text = original.replace(anchor, replacement, 1)
    repl_start_line = anchor_start_line
    repl_end_line = repl_start_line + max(0, replacement.rstrip("\r\n").count("\n"))
    target_symbol = spec.get("target_symbol")
    if target_symbol:
        sym = str(target_symbol).strip()
        if rel_path.endswith(".py"):
            _verify_python_ast_ownership(
                original,
                result_text,
                anchor_start_line=anchor_start_line,
                anchor_end_line=anchor_end_line,
                repl_start_line=repl_start_line,
                repl_end_line=repl_end_line,
                sym=sym,
                rel_path=rel_path,
            )
        elif sym not in anchor and sym not in replacement:
            raise PatchValidationError(
                f"Target symbol '{sym}' not found in anchor/replacement for '{rel_path}'."
            )
    return result_text


def _check_static_python(source: str, rel_path: str) -> Dict[str, Any]:
    """Run AST parse, duplicate-symbol verification, and compile-only check (zero execution)."""
    try:
        tree = ast.parse(source, filename=rel_path)
        compile(tree, filename=rel_path, mode="exec")
    except SyntaxError as exc:
        raise PatchValidationError(f"Static syntax/compile check failed for '{rel_path}': {exc}") from exc

    seen_top: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name in seen_top:
                raise PatchValidationError(
                    f"Duplicate top-level definition '{node.name}' in '{rel_path}'."
                )
            seen_top.add(node.name)
            if isinstance(node, ast.ClassDef):
                seen_methods: set[str] = set()
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if item.name in seen_methods:
                            raise PatchValidationError(
                                f"Duplicate method '{node.name}.{item.name}' in '{rel_path}'."
                            )
                        seen_methods.add(item.name)

    return {
        "file": rel_path,
        "ast_valid": True,
        "compile_valid": True,
        "top_level_symbols": len(seen_top),
        "line_count": len(source.splitlines()),
    }


@dataclass
class PatchStagingResult:
    """Structured evidence produced by IsolatedPatchPipeline."""

    staging_id: str
    proposal_id: str
    dry_run_fixture: bool
    status: str
    staging_dir: str
    snapshot_root: str
    diff_bundle_path: str
    manifest_path: str
    bundle_path: str
    target_files: List[str]
    baseline_hashes: Dict[str, str]
    post_hashes: Dict[str, str]
    static_validation: List[Dict[str, Any]]
    isolation_profile: Dict[str, Any]
    test_execution: Dict[str, Any]
    trusted_source_untouched: bool
    usage: Dict[str, Any] = field(default_factory=lambda: {"total_tokens": 0, "usage_source": "zero_model"})

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class IsolatedPatchPipeline:
    """
    M10 isolated patch staging and static verification pipeline.

    Operates strictly on disposable snapshots under `data/patch_staging/`, enforces
    red-line and founder-approval gates, validates path containment + symlink/junction
    rejection, generates unified diffs & SHA-256 manifests, runs AST/compile-only checks,
    and refuses untrusted host test execution when genuine OS isolation is absent.
    """

    SOURCE_SUBTREES = ("core", "tests", "scripts", "config")
    SKIP_DIR_NAMES = {"__pycache__", ".pytest_cache", "backups", "data", ".git", "dev_workspaces"}

    def __init__(
        self,
        workspace_root: str = ACTIVE_WORKSPACE_ROOT,
        gate: Optional[FounderApprovalGate] = None,
        attention_queue: Optional[FounderAttentionQueue] = None,
        isolation_manager: Optional[OSIsolationManager] = None,
        task_store: Optional[TaskStore] = None,
        runtime_cache_dir: Optional[Path] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        if is_production_root(self.workspace_root):
            raise PermissionError(
                f"IsolatedPatchPipeline refuses READ-ONLY production root '{self.workspace_root}'."
            )
        self.gate = gate or FounderApprovalGate(workspace_root=str(self.workspace_root))
        self.attention_queue = attention_queue or FounderAttentionQueue(workspace_root=str(self.workspace_root))
        self.isolation_manager = isolation_manager or OSIsolationManager(
            workspace_root=str(self.workspace_root),
            runtime_cache_dir=runtime_cache_dir,
        )
        self.task_store = task_store or TaskStore(storage_dir=str(self.workspace_root / "data" / "tasks"))
        self.staging_base = (self.workspace_root / "data" / "patch_staging").resolve()
        self.staging_base.mkdir(parents=True, exist_ok=True)

    def preview_proposal(
        self,
        proposal_or_id: SelfDevProposal | str,
        preview_dir: Path,
        *,
        allowed_targets: Optional[List[str]] = None,
        allow_new_files: bool = False,
    ) -> Dict[str, Any]:
        """
        Deterministically validate a proposal and preview its intended diff + static
        syntax checks inside `preview_dir` WITHOUT bypassing `stage_proposal()`'s
        approval gate and WITHOUT mutating trusted dev source or E:\\MILO production.
        """
        if isinstance(proposal_or_id, str):
            pfile = self.gate.proposals_dir / f"{proposal_or_id}.json"
            if not pfile.exists():
                raise FileNotFoundError(f"Proposal '{proposal_or_id}' not found at '{pfile}'.")
            proposal = SelfDevProposal.from_dict(json.loads(pfile.read_text(encoding="utf-8")))
        else:
            proposal = proposal_or_id

        validated_targets = self._validate_proposal_for_staging(proposal, dry_run_fixture=True)
        if allowed_targets is not None:
            normalized_allow = {_validate_relative_target_path(t) for t in allowed_targets}
            disallowed = [t for t in validated_targets if t not in normalized_allow]
            if disallowed:
                raise PatchValidationError(
                    f"Proposal targets {disallowed} exceed allowlisted goal scope {sorted(normalized_allow)}."
                )

        safe_preview_dir = assert_dev_path_contained(preview_dir, self.workspace_root)
        safe_preview_dir.mkdir(parents=True, exist_ok=True)

        norm_diffs: Dict[str, str] = {
            _validate_relative_target_path(k): v for k, v in proposal.diffs.items()
        }
        baseline_hashes: Dict[str, str] = {}
        predicted_hashes: Dict[str, str] = {}
        static_checks: List[Dict[str, Any]] = []
        diff_chunks: List[str] = []

        import hashlib

        for rel in validated_targets:
            src_file = assert_dev_path_contained(self.workspace_root / rel, self.workspace_root)
            if _is_reparse_or_symlink(src_file) or _is_reparse_or_symlink(src_file.parent):
                raise PatchValidationError(f"Source target involves symlink/junction: '{rel}'")
            if not src_file.exists():
                if not allow_new_files:
                    raise PatchValidationError(f"Target file '{rel}' does not exist in workspace.")
                before_text = ""
                baseline_hashes[rel] = "__ABSENT__"
            else:
                before_text = src_file.read_text(encoding="utf-8")
                baseline_hashes[rel] = compute_sha256(src_file)
            after_text, static_res = self._apply_payload_and_check(
                before_text, norm_diffs[rel], rel, baseline_sha=baseline_hashes[rel]
            )
            if static_res is not None:
                static_checks.append(static_res)

            # Red-line check on decoded post-edit content (catches secrets/violations inside JSON specs)
            decoded_prop = SelfDevProposal(
                proposal_id=proposal.proposal_id,
                title=proposal.title,
                description=proposal.description,
                category=proposal.category,
                target_files=[rel],
                diffs={rel: after_text},
                status=proposal.status,
            )
            try:
                self.gate.verify_red_lines(decoded_prop)
            except Exception as red_exc:
                raise PatchValidationError(
                    f"Decoded content red-line violation for '{rel}': {red_exc}"
                ) from red_exc
            if any(tok in after_text for tok in ("ghp_", "github_pat_", "-----BEGIN RSA PRIVATE KEY-----")):
                raise PatchValidationError(
                    f"Decoded content secret/red-line violation for '{rel}'"
                )

            predicted_hashes[rel] = hashlib.sha256(after_text.encode("utf-8")).hexdigest()
            udiff = "".join(
                difflib.unified_diff(
                    before_text.splitlines(keepends=True),
                    after_text.splitlines(keepends=True),
                    fromfile=f"a/{rel}",
                    tofile=f"b/{rel}",
                )
            )
            if udiff:
                diff_chunks.append(udiff)

        preview_diff_path = assert_dev_path_contained(safe_preview_dir / "preview_diff.patch", self.workspace_root)
        preview_diff_path.write_text("\n".join(diff_chunks), encoding="utf-8")

        iso_profile = self.isolation_manager.evaluate_isolation_profile(safe_preview_dir)
        test_execution = {
            "tests_executed": False,
            "status": "SKIPPED_NO_OS_ISOLATION"
            if not iso_profile.is_os_sandbox_active
            else "SANDBOX_PRESENT_MANUAL_DISPATCH_REQUIRED",
            "isolation_mode": iso_profile.mode.value,
            "reason": (
                "Verified OS container/VM isolation is absent on host; model-generated code "
                "execution remains strictly blocked."
            ),
        }

        post_hashes = {}
        for rel in validated_targets:
            p_check = assert_dev_path_contained(self.workspace_root / rel, self.workspace_root)
            post_hashes[rel] = compute_sha256(p_check) if p_check.exists() else "__ABSENT__"
        trusted_untouched = baseline_hashes == post_hashes

        approval_pending = proposal.status != ProposalStatus.APPROVED or not proposal.founder_approved
        summary = {
            "proposal_id": proposal.proposal_id,
            "proposal_status": proposal.status.value,
            "founder_approved": proposal.founder_approved,
            "staging_blocked_by_gate": approval_pending,
            "target_files": validated_targets,
            "baseline_hashes": baseline_hashes,
            "predicted_hashes": predicted_hashes,
            "static_validation": static_checks,
            "isolation_profile": iso_profile.to_dict(),
            "test_execution": test_execution,
            "preview_diff_path": str(preview_diff_path),
            "trusted_source_untouched": trusted_untouched,
            "usage": {"total_tokens": 0, "usage_source": "zero_model"},
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }
        preview_bundle_path = assert_dev_path_contained(
            safe_preview_dir / "preview_bundle.json", self.workspace_root
        )
        _atomic_write_json(preview_bundle_path, summary)
        summary["preview_bundle_path"] = str(preview_bundle_path)
        return summary

    def _validate_proposal_for_staging(
        self,
        proposal: SelfDevProposal,
        *,
        dry_run_fixture: bool = False,
        allowed_targets: Optional[List[str]] = None,
    ) -> List[str]:
        if not SAFE_ID_RE.match(str(proposal.proposal_id or "")):
            raise PatchValidationError(f"Unsafe proposal_id '{proposal.proposal_id}'.")

        self.gate.verify_red_lines(proposal)
        if not proposal.target_files:
            raise PatchValidationError(f"Proposal '{proposal.proposal_id}' declares zero target_files.")

        validated_targets: List[str] = []
        allowed_set = {_validate_relative_target_path(t) for t in allowed_targets} if allowed_targets is not None else None
        for rel in proposal.target_files:
            norm_rel = _validate_relative_target_path(rel)
            if allowed_set is not None and norm_rel not in allowed_set:
                raise PatchValidationError(f"Target path '{norm_rel}' outside scoped allowed_targets {sorted(allowed_set)}.")
            if norm_rel not in validated_targets:
                validated_targets.append(norm_rel)

        # Normalize diff mapping keys and confirm every diff belongs to validated target_files
        if not proposal.diffs:
            raise PatchValidationError(f"Proposal '{proposal.proposal_id}' contains no diffs.")
        for raw_key, diff_val in proposal.diffs.items():
            norm_key = _validate_relative_target_path(raw_key)
            if norm_key not in validated_targets:
                raise PatchValidationError(
                    f"Diff key '{raw_key}' is not declared in proposal.target_files."
                )
            if not isinstance(diff_val, str) or not diff_val.strip():
                raise PatchValidationError(f"Empty/non-string diff content for '{raw_key}'.")
            if "\x00" in diff_val:
                raise PatchValidationError(f"Diff content for '{raw_key}' contains NUL byte.")
            if re.search(r"(?i)e:[/\\]milo", diff_val) and not norm_key.startswith("tests/"):
                raise PatchValidationError(
                    f"Diff content for '{norm_key}' references production path E:\\MILO."
                )

        if not dry_run_fixture:
            if proposal.status != ProposalStatus.APPROVED or not proposal.founder_approved:
                scope = ", ".join(validated_targets)
                self.attention_queue.raise_item(
                    category=AttentionCategory.APPROVAL_REQUIRED,
                    milestone_id=f"PATCH:{proposal.proposal_id}",
                    subtask_id=None,
                    reason=(
                        f"Proposal '{proposal.proposal_id}' ({proposal.title}) awaits founder approval "
                        f"before staging patch to [{scope}]."
                    ),
                    required_action=(
                        f"Review '{proposal.proposal_id}' in data/proposals and approve explicitly before staging."
                    ),
                    evidence_path=str(self.gate.proposals_dir / f"{proposal.proposal_id}.json"),
                )
                raise PatchApprovalRequiredError(
                    f"Proposal '{proposal.proposal_id}' is '{proposal.status.value}' "
                    f"(founder_approved={proposal.founder_approved}); founder approval required."
                )

        return validated_targets

    def _copy_clean_snapshot(self, snapshot_root: Path) -> Dict[str, str]:
        """
        Copy trusted source trees into `snapshot_root` safely (`follow_symlinks=False`),
        rejecting symlinks and Windows NTFS junctions, and return source SHA-256 hashes.
        """
        source_hashes: Dict[str, str] = {}
        snapshot_root.mkdir(parents=True, exist_ok=True)

        for sub in self.SOURCE_SUBTREES:
            src_sub = self.workspace_root / sub
            if not src_sub.exists():
                continue
            if _is_reparse_or_symlink(src_sub):
                raise PatchValidationError(f"Source subtree '{src_sub}' is a symlink/junction (rejected).")

            for cur_root_str, dirnames, filenames in os.walk(src_sub, followlinks=False):
                cur_root = Path(cur_root_str)
                kept_dirs: List[str] = []
                for d in sorted(dirnames):
                    if d.lower() in self.SKIP_DIR_NAMES:
                        continue
                    candidate_dir = cur_root / d
                    if _is_reparse_or_symlink(candidate_dir):
                        raise PatchValidationError(
                            f"Symlink/junction escape rejected during snapshot scan: '{candidate_dir}'"
                        )
                    kept_dirs.append(d)
                dirnames[:] = kept_dirs

                for fname in sorted(filenames):
                    src_file = cur_root / fname
                    if fname.endswith(".pyc") or _is_reparse_or_symlink(src_file):
                        if _is_reparse_or_symlink(src_file):
                            raise PatchValidationError(
                                f"Symlink/junction file rejected during snapshot scan: '{src_file}'"
                            )
                        continue
                    rel = str(src_file.relative_to(self.workspace_root)).replace("\\", "/")
                    dst_file = assert_dev_path_contained(snapshot_root / rel, snapshot_root)
                    dst_file.parent.mkdir(parents=True, exist_ok=True)
                    data = src_file.read_bytes()
                    dst_file.write_bytes(data)
                    import hashlib

                    source_hashes[rel] = hashlib.sha256(data).hexdigest()

        # Ensure an isolated pytest.ini exists inside snapshot so pytest roots strictly in snapshot
        # and never traverses parent directory hierarchy to read protected production E:\MILO\pytest.ini
        snap_ini = snapshot_root / "pytest.ini"
        if not snap_ini.exists():
            base_ini = self.workspace_root / "pytest.ini"
            if base_ini.exists():
                snap_ini.write_text(base_ini.read_text(encoding="utf-8"), encoding="utf-8")
            else:
                snap_ini.write_text("[pytest]\n", encoding="utf-8")

        return source_hashes

    def _hash_trusted_sources(self) -> Dict[str, str]:
        """Compute current SHA-256 hashes of all source files under SOURCE_SUBTREES on workspace_root."""
        hashes: Dict[str, str] = {}
        for sub in self.SOURCE_SUBTREES:
            src_sub = self.workspace_root / sub
            if not src_sub.exists():
                continue
            for cur_root_str, dirnames, filenames in os.walk(src_sub, followlinks=False):
                dirnames[:] = sorted(d for d in dirnames if d.lower() not in self.SKIP_DIR_NAMES)
                cur_root = Path(cur_root_str)
                for fname in sorted(filenames):
                    if fname.endswith(".pyc"):
                        continue
                    fp = cur_root / fname
                    if _is_reparse_or_symlink(fp):
                        continue
                    rel = str(fp.relative_to(self.workspace_root)).replace("\\", "/")
                    hashes[rel] = compute_sha256(fp)
        return hashes

    @staticmethod
    def _verify_source_hashes_unchanged(workspace_root: Path, expected_hashes: Dict[str, str]) -> bool:
        return all(
            (workspace_root / rel).exists() and compute_sha256(workspace_root / rel) == expected_sha
            for rel, expected_sha in expected_hashes.items()
            if is_within_directory(workspace_root / rel, workspace_root)
        )

    @staticmethod
    def _apply_payload_and_check(
        before_text: str, patch_payload: str, rel: str, *, baseline_sha: Optional[str] = None
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        parsed_spec = None
        if isinstance(patch_payload, str) and patch_payload.lstrip().startswith("{"):
            try:
                parsed_spec = json.loads(patch_payload)
            except json.JSONDecodeError:
                pass
        if isinstance(parsed_spec, dict) and "operation" in parsed_spec:
            if baseline_sha is None:
                raise PatchValidationError(f"Structured edit requires verified baseline for '{rel}'.")
            after_text = _apply_structured_edit_spec(before_text, parsed_spec, rel, baseline_sha)
        elif "@@" in patch_payload and ("--- " in patch_payload or "+++ " in patch_payload):
            after_text = _apply_unified_diff_text(before_text, patch_payload)
        else:
            after_text = _apply_python_snippet(before_text, patch_payload, rel)
        static_res = _check_static_python(after_text, rel) if rel.endswith(".py") else None
        return after_text, static_res

    def stage_proposal(
        self,
        proposal_or_id: SelfDevProposal | str,
        *,
        staging_id: Optional[str] = None,
        dry_run_fixture: bool = False,
        run_isolated_tests: bool = False,
        test_targets: Optional[List[str]] = None,
        timeout_seconds: float = 90.0,
        memory_limit_mb: int = 512,
        cpu_cap_percent: int = 50,
        allow_new_files: bool = False,
        allowed_targets: Optional[List[str]] = None,
    ) -> PatchStagingResult:
        """
        Run the isolated patch preparation, static verification, and optional
        Win32 AppContainer + JobObject test execution workflow.
        """
        if isinstance(proposal_or_id, str):
            pfile = self.gate.proposals_dir / f"{proposal_or_id}.json"
            if not pfile.exists():
                raise FileNotFoundError(f"Proposal '{proposal_or_id}' not found at '{pfile}'.")
            proposal = SelfDevProposal.from_dict(json.loads(pfile.read_text(encoding="utf-8")))
        else:
            proposal = proposal_or_id

        validated_targets = self._validate_proposal_for_staging(
            proposal,
            dry_run_fixture=dry_run_fixture,
            allowed_targets=allowed_targets,
        )
        sid = staging_id or f"STAGE-{proposal.proposal_id}"
        if not SAFE_ID_RE.match(sid):
            raise PatchValidationError(f"Unsafe staging_id '{sid}'.")

        staging_dir = assert_dev_path_contained(self.staging_base / sid, self.staging_base)
        staging_dir.mkdir(parents=True, exist_ok=True)
        lock_path = staging_dir / ".staging.lock"

        with cross_process_file_lock(lock_path):
            bundle_path = staging_dir / "patch_bundle.json"
            if bundle_path.exists():
                existing = json.loads(bundle_path.read_text(encoding="utf-8"))
                return PatchStagingResult(**existing)

            snapshot_root = assert_dev_path_contained(staging_dir / "snapshot", staging_dir)
            pre_source_hashes = self._copy_clean_snapshot(snapshot_root)

            # Verify every normalized target inside snapshot & collect baseline hashes
            baseline_texts: Dict[str, str] = {}
            baseline_hashes: Dict[str, str] = {}
            post_hashes: Dict[str, str] = {}
            static_checks: List[Dict[str, Any]] = []
            diff_chunks: List[str] = []

            norm_diffs: Dict[str, str] = {
                _validate_relative_target_path(k): v for k, v in proposal.diffs.items()
            }

            for rel in validated_targets:
                target_in_snap = assert_dev_path_contained(snapshot_root / rel, snapshot_root)
                if _is_reparse_or_symlink(target_in_snap) or _is_reparse_or_symlink(target_in_snap.parent):
                    raise PatchValidationError(f"Target path inside snapshot involves symlink/junction: '{rel}'")
                if not target_in_snap.exists():
                    if not allow_new_files:
                        raise PatchValidationError(
                            f"Target file '{rel}' does not exist in disposable snapshot '{snapshot_root}'."
                        )
                    target_in_snap.parent.mkdir(parents=True, exist_ok=True)
                    before_text = ""
                    baseline_hashes[rel] = "__ABSENT__"
                else:
                    before_text = target_in_snap.read_text(encoding="utf-8")
                    baseline_hashes[rel] = compute_sha256(target_in_snap)
                baseline_texts[rel] = before_text

                after_text, static_res = self._apply_payload_and_check(before_text, norm_diffs[rel], rel, baseline_sha=baseline_hashes[rel])
                if static_res is not None:
                    static_checks.append(static_res)

                target_in_snap.write_text(after_text, encoding="utf-8")
                post_hashes[rel] = compute_sha256(target_in_snap)

                udiff = "".join(
                    difflib.unified_diff(
                        before_text.splitlines(keepends=True),
                        after_text.splitlines(keepends=True),
                        fromfile=f"a/{rel}",
                        tofile=f"b/{rel}",
                    )
                )
                if udiff:
                    diff_chunks.append(udiff)

            diff_bundle_path = staging_dir / "diff_bundle.patch"
            diff_bundle_path.write_text("\n".join(diff_chunks), encoding="utf-8")

            manifest_path = staging_dir / "manifest_sha256.json"
            _atomic_write_json(
                manifest_path,
                {
                    "staging_id": sid,
                    "proposal_id": proposal.proposal_id,
                    "dry_run_fixture": dry_run_fixture,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "target_files": validated_targets,
                    "baseline_hashes": baseline_hashes,
                    "post_hashes": post_hashes,
                },
            )

            iso_profile = self.isolation_manager.evaluate_isolation_profile(
                snapshot_root,
                prefer_appcontainer=bool(run_isolated_tests),
            )
            if run_isolated_tests:
                test_execution, trusted_untouched, stage_status = self._run_sandbox_pytest_for_bundle(
                    staging_dir=staging_dir,
                    snapshot_root=snapshot_root,
                    validated_targets=validated_targets,
                    pre_source_hashes=pre_source_hashes,
                    test_targets=test_targets,
                    timeout_seconds=timeout_seconds,
                    memory_limit_mb=memory_limit_mb,
                    cpu_cap_percent=cpu_cap_percent,
                )
            else:
                if not iso_profile.is_os_sandbox_active:
                    test_execution = {
                        "tests_executed": False,
                        "status": "SKIPPED_NO_OS_ISOLATION",
                        "isolation_mode": iso_profile.mode.value,
                        "reason": (
                            "Verified OS container/VM isolation (WindowsSandbox.exe/Docker) is unavailable on host; "
                            "refusing to execute generated code on the founder's Windows account."
                        ),
                    }
                else:  # pragma: no cover - requires active WindowsSandbox.exe / VM runner
                    test_execution = {
                        "tests_executed": False,
                        "status": "SANDBOX_PRESENT_MANUAL_DISPATCH_REQUIRED",
                        "isolation_mode": iso_profile.mode.value,
                        "reason": "OS sandbox binary detected; wire explicit .wsb sandbox invocation before auto-exec.",
                    }
                trusted_untouched = self._verify_source_hashes_unchanged(self.workspace_root, pre_source_hashes)
                stage_status = "STAGED_STATIC_VERIFIED_AWAITING_APPROVAL"

            task_id = f"PATCH:{sid}"
            if self.task_store.get_task(task_id) is None:
                self.task_store.create_task(
                    task_id=task_id,
                    prompt=f"Isolated deterministic patch staging for {proposal.proposal_id}",
                    metadata={
                        "staging_id": sid,
                        "proposal_id": proposal.proposal_id,
                        "dry_run_fixture": dry_run_fixture,
                        "usage_source": "zero_model",
                        "total_tokens": 0,
                    },
                )
                self.task_store.update_task_state(task_id, TaskState.RUNNING)
                self.task_store.update_task_state(
                    task_id,
                    TaskState.COMPLETED,
                    result={
                        "staging_dir": str(staging_dir),
                        "trusted_source_untouched": trusted_untouched,
                        "test_status": test_execution.get("status"),
                    },
                    duration_seconds=0.0,
                )

            result = PatchStagingResult(
                staging_id=sid,
                proposal_id=proposal.proposal_id,
                dry_run_fixture=dry_run_fixture,
                status=stage_status,
                staging_dir=str(staging_dir),
                snapshot_root=str(snapshot_root),
                diff_bundle_path=str(diff_bundle_path),
                manifest_path=str(manifest_path),
                bundle_path=str(bundle_path),
                target_files=validated_targets,
                baseline_hashes=baseline_hashes,
                post_hashes=post_hashes,
                static_validation=static_checks,
                isolation_profile=iso_profile.to_dict(),
                test_execution=test_execution,
                trusted_source_untouched=trusted_untouched,
                usage={"total_tokens": 0, "usage_source": "zero_model"},
            )
            _atomic_write_json(bundle_path, result.to_dict())

            if not dry_run_fixture:
                self.attention_queue.raise_item(
                    category=AttentionCategory.APPROVAL_REQUIRED,
                    milestone_id=f"PATCH:{sid}",
                    subtask_id=None,
                    reason=(
                        f"Staged patch bundle '{sid}' for '{proposal.proposal_id}' "
                        f"({test_execution['status']}); awaiting founder review before promotion."
                    ),
                    required_action=f"Inspect diff '{diff_bundle_path}' and approve promotion explicitly.",
                    evidence_path=str(bundle_path),
                )

            return result

    def _run_sandbox_pytest_for_bundle(
        self,
        *,
        staging_dir: Path,
        snapshot_root: Path,
        validated_targets: List[str],
        pre_source_hashes: Dict[str, str],
        test_targets: Optional[List[str]] = None,
        timeout_seconds: float = 90.0,
        memory_limit_mb: int = 512,
        cpu_cap_percent: int = 50,
        active_process_limit: int = 4,
    ) -> Tuple[Dict[str, Any], bool, str]:
        raw_targets = list(test_targets) if test_targets else [
            t for t in validated_targets if t.startswith("tests/") and t.endswith(".py")
        ]
        if not raw_targets:
            raise PatchValidationError(
                "No safe test target files ('tests/*.py') provided or present in staged bundle."
            )
        norm_tests: List[str] = []
        for t in raw_targets:
            rel_t = _validate_relative_target_path(t)
            if not rel_t.startswith("tests/") or not rel_t.endswith(".py"):
                raise PatchValidationError(f"Sandbox test target must be under tests/*.py, got '{t}'.")
            tf = assert_dev_path_contained(snapshot_root / rel_t, snapshot_root)
            if not tf.exists():
                raise PatchValidationError(f"Sandbox test target '{rel_t}' not found inside snapshot.")
            norm_tests.append(rel_t)

        iso_profile = self.isolation_manager.evaluate_isolation_profile(snapshot_root, prefer_appcontainer=True)
        if not iso_profile.is_os_sandbox_active or iso_profile.mode != IsolationMode.WINDOWS_APPCONTAINER:
            raise SandboxSecurityError(
                "Refusing staged test execution: Win32 AppContainer + JobObject isolation is unavailable."
            )

        sb = self.isolation_manager.get_appcontainer_sandbox()
        snap_ini = snapshot_root / "pytest.ini"
        if not snap_ini.exists():
            base_ini = self.workspace_root / "pytest.ini"
            if base_ini.exists():
                snap_ini.write_text(base_ini.read_text(encoding="utf-8"), encoding="utf-8")
            else:
                snap_ini.write_text("[pytest]\n", encoding="utf-8")

        run_res = sb.run_python_command(
            snapshot_root,
            [
                "-m",
                "pytest",
                "-c",
                "pytest.ini",
                "-o",
                "rootdir=.",
                "-p",
                "no:cacheprovider",
                "--basetemp=.tmp/ptbase",
                "-q",
                *norm_tests,
            ],
            timeout_seconds=timeout_seconds,
            memory_limit_mb=memory_limit_mb,
            cpu_cap_percent=cpu_cap_percent,
            active_process_limit=active_process_limit,
        )
        trusted_untouched = self._verify_source_hashes_unchanged(self.workspace_root, pre_source_hashes)
        passed = bool(run_res.get("passed")) and trusted_untouched
        test_execution = {
            "tests_executed": True,
            "passed": passed,
            "status": "PASSED_ISOLATED_SANDBOX" if passed else "FAILED_ISOLATED_SANDBOX",
            "isolation_mode": run_res.get("isolation_mode"),
            "appcontainer_profile": run_res.get("appcontainer_profile"),
            "appcontainer_sid": run_res.get("appcontainer_sid"),
            "capability_count": run_res.get("capability_count", 0),
            "acl_revoked": bool(run_res.get("acl_revoked")),
            "job_limits": run_res.get("job_limits"),
            "peak_job_memory_bytes": run_res.get("peak_job_memory_bytes"),
            "test_targets": norm_tests,
            "returncode": run_res.get("returncode"),
            "timed_out": bool(run_res.get("timed_out")),
            "duration_seconds": run_res.get("duration_seconds"),
            "output_excerpt": run_res.get("output_excerpt", ""),
        }
        status = "STAGED_SANDBOX_TESTS_PASSED" if passed else "STAGED_SANDBOX_TESTS_FAILED"
        return test_execution, trusted_untouched, status

    def execute_isolated_tests(
        self,
        staging_id: str,
        test_targets: Optional[List[str]] = None,
        *,
        timeout_seconds: float = 90.0,
        memory_limit_mb: int = 512,
        cpu_cap_percent: int = 50,
        active_process_limit: int = 4,
    ) -> PatchStagingResult:
        """Run pytest on an already-staged disposable snapshot strictly inside Win32 AppContainer + JobObject."""
        if not SAFE_ID_RE.match(str(staging_id or "")):
            raise PatchValidationError(f"Unsafe staging_id '{staging_id}'.")
        staging_dir = assert_dev_path_contained(self.staging_base / staging_id, self.staging_base)
        bundle_path = staging_dir / "patch_bundle.json"
        if not bundle_path.exists():
            raise FileNotFoundError(f"Staged bundle '{staging_id}' not found at '{bundle_path}'.")

        lock_path = staging_dir / ".staging.lock"
        with cross_process_file_lock(lock_path):
            bundle_data = json.loads(bundle_path.read_text(encoding="utf-8"))
            snapshot_root = assert_dev_path_contained(Path(bundle_data["snapshot_root"]).resolve(), staging_dir)
            pre_hashes = self._hash_trusted_sources()
            test_exec, trusted_untouched, status = self._run_sandbox_pytest_for_bundle(
                staging_dir=staging_dir,
                snapshot_root=snapshot_root,
                validated_targets=list(bundle_data.get("target_files", [])),
                pre_source_hashes=pre_hashes,
                test_targets=test_targets,
                timeout_seconds=timeout_seconds,
                memory_limit_mb=memory_limit_mb,
                cpu_cap_percent=cpu_cap_percent,
                active_process_limit=active_process_limit,
            )
            iso_profile = self.isolation_manager.evaluate_isolation_profile(snapshot_root, prefer_appcontainer=True)
            bundle_data["isolation_profile"] = iso_profile.to_dict()
            bundle_data["test_execution"] = test_exec
            bundle_data["trusted_source_untouched"] = trusted_untouched
            bundle_data["status"] = status
            _atomic_write_json(bundle_path, bundle_data)
            return PatchStagingResult(**bundle_data)

    def apply_repair_diffs(
        self,
        staging_id: str,
        repair_diffs: Dict[str, str],
    ) -> PatchStagingResult:
        """Apply bounded repair diffs inside an existing disposable snapshot without touching dev source."""
        if not SAFE_ID_RE.match(str(staging_id or "")):
            raise PatchValidationError(f"Unsafe staging_id '{staging_id}'.")
        if not repair_diffs:
            raise PatchValidationError("repair_diffs must contain at least one patch entry.")
        staging_dir = assert_dev_path_contained(self.staging_base / staging_id, self.staging_base)
        bundle_path = staging_dir / "patch_bundle.json"
        if not bundle_path.exists():
            raise FileNotFoundError(f"Staged bundle '{staging_id}' not found at '{bundle_path}'.")

        lock_path = staging_dir / ".staging.lock"
        with cross_process_file_lock(lock_path):
            bundle_data = json.loads(bundle_path.read_text(encoding="utf-8"))
            snapshot_root = assert_dev_path_contained(Path(bundle_data["snapshot_root"]).resolve(), staging_dir)
            pre_hashes = self._hash_trusted_sources()

            norm_repairs = {_validate_relative_target_path(k): v for k, v in repair_diffs.items()}
            self.gate.verify_red_lines(
                SelfDevProposal(
                    proposal_id=str(bundle_data.get("proposal_id") or staging_id),
                    title="Bounded repair",
                    description="Bounded repair validation",
                    category="repair",
                    target_files=list(norm_repairs.keys()),
                    diffs=norm_repairs,
                )
            )
            for rel in norm_repairs:
                if rel not in bundle_data.get("target_files", []):
                    raise PatchValidationError(
                        f"Repair target '{rel}' is outside staged proposal target_files {bundle_data.get('target_files')}."
                    )

            static_map = {c["file"]: c for c in bundle_data.get("static_validation", []) if "file" in c}
            post_hashes = dict(bundle_data.get("post_hashes", {}))

            for rel, payload in norm_repairs.items():
                target_in_snap = assert_dev_path_contained(snapshot_root / rel, snapshot_root)
                if _is_reparse_or_symlink(target_in_snap):
                    raise PatchValidationError(f"Repair target involves symlink/junction: '{rel}'")
                before_snap_text = target_in_snap.read_text(encoding="utf-8")
                after_text, static_res = self._apply_payload_and_check(before_snap_text, payload, rel, baseline_sha=compute_sha256(target_in_snap))
                if static_res is not None:
                    static_map[rel] = static_res
                target_in_snap.write_text(after_text, encoding="utf-8")
                post_hashes[rel] = compute_sha256(target_in_snap)

            # Rebuild combined diff against trusted workspace baseline
            diff_chunks: List[str] = []
            for rel in bundle_data.get("target_files", []):
                base_file = assert_dev_path_contained(self.workspace_root / rel, self.workspace_root)
                snap_file = assert_dev_path_contained(snapshot_root / rel, snapshot_root)
                if base_file.exists() and snap_file.exists():
                    udiff = "".join(
                        difflib.unified_diff(
                            base_file.read_text(encoding="utf-8").splitlines(keepends=True),
                            snap_file.read_text(encoding="utf-8").splitlines(keepends=True),
                            fromfile=f"a/{rel}",
                            tofile=f"b/{rel}",
                        )
                    )
                    if udiff:
                        diff_chunks.append(udiff)
            Path(bundle_data["diff_bundle_path"]).write_text("\n".join(diff_chunks), encoding="utf-8")

            manifest_path = Path(bundle_data["manifest_path"])
            manifest_obj = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest_obj["post_hashes"] = post_hashes
            manifest_obj["repaired_at"] = datetime.now(timezone.utc).isoformat()
            _atomic_write_json(manifest_path, manifest_obj)

            trusted_untouched = self._verify_source_hashes_unchanged(self.workspace_root, pre_hashes)
            bundle_data["post_hashes"] = post_hashes
            bundle_data["static_validation"] = list(static_map.values())
            bundle_data["trusted_source_untouched"] = trusted_untouched
            bundle_data["status"] = "REPAIRED_PENDING_SANDBOX_RETEST"
            bundle_data["test_execution"] = {
                "tests_executed": False,
                "passed": False,
                "status": "REPAIR_APPLIED_RETEST_REQUIRED",
            }
            _atomic_write_json(bundle_path, bundle_data)
            return PatchStagingResult(**bundle_data)

    def promote_staged_bundle(self, staging_id: str) -> Dict[str, Any]:
        """
        Promote a sandbox-verified, founder-approved staged bundle into `self.workspace_root`
        using `SafePromotionManager` + `PromotionJournal`. Strictly refuses `E:\\MILO` and
        refuses unapproved, dry-run, or untested/failed bundles.
        """
        if is_production_root(self.workspace_root):
            raise PermissionError(
                f"promote_staged_bundle strictly refuses READ-ONLY production root '{self.workspace_root}'."
            )
        if not SAFE_ID_RE.match(str(staging_id or "")):
            raise PatchValidationError(f"Unsafe staging_id '{staging_id}'.")

        staging_dir = assert_dev_path_contained(self.staging_base / staging_id, self.staging_base)
        bundle_path = staging_dir / "patch_bundle.json"
        if not bundle_path.exists():
            raise FileNotFoundError(f"Staged bundle '{staging_id}' not found at '{bundle_path}'.")

        lock_path = staging_dir / ".staging.lock"
        with cross_process_file_lock(lock_path):
            bundle_data = json.loads(bundle_path.read_text(encoding="utf-8"))
            if bundle_data.get("dry_run_fixture"):
                raise PatchValidationError("Dry-run fixture bundles cannot be promoted into workspace source.")

            proposal_id = str(bundle_data.get("proposal_id") or "")
            pfile = self.gate.proposals_dir / f"{proposal_id}.json"
            if not pfile.exists():
                raise FileNotFoundError(f"Proposal '{proposal_id}' missing at '{pfile}'.")
            proposal = SelfDevProposal.from_dict(json.loads(pfile.read_text(encoding="utf-8")))
            if proposal.status != ProposalStatus.APPROVED or not proposal.founder_approved:
                raise PatchApprovalRequiredError(
                    f"Cannot promote '{staging_id}': proposal '{proposal_id}' lacks explicit founder approval "
                    f"(status={proposal.status.value}, founder_approved={proposal.founder_approved})."
                )

            test_exec = bundle_data.get("test_execution") or {}
            if not (
                test_exec.get("tests_executed") is True
                and test_exec.get("passed") is True
                and test_exec.get("isolation_mode") == IsolationMode.WINDOWS_APPCONTAINER.value
            ):
                raise PatchValidationError(
                    f"Cannot promote '{staging_id}': staged bundle must pass Win32 AppContainer sandbox tests first "
                    f"(current status={test_exec.get('status')})."
                )

            snapshot_root = assert_dev_path_contained(Path(bundle_data["snapshot_root"]).resolve(), staging_dir)
            baseline_hashes: Dict[str, str] = dict(bundle_data.get("baseline_hashes", {}))
            post_hashes: Dict[str, str] = dict(bundle_data.get("post_hashes", {}))
            validated_targets = [_validate_relative_target_path(r) for r in bundle_data.get("target_files", [])]
            self.gate.verify_red_lines(proposal)
            if set(validated_targets) != {_validate_relative_target_path(t) for t in proposal.target_files}:
                raise PatchValidationError("Staged target_files mismatch against approved proposal.")

            manifest_files: List[Dict[str, Any]] = []
            for rel in validated_targets:
                dst = assert_dev_path_contained(self.workspace_root / rel, self.workspace_root)
                src = assert_dev_path_contained(snapshot_root / rel, snapshot_root)
                if not src.exists():
                    raise PatchValidationError(f"Staged file missing before promotion: '{rel}'")
                manifest_files.append(
                    {
                        "path": rel,
                        "action": "MODIFY" if dst.exists() else "CREATE",
                        "baseline_sha256": baseline_hashes.get(rel, ""),
                        "staged_sha256": post_hashes.get(rel, compute_sha256(src)),
                    }
                )

            manifest = {
                "release_id": f"M15-{staging_id}",
                "files": manifest_files,
            }
            mgr = SafePromotionManager(
                production_root=str(self.workspace_root),
                staged_root=str(snapshot_root),
            )
            backup_parent = assert_dev_path_contained(self.workspace_root / "backups", self.workspace_root)
            backup_dir, backup_hashes = mgr.create_backup(manifest, backup_parent_dir=backup_parent)
            promo_report = mgr.execute_promotion(manifest, backup_dir)

            proposal.status = ProposalStatus.MERGED
            _atomic_write_json(pfile, proposal.to_dict())

            bundle_data["status"] = "PROMOTED_TO_DEV"
            bundle_data["promoted_at"] = datetime.now(timezone.utc).isoformat()
            bundle_data["promotion_record"] = {
                "backup_dir": str(backup_dir),
                "backup_hashes": backup_hashes,
                "report": promo_report,
            }
            _atomic_write_json(bundle_path, bundle_data)
            return {
                "staging_id": staging_id,
                "proposal_id": proposal_id,
                "status": "PROMOTED_TO_DEV",
                "backup_dir": str(backup_dir),
                "promoted_files": validated_targets,
                "report": promo_report,
            }

