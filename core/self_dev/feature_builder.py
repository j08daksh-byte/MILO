"""
MILO Stage 4 — Self-Building & Proactive Feature Recommendation Engine.

Allows:
1. Founder-requested features ("build feature: <description>"):
   - Captures a structured feature specification, target module/test plan,
     and scaffolds a safe isolated blueprint + starter module + test stub
     inside `data/feature_requests/staged/<feature_id>/` without mutating
     live core code until founder approval.
2. MILO-proposed improvements (`propose_improvement`):
   - When MILO identifies a missing tool, workflow bottleneck, or capability
     gap during work, MILO records a recommendation, posts it to
     FounderAttentionQueue, and triggers a non-blocking 3-beep attention alert.
3. Founder review & approval (`approve_feature`):
   - Marks `founder_approved=True` and promotes status to `APPROVED_FOR_BUILD`.

Free-First ($0.00): 100% local deterministic scaffolding + file-locked JSON persistence.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import assert_dev_path_contained, is_production_root
from .attention import AttentionCategory, FounderAttentionQueue
from .audio_notifier import play_three_beeps_async, set_sound_enabled
from .gate import cross_process_file_lock


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slugify(text: str, max_len: int = 36) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    return (cleaned[:max_len] or "custom_feature").strip("_")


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


class FeatureBuilderEngine:
    """Manages founder feature requests, MILO self-build proposals, and staged scaffolds."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing FeatureBuilderEngine inside READ-ONLY production '{self.ws}'.")
        self.base_dir = assert_dev_path_contained(self.ws / "data" / "feature_requests", self.ws)
        self.staged_dir = assert_dev_path_contained(self.base_dir / "staged", self.ws)
        self.registry_path = assert_dev_path_contained(self.base_dir / "requests.json", self.ws)
        self.lock_path = assert_dev_path_contained(self.base_dir / ".requests.lock", self.ws)
        self.staged_dir.mkdir(parents=True, exist_ok=True)

    def _load(self) -> Dict[str, Any]:
        if not self.registry_path.exists():
            return {"features": []}
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("features"), list):
                return data
        except Exception:
            pass
        return {"features": []}

    def _save(self, payload: Dict[str, Any]) -> None:
        _atomic_write_json(self.registry_path, payload)

    def _emit_attention(
        self,
        *,
        feature_id: str,
        title: str,
        summary: str,
        recommended_action: str,
        trigger_beep: bool = True,
    ) -> Dict[str, Any]:
        queue = FounderAttentionQueue(self.ws)
        item, _created = queue.raise_item(
            category=AttentionCategory.APPROVAL_REQUIRED,
            milestone_id=f"FEATURE:{feature_id}",
            reason=f"{title} — {summary}",
            required_action=recommended_action,
            evidence_path=str(self.staged_dir / feature_id),
        )
        beep_triggered = False
        if trigger_beep:
            try:
                beep_triggered = bool(
                    play_three_beeps_async(
                        category="APPROVAL_REQUIRED",
                        workspace_root=self.ws,
                        force=False,
                    )
                )
            except Exception:
                beep_triggered = False
        return {"attention_item_id": getattr(item, "dedup_key", None), "beep_triggered": beep_triggered}

    def _scaffold_feature_bundle(self, feature_id: str, title: str, description: str, slug: str) -> Dict[str, str]:
        bundle_dir = assert_dev_path_contained(self.staged_dir / feature_id, self.ws)
        bundle_dir.mkdir(parents=True, exist_ok=True)
        module_path = assert_dev_path_contained(bundle_dir / f"{slug}.py", self.ws)
        test_path = assert_dev_path_contained(bundle_dir / f"test_{slug}.py", self.ws)
        spec_path = assert_dev_path_contained(bundle_dir / "BLUEPRINT.md", self.ws)

        class_name = "".join(part.capitalize() for part in slug.split("_") if part) or "CustomFeature"
        module_code = (
            f'"""Staged MILO Feature Blueprint: {title}."""\n\n'
            f"from __future__ import annotations\n\n"
            f"from typing import Any, Dict\n\n\n"
            f"class {class_name}:\n"
            f'    """Auto-scaffolded feature module awaiting founder promotion."""\n\n'
            f"    feature_id = {feature_id!r}\n\n"
            f"    def describe(self) -> Dict[str, Any]:\n"
            f"        return {{\n"
            f'            "feature_id": self.feature_id,\n'
            f'            "title": {title!r},\n'
            f'            "status": "STAGED_READY_FOR_PROMOTION",\n'
            f"        }}\n"
        )
        test_code = (
            f"from {slug} import {class_name}\n\n\n"
            f"def test_{slug}_blueprint():\n"
            f"    inst = {class_name}()\n"
            f"    info = inst.describe()\n"
            f"    assert info['feature_id'] == {feature_id!r}\n"
            f"    assert info['status'] == 'STAGED_READY_FOR_PROMOTION'\n"
        )
        blueprint_md = (
            f"# {title}\n\n"
            f"- **Feature ID:** `{feature_id}`\n"
            f"- **Requested/Proposed At:** {_utc_now_iso()}\n"
            f"- **Scope:** Isolated staged scaffold (production & live core untouched until approved)\n\n"
            f"## Specification\n{description}\n"
        )
        module_path.write_text(module_code, encoding="utf-8")
        test_path.write_text(test_code, encoding="utf-8")
        spec_path.write_text(blueprint_md, encoding="utf-8")
        return {
            "bundle_dir": str(bundle_dir),
            "module_path": str(module_path),
            "test_path": str(test_path),
            "blueprint_path": str(spec_path),
        }

    def request_feature(
        self,
        *,
        description: str,
        title: Optional[str] = None,
        requested_by: str = "founder",
        trigger_beep: bool = True,
    ) -> Dict[str, Any]:
        """Register a founder-requested feature, scaffold its staged bundle, and alert if needed."""
        desc = str(description or "").strip()
        if not desc:
            raise ValueError("Feature description cannot be empty.")
        clean_title = (title or desc[:72]).strip()
        slug = _slugify(clean_title)
        feature_id = f"feat_{uuid.uuid4().hex[:8]}"
        scaffold = self._scaffold_feature_bundle(feature_id, clean_title, desc, slug)

        record = {
            "feature_id": feature_id,
            "title": clean_title,
            "description": desc,
            "slug": slug,
            "requested_by": requested_by,
            "source": "FOUNDER_REQUEST" if requested_by == "founder" else "MILO_PROPOSAL",
            "status": "STAGED_AWAITING_APPROVAL",
            "founder_approved": False,
            "cost_usd": 0.0,
            "scaffold": scaffold,
            "created_at": _utc_now_iso(),
            "updated_at": _utc_now_iso(),
        }

        with cross_process_file_lock(self.lock_path):
            data = self._load()
            data["features"].append(record)
            self._save(data)

        alert = self._emit_attention(
            feature_id=feature_id,
            title=f"Feature staged: {clean_title}",
            summary=f"Scaffolded isolated blueprint + module + test for '{clean_title}'.",
            recommended_action=f"Say 'approve feature {feature_id}' to mark ready for promotion.",
            trigger_beep=trigger_beep,
        )
        return {**record, **alert}

    def propose_improvement(
        self,
        *,
        title: str,
        reason: str,
        target_area: str = "general",
        trigger_beep: bool = True,
    ) -> Dict[str, Any]:
        """Proactively propose a new feature or fix MILO thinks should be built, and beep for attention."""
        combined_desc = f"Target area: {target_area}\nWhy MILO recommends this: {reason}"
        return self.request_feature(
            description=combined_desc,
            title=title,
            requested_by="milo",
            trigger_beep=trigger_beep,
        )

    def approve_feature(self, feature_id: str) -> Dict[str, Any]:
        """Explicit founder approval for a staged feature."""
        fid = str(feature_id or "").strip()
        if not fid:
            raise ValueError("feature_id is required.")
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            for item in data["features"]:
                if item.get("feature_id") == fid:
                    item["founder_approved"] = True
                    item["status"] = "APPROVED_FOR_BUILD"
                    item["updated_at"] = _utc_now_iso()
                    self._save(data)
                    return dict(item)
        raise KeyError(f"Feature '{fid}' not found.")

    def list_features(self) -> Dict[str, Any]:
        with cross_process_file_lock(self.lock_path):
            features = list(self._load().get("features", []))
        pending = [f for f in features if not f.get("founder_approved")]
        approved = [f for f in features if f.get("founder_approved")]
        return {
            "total": len(features),
            "pending_count": len(pending),
            "approved_count": len(approved),
            "features": features,
        }

    def enable_attention_beep(self, enabled: bool = True) -> Dict[str, Any]:
        return set_sound_enabled(bool(enabled), workspace_root=self.ws)
