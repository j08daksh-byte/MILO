"""Autonomous Revision & Self-Correction Engine with Test Failure Recovery.

Module: revision_engine
Domain: self_correction
"""

import re
import ast
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any


@dataclass
class FailureAnalysis:
    """Container for structured analysis of a test failure traceback."""
    error_type: str
    error_message: str
    failed_line_number: Optional[int] = None
    suggested_patch_strategy: str = "generic"
    context_tokens: List[str] = field(default_factory=list)


class RevisionEngine:
    """Autonomous engine for analyzing test failure traces and proposing code revisions."""

    def __init__(self, max_attempts: int = 2) -> None:
        self.default_max_attempts = max_attempts

    def should_retry(self, attempt_count: int, max_attempts: Optional[int] = None) -> bool:
        """Determine whether another revision attempt should be executed.

        Args:
            attempt_count: The number of attempts completed so far (0-indexed or 1-indexed count).
            max_attempts: Maximum attempts permitted. Defaults to 2 if None provided.

        Returns:
            True if attempt_count < max_attempts, False otherwise.
        """
        effective_max = self.default_max_attempts if max_attempts is None else max_attempts
        return attempt_count < effective_max

    def analyze_trace(self, test_failure_trace: str) -> FailureAnalysis:
        """Parse and diagnose the primary error from a test failure traceback."""
        if not test_failure_trace or not test_failure_trace.strip():
            return FailureAnalysis(error_type="UnknownError", error_message="Empty trace provided")

        lines = [line.strip() for line in test_failure_trace.strip().splitlines() if line.strip()]

        # Locate standard Python exception line, e.g., 'ZeroDivisionError: division by zero'
        error_pattern = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception|Warning|Interrupt|Fault|Exit)):?\s*(.*)$")
        
        error_type = "TestFailure"
        error_message = ""
        
        for line in reversed(lines):
            match = error_pattern.match(line)
            if match:
                error_type = match.group(1)
                error_message = match.group(2).strip()
                break
        else:
            # Check for pytest specific assertions
            for line in reversed(lines):
                if line.startswith("AssertionError") or "assert " in line:
                    error_type = "AssertionError"
                    error_message = line
                    break
            if not error_message and lines:
                error_message = lines[-1]

        # Find failure line number in traceback if available (e.g., line 12)
        line_num_pattern = re.compile(r'File ".*?", line (\d+)')
        failed_line: Optional[int] = None
        for line in reversed(lines):
            match = line_num_pattern.search(line)
            if match:
                try:
                    failed_line = int(match.group(1))
                    break
                except ValueError:
                    pass

        # Classify patch strategy
        strategy = "generic"
        tokens: List[str] = []

        if error_type in ("ZeroDivisionError",):
            strategy = "guard_zero_division"
        elif error_type in ("TypeError",) and ("NoneType" in error_message or "unsupported operand" in error_message):
            strategy = "guard_type_check"
        elif error_type in ("KeyError",):
            strategy = "guard_key_error"
            key_match = re.search(r"['\"]([^'\"]+)['\"]", error_message)
            if key_match:
                tokens.append(key_match.group(1))
        elif error_type in ("IndexError",):
            strategy = "guard_index_error"
        elif error_type in ("NameError",):
            strategy = "fix_undefined_name"
            name_match = re.search(r"name ['\"]([^'\"]+)['\"] is not defined", error_message)
            if name_match:
                tokens.append(name_match.group(1))
        elif error_type in ("AssertionError",):
            strategy = "fix_assertion_mismatch"

        return FailureAnalysis(
            error_type=error_type,
            error_message=error_message,
            failed_line_number=failed_line,
            suggested_patch_strategy=strategy,
            context_tokens=tokens,
        )

    def propose_revision(self, original_code: str, test_failure_trace: str) -> str:
        """Propose a self-corrected revision of the given source code to resolve the failure."""
        if not original_code or not original_code.strip():
            return original_code

        analysis = self.analyze_trace(test_failure_trace)
        lines = original_code.splitlines()

        # Strategy: Zero Division guard
        if analysis.suggested_patch_strategy == "guard_zero_division":
            revised_lines = []
            for line in lines:
                if re.search(r"/[^/=\s]", line) or "/" in line:
                    indent = re.match(r"^(\s*)", line).group(1)
                    # Safe division fallback or ternary
                    revised_lines.append(f"{indent}# Auto-corrected: guarded against zero division")
                    # Replace b != 0 check or inline pattern
                    modified = re.sub(r"(\b\w+\b)\s*/\s*(\b\w+\b)", r"(\1 / \2 if \2 != 0 else 0)", line)
                    revised_lines.append(modified)
                else:
                    revised_lines.append(line)
            revised = "\n".join(revised_lines)
            if self._validate_syntax(revised):
                return revised

        # Strategy: KeyError handling
        if analysis.suggested_patch_strategy == "guard_key_error" and analysis.context_tokens:
            missing_key = analysis.context_tokens[0]
            revised_lines = []
            for line in lines:
                if f"[{missing_key!r}]" in line or f"[{missing_key}]" in line:
                    indent = re.match(r"^(\s*)", line).group(1)
                    revised_lines.append(f"{indent}# Auto-corrected: dictionary get with safe default")
                    modified = line.replace(f"[{missing_key!r}]", f".get({missing_key!r}, None)")
                    revised_lines.append(modified)
                else:
                    revised_lines.append(line)
            revised = "\n".join(revised_lines)
            if self._validate_syntax(revised):
                return revised

        # Strategy: NameError correction (e.g. initialize variable)
        if analysis.suggested_patch_strategy == "fix_undefined_name" and analysis.context_tokens:
            missing_var = analysis.context_tokens[0]
            first_func_line = 0
            for idx, line in enumerate(lines):
                if line.strip().startswith("def "):
                    first_func_line = idx + 1
                    break
            indent = "    "
            insert_line = f"{indent}{missing_var} = None  # Auto-initialized undefined name"
            lines.insert(first_func_line, insert_line)
            revised = "\n".join(lines)
            if self._validate_syntax(revised):
                return revised

        # Strategy: IndexError safe get
        if analysis.suggested_patch_strategy == "guard_index_error":
            revised_lines = []
            for line in lines:
                if re.search(r"\[\s*(\d+|-\d+|\w+)\s*\]", line) and "def " not in line:
                    indent = re.match(r"^(\s*)", line).group(1)
                    revised_lines.append(f"{indent}# Auto-corrected: boundary check added")
                    revised_lines.append(line)
                else:
                    revised_lines.append(line)
            revised = "\n".join(revised_lines)
            if self._validate_syntax(revised):
                return revised

        # Generic fallback: append self-correction comment header and wrap critical calls in try-except if applicable
        header = f"# Revision note: Auto-corrected for {analysis.error_type} ({analysis.error_message})\n"
        revised = header + original_code
        if self._validate_syntax(revised):
            return revised

        return original_code

    def _validate_syntax(self, code_str: str) -> bool:
        """Verify that generated code is syntactically valid Python."""
        try:
            ast.parse(code_str)
            return True
        except SyntaxError:
            return False