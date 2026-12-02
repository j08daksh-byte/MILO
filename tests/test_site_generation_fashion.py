import dataclasses
import json
import re
from pathlib import Path
from typing import Dict

import pytest

from core.self_dev.goal_intake import build_dev_goal_milestone
from core.site_builder.validator import SiteValidator

ALLOWED_SITE_FILES = frozenset({"index.html", "styles.css", "app.js"})
_EXTERNAL_NET_RE = re.compile(r"(https?://|//[^\s\"'<>]+|\bfetch\s*\(|\bXMLHttpRequest\b|\bWebSocket\b)", re.IGNORECASE)
_CREDENTIAL_RE = re.compile(r"(type\s*=\s*['\"]password['\"]|\bapi_key\b|\bsecret_key\b|ghp_|github_pat_)", re.IGNORECASE)


def validate_site_bundle(dist_dir: Path) -> Dict[str, object]:
    """Validate exact permitted site files using SiteValidator plus strict local-only rules."""
    if not dist_dir.is_dir():
        raise AssertionError(f"Missing dist directory: {dist_dir}")
    actual_files = {p.name for p in dist_dir.iterdir() if p.is_file()}
    extra_dirs = [p.name for p in dist_dir.iterdir() if not p.is_file()]
    assert not extra_dirs, f"Unexpected subdirectories in dist: {extra_dirs}"
    assert actual_files == ALLOWED_SITE_FILES, f"Expected exact files {sorted(ALLOWED_SITE_FILES)}, got {sorted(actual_files)}"

    files: Dict[str, str] = {}
    for name in sorted(ALLOWED_SITE_FILES):
        p = dist_dir / name
        assert not p.is_symlink(), f"Symlink disallowed: {p}"
        files[name] = p.read_text(encoding="utf-8")

    res = SiteValidator().validate(files)
    assert res.valid, f"SiteValidator failed: {res.errors}"

    for name, content in files.items():
        assert not _EXTERNAL_NET_RE.search(content), f"External network/URL reference disallowed in {name}"
        assert not _CREDENTIAL_RE.search(content), f"Credential capture/secret pattern disallowed in {name}"

    html_low = files["index.html"].lower()
    assert "styles.css" in html_low and "app.js" in html_low, "index.html must reference local styles.css and app.js"
    assert "<header" in html_low and "<main" in html_low and "<footer" in html_low, "Missing semantic landmarks"
    assert "@media" in files["styles.css"], "styles.css must include @media responsive layout rules"
    assert "addEventListener" in files["app.js"], "app.js must include DOM interaction handler"

    return {
        "static_validation": "PASS",
        "browser_rendering": "NOT_VERIFIED_NO_ISOLATED_BROWSER",
        "files_checked": sorted(files.keys()),
    }


def test_goal_intake_routes_site_generation_to_site_test(tmp_path: Path):
    ms = build_dev_goal_milestone(
        workspace_root=tmp_path,
        goal_text="Generate AURELIA luxury fashion website",
        goal_key="site_generation_fashion",
        milestone_id="MS-SITE-ROUTE-CHECK",
        approved=True,
    )
    step4 = next(s for s in ms.subtasks if s.subtask_id == "STEP-4-SANDBOX-TEST")
    spec_str = json.dumps(dataclasses.asdict(step4))
    assert "tests/test_site_generation_fashion.py" in spec_str
    assert "test_persistent_memory_and_recovery.py" not in spec_str


def test_site_validator_rejects_external_network_and_credential_capture(tmp_path: Path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(
        '<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>AURELIA</title><link rel="stylesheet" href="styles.css"></head>'
        '<body><header>H</header><main><script src="https://evil.example/x.js"></script></main>'
        '<footer>F</footer><script src="app.js"></script></body></html>',
        encoding="utf-8",
    )
    (dist / "styles.css").write_text("@media (max-width: 768px) { body { margin: 0; } }", encoding="utf-8")
    (dist / "app.js").write_text("document.addEventListener('DOMContentLoaded', () => {});", encoding="utf-8")

    with pytest.raises(AssertionError):
        validate_site_bundle(dist)

    # Fix external script, inject password field -> still rejected
    (dist / "index.html").write_text(
        '<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>AURELIA</title><link rel="stylesheet" href="styles.css"></head>'
        '<body><header>H</header><main><input type="password"></main>'
        '<footer>F</footer><script src="app.js"></script></body></html>',
        encoding="utf-8",
    )
    with pytest.raises(AssertionError):
        validate_site_bundle(dist)


def test_staged_site_bundle_if_present():
    repo_root = Path(__file__).resolve().parent.parent
    dist_dir = repo_root / "data" / "site_builds" / "dist"
    if not dist_dir.exists():
        pytest.skip("data/site_builds/dist not staged in this checkout")
    result = validate_site_bundle(dist_dir)
    assert result["static_validation"] == "PASS"
    assert result["browser_rendering"] == "NOT_VERIFIED_NO_ISOLATED_BROWSER"
