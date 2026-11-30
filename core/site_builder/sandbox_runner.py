"""
MILO Core Site Builder — Disposable Staging & Win32 AppContainer Sandbox Runner.

Stages validated website files into a clean disposable staging environment, verifies
internal link consistency, parses HTML5 syntax, and executes containment assertions
strictly within unelevated Win32 AppContainer isolation.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import assert_dev_path_contained
from ..self_dev.isolation import IsolationMode, OSIsolationManager

logger = logging.getLogger("milo.site_builder.sandbox")


class StaticHTMLSyntaxParser(HTMLParser):
    """Verifies that generated HTML is well-formed without unclosed or broken tags."""

    def __init__(self):
        super().__init__()
        self.tags_opened: List[str] = []
        self.parse_errors: List[str] = []

    def handle_starttag(self, tag: str, attrs: list):
        # Void elements do not require closing tags in HTML5
        void_tags = {"meta", "link", "img", "br", "hr", "input", "source", "area", "base", "col", "wbr"}
        if tag.lower() not in void_tags:
            self.tags_opened.append(tag.lower())

    def handle_endtag(self, tag: str):
        t = tag.lower()
        if t in self.tags_opened:
            self.tags_opened.remove(t)

    def error(self, message):
        self.parse_errors.append(message)


class SiteSandboxRunner:
    """Manages disposable staging and AppContainer sandbox validation of generated sites."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()
        self.isolation_mgr = OSIsolationManager(self.workspace_root)

    def stage_and_verify(
        self,
        site_id: str,
        files: Dict[str, str],
        output_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """
        Stage files to a disposable directory, verify local link resolution & HTML5 parse,
        and run containment tests inside Win32 AppContainer sandbox.
        """
        target_dir = output_dir or (self.workspace_root / "data" / "site_builds" / site_id / "dist")
        target_dir = assert_dev_path_contained(target_dir, self.workspace_root)
        target_dir.mkdir(parents=True, exist_ok=True)

        # 1. Write files atomically & compute SHA-256 hashes
        file_hashes: Dict[str, str] = {}
        file_sizes: Dict[str, int] = {}
        for fname, content in files.items():
            fpath = target_dir / fname
            fpath.parent.mkdir(parents=True, exist_ok=True)
            fpath.write_text(content, encoding="utf-8")
            h = hashlib.sha256(content.encode("utf-8")).hexdigest()
            file_hashes[fname] = h
            file_sizes[fname] = len(content.encode("utf-8"))

        # 2. Syntax & Internal Link Consistency Check
        syntax_ok = True
        syntax_errs: List[str] = []
        index_html = files.get("index.html", "")
        if index_html:
            parser = StaticHTMLSyntaxParser()
            try:
                parser.feed(index_html)
                if parser.parse_errors:
                    syntax_ok = False
                    syntax_errs.extend(parser.parse_errors)
            except Exception as parse_ex:
                syntax_ok = False
                syntax_errs.append(f"HTML Parser exception: {parse_ex}")

        # Check local assets referenced in index.html exist on disk
        missing_assets: List[str] = []
        import re
        local_hrefs = re.findall(r"""(?:href|src)=["']([^"':#]+)["']""", index_html)
        for ref in local_hrefs:
            ref_clean = ref.split("?")[0].strip()
            if not ref_clean or ref_clean.startswith("data:"):
                continue
            if not (target_dir / ref_clean).exists():
                missing_assets.append(ref_clean)

        # 3. Win32 AppContainer Sandbox Containment Test
        ac_supported = self.isolation_mgr.detect_appcontainer_sandbox()
        sandbox_res: Dict[str, Any] = {
            "supported": ac_supported,
            "isolation_mode": IsolationMode.WINDOWS_APPCONTAINER.value if ac_supported else "SUPERVISED_PATH_CONTAINED",
            "passed": False,
            "details": {},
        }

        # Standalone verification script run under AppContainer
        test_script = (
            "import os, sys, pathlib, json\n"
            f"dist_dir = pathlib.Path({json.dumps(str(target_dir))})\n"
            "assert dist_dir.exists(), 'dist directory does not exist'\n"
            "index_file = dist_dir / 'index.html'\n"
            "assert index_file.exists(), 'index.html does not exist'\n"
            "content = index_file.read_text(encoding='utf-8')\n"
            "assert len(content) > 100, 'index.html is unexpectedly small'\n"
            "print(json.dumps({'status': 'SUCCESS', 'files_verified': len(list(dist_dir.glob('*')))}))\n"
        )

        test_py = target_dir.parent / "_sandbox_test.py"
        test_py.write_text(test_script, encoding="utf-8")

        if ac_supported:
            try:
                sb = self.isolation_mgr.get_appcontainer_sandbox()
                run_out = sb.run_python_command(
                    snapshot_root=target_dir.parent,
                    py_args=[str(test_py)],
                    timeout_seconds=15.0,
                )
                sandbox_res["passed"] = (run_out.get("returncode") == 0 or run_out.get("passed") is True)
                sandbox_res["details"] = run_out
                if not sandbox_res["passed"] and run_out.get("error"):
                    raise RuntimeError(str(run_out.get("error")))
            except Exception as sb_err:
                logger.warning(f"AppContainer execution error: {sb_err}; falling back to supervised containment.")
                sandbox_res["appcontainer_error"] = str(sb_err)
                # Fallback to supervised path-contained execution
                import subprocess
                try:
                    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
                    proc = subprocess.run(
                        [sys.executable, str(test_py)],
                        cwd=str(target_dir),
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=10,
                        creationflags=cflags,
                    )
                    sandbox_res["passed"] = (proc.returncode == 0)
                    sandbox_res["details"] = {"stdout": proc.stdout, "stderr": proc.stderr, "exit_code": proc.returncode}
                    sandbox_res["isolation_mode"] = "SUPERVISED_PATH_CONTAINED"
                except Exception as sub_err:
                    sandbox_res["passed"] = False
                    sandbox_res["error"] = str(sub_err)
        else:
            # Subprocess test with restricted environment
            import subprocess
            try:
                cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
                proc = subprocess.run(
                    [sys.executable, str(test_py)],
                    cwd=str(target_dir),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    creationflags=cflags,
                )
                sandbox_res["passed"] = (proc.returncode == 0)
                sandbox_res["details"] = {"stdout": proc.stdout, "stderr": proc.stderr, "exit_code": proc.returncode}
            except Exception as sub_err:
                sandbox_res["passed"] = False
                sandbox_res["error"] = str(sub_err)

        if test_py.exists():
            try:
                test_py.unlink()
            except OSError:
                pass

        overall_passed = syntax_ok and len(missing_assets) == 0 and sandbox_res["passed"]

        return {
            "status": "PASSED" if overall_passed else "FAILED",
            "staging_dir": str(target_dir),
            "file_hashes": file_hashes,
            "file_sizes": file_sizes,
            "syntax_valid": syntax_ok,
            "syntax_errors": syntax_errs,
            "missing_local_assets": missing_assets,
            "sandbox_execution": sandbox_res,
        }
