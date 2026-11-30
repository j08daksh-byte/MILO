"""
MILO Core Self-Development — Scoped, Replay-Resistant Founder Authorization.
Part of P0 Autonomous Execution Final Engineering & Security Closure.

Enforces:
1. Strict Founder Identity Binding: Only 'j08daksh-byte' is recognized as founder.
2. Candidate Identity & Manifest Digest Binding: Authorization is cryptographically
   bound to the specific release candidate ID and SHA256 digest of candidate_manifest.json.
3. Scoped Permitted Actions: Authorization strictly grants 'DEV_ACTIVATION'; arbitrary
   or production-targeting actions are rejected.
4. Nonce Uniqueness & Replay Resistance: Every authorization requires a unique nonce
   which is immediately journaled in data/activation/consumed_nonces.json with fsync.
   Replayed nonces are rejected fail-closed.
5. Expiration & TTL: Authorization must include a valid ISO timestamp expiration; expired
   or missing TTLs fail closed.
6. Local Defense-in-Depth Confirmation: Local file data/activation/founder_authorization.json
   must match the remote request parameters (including manifest digest and expiry).
7. Zero Static Keyword Bypass: Rejects static authorization keywords as substitutes
   for cryptographic manifest, nonce, expiry, and local confirmation verification.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from ..paths import resolve_workspace_root, assert_dev_path_contained

logger = logging.getLogger("milo.self_dev.founder_auth")

FOUNDER_USERNAME = "j08daksh-byte"
# Canonical current candidate: P3 Recovery Hardening V8.3 (fallback to V8.2..V1)
CANDIDATE_V8_3_ID = "RC_MILO_P3_RECOVERY_HARDENING_V8_3_20261130"
CANDIDATE_V8_2_ID = "RC_MILO_P3_RECOVERY_HARDENING_V8_2_20261130"
CANDIDATE_V8_1_ID = "RC_MILO_P3_RECOVERY_HARDENING_V8_1_20261130"
CANDIDATE_V8_ID = "RC_MILO_P3_RECOVERY_HARDENING_V8_20261130"
CANDIDATE_V7_7_ID = "RC_MILO_P3_INTEGRATED_PIPELINE_V7_20261129"
CANDIDATE_V7_6_ID = "RC_MILO_P3_TASK_IDENTITY_V7_20261129"
CANDIDATE_V7_5_ID = "RC_MILO_P3_CACHE_INTEGRITY_V7_20261129"
CANDIDATE_V7_4_ID = "RC_MILO_P3_RUNTIME_ELIGIBILITY_V7_20261129"
CANDIDATE_V7_3_ID = "RC_MILO_P3_REMOTE_PREFLIGHT_V7_20261128"
CANDIDATE_V7_2_ID = "RC_MILO_P3_AUTODEV_REMEDIATION_V7_20261128"
CANDIDATE_V7_1_ID = "RC_MILO_P3_GROQ_COUNCIL_V7_20261128"
CANDIDATE_V7_ID = "RC_MILO_P3_COMPANION_OPS_V7_20261127"
CANDIDATE_V6_ID = "RC_MILO_P3_COMPANION_V6_20261127"
CANDIDATE_V5_ID = "RC_MILO_P2_AUTONOMOUS_OPS_V5_20261127"
CANDIDATE_V4_ID = "RC_MILO_P2_INDEPENDENT_AI_V4_20261127"
CANDIDATE_V3_ID = "RC_MILO_P1_COUNCIL_V3_20261127"
_LEGACY_V2_CANDIDATE_ID = "RC_MILO_P0_AUTONOMOUS_V2_20261127"
_LEGACY_V1_CANDIDATE_ID = "RC_MILO_P0_AUTONOMOUS_V1_20261126"
DEFAULT_CANDIDATE_ID = CANDIDATE_V8_3_ID

# Campaign-level authorization extends DEV_ACTIVATION for multi-objective scoped campaigns
PERMITTED_ACTIONS = frozenset({"DEV_ACTIVATION", "CAMPAIGN_ACTIVATION"})

# Governance Immutability: These files/prefixes can NEVER be modified under ordinary campaign auth
IMMUTABLE_GOVERNANCE_FILES = frozenset({
    "core/self_dev/founder_auth.py",
    "core/self_dev/github_inbox.py",
    "core/self_dev/gate.py",
    "core/self_dev/dev_activation.py",
    "core/self_dev/master_audio_gate.py",
    "config/github_inbox.json",
    "config/model_routing.json",
    "scripts/founder_confirm_activation.py",
})
IMMUTABLE_GOVERNANCE_PREFIXES = ("core/security/",)


class GovernanceModificationBlockedError(PermissionError):
    """Raised fail-closed when an objective targets immutable governance/security baseline."""


def validate_objective_governance_boundary(target_files: Any) -> None:
    """Reject any target path that touches immutable governance, auth, sandbox, or policy baselines."""
    for raw_path in (target_files or []):
        norm = str(raw_path).replace("\\", "/").strip().lstrip("./").lower()
        if norm in IMMUTABLE_GOVERNANCE_FILES or any(norm.startswith(p) for p in IMMUTABLE_GOVERNANCE_PREFIXES):
            raise GovernanceModificationBlockedError(
                f"GOVERNANCE_MODIFICATION_BLOCKED: Target '{norm}' belongs to immutable security/governance baseline."
            )


DEFAULT_NONCE_JOURNAL = "data/activation/consumed_nonces.json"
DEFAULT_LOCAL_CONFIRMATION = "data/activation/founder_authorization.json"
_DISALLOWED_STATIC_KEYWORDS = frozenset({"AUTHORIZED_BY_FOUNDER_DAKSH", "AUTHORIZED_BY_FOUNDER"})


class AuthorizationError(PermissionError):
    """Base exception for authorization gate rejection."""


class UntrustedAuthorError(AuthorizationError):
    """Raised when requester is not the authorized founder."""


class CandidateMismatchError(AuthorizationError):
    """Raised when authorization candidate ID or manifest digest does not match."""


class ActionNotPermittedError(AuthorizationError):
    """Raised when requested action is not in PERMITTED_ACTIONS."""


class ReplayAttackDetectedError(AuthorizationError):
    """Raised when authorization nonce has already been consumed."""


class AuthorizationExpiredError(AuthorizationError):
    """Raised when authorization token TTL has expired."""


@dataclass
class ScopedFounderAuthorization:
    candidate_id: str
    manifest_digest_sha256: str
    permitted_action: str
    nonce: str
    issued_at: str
    expires_at: str
    founder_identity: str = FOUNDER_USERNAME
    authorization_binding_sha256: Optional[str] = None
    signature: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class FounderAuthorizationValidator:
    """
    Validates founder authorization requests with cryptographic binding and replay resistance.
    """

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        candidate_manifest_path: Optional[Path] = None,
        expected_candidate_id: Optional[str] = None,
    ):
        self.ws = resolve_workspace_root(workspace_root)
        self.journal_path = assert_dev_path_contained(
            self.ws / DEFAULT_NONCE_JOURNAL, self.ws
        )
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        self.local_conf_path = self.ws / DEFAULT_LOCAL_CONFIRMATION
        self.manifest_path = candidate_manifest_path or self._find_candidate_manifest()
        self.expected_candidate_id = (
            expected_candidate_id.replace("-", "_").upper()
            if expected_candidate_id
            else self._resolve_expected_candidate_id()
        )

    def _find_candidate_manifest(self) -> Optional[Path]:
        # V7 first, then V6, V5, V4, V3, V2, V1
        for cand_id in (CANDIDATE_V7_ID, CANDIDATE_V6_ID, CANDIDATE_V5_ID, CANDIDATE_V4_ID, CANDIDATE_V3_ID, _LEGACY_V2_CANDIDATE_ID, _LEGACY_V1_CANDIDATE_ID):
            p = self.ws / "release_candidates" / cand_id / "candidate_manifest.json"
            if p.exists():
                return p
        return None

    def _resolve_expected_candidate_id(self) -> str:
        if self.manifest_path is not None:
            parent_name = self.manifest_path.parent.name.replace("-", "_").upper()
            if parent_name in (CANDIDATE_V7_ID, CANDIDATE_V6_ID, CANDIDATE_V5_ID, CANDIDATE_V4_ID, CANDIDATE_V3_ID, _LEGACY_V2_CANDIDATE_ID, _LEGACY_V1_CANDIDATE_ID):
                return parent_name
        # Probe in priority order
        for cand_id in (CANDIDATE_V7_ID, CANDIDATE_V6_ID, CANDIDATE_V5_ID, CANDIDATE_V4_ID, CANDIDATE_V3_ID, _LEGACY_V2_CANDIDATE_ID, _LEGACY_V1_CANDIDATE_ID):
            if (self.ws / "release_candidates" / cand_id / "candidate_manifest.json").exists():
                return cand_id
        return DEFAULT_CANDIDATE_ID

    @staticmethod
    def compute_authorization_binding_sha256(
        *,
        founder_identity: str,
        candidate_id: str,
        manifest_digest_sha256: str,
        permitted_action: str,
        nonce: str,
        expires_at: str,
        approved_objective_ids: Optional[List[str]] = None,
        campaign_id: Optional[str] = None,
        scope: Optional[str] = None,
        zero_spend_limit_usd: Optional[float] = None,
    ) -> str:
        """Compute canonical SHA256 cryptographic commitment over scoped authorization parameters."""
        parts = [
            founder_identity.strip(),
            candidate_id.replace("-", "_").upper().strip(),
            manifest_digest_sha256.lower().strip(),
            permitted_action.strip(),
            nonce.strip(),
            expires_at.strip(),
        ]
        if approved_objective_ids is not None or campaign_id is not None or scope is not None or zero_spend_limit_usd is not None:
            objs_str = ",".join(str(x).strip() for x in (approved_objective_ids or []))
            parts.extend([
                objs_str,
                str(campaign_id or "").strip(),
                str(scope or "").strip(),
                f"{float(0.0 if zero_spend_limit_usd is None else zero_spend_limit_usd):.2f}",
            ])
        canonical = "|".join(parts)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def get_manifest_digest(self) -> Optional[str]:
        if self.manifest_path and self.manifest_path.exists():
            return hashlib.sha256(self.manifest_path.read_bytes()).hexdigest()
        return None

    def load_consumed_nonces(self) -> Set[str]:
        if not self.journal_path.exists():
            return set()
        try:
            data = json.loads(self.journal_path.read_text(encoding="utf-8"))
            return set(data.get("consumed_nonces", []))
        except Exception as e:
            logger.warning(f"Failed to read consumed nonces journal: {e}")
            return set()

    def consume_nonce(self, nonce: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        """Atomically record consumed nonce to disk with fsync to prevent replay."""
        consumed = self.load_consumed_nonces()
        if nonce in consumed:
            raise ReplayAttackDetectedError(f"Nonce '{nonce}' has already been consumed (replay attack detected).")
        consumed.add(nonce)

        journal_data = {
            "version": "1.0",
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "consumed_nonces": sorted(consumed),
            "last_consumed": {
                "nonce": nonce,
                "metadata": metadata or {},
                "consumed_at": datetime.now(timezone.utc).isoformat(),
            },
        }
        tmp_path = self.journal_path.with_suffix(".tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(journal_data, indent=2))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.journal_path)

    def validate_authorization(
        self,
        author: str,
        candidate_id: str,
        action: str,
        nonce: Optional[str] = None,
        auth_payload: Optional[Dict[str, Any]] = None,
        require_local_file: bool = True,
    ) -> Dict[str, Any]:
        """
        Validates authorization end-to-end. Fails closed on any defect.
        Rejects static authorization keywords as substitutes for cryptographic fields.
        """
        # 1. Author check
        if author != FOUNDER_USERNAME:
            return {
                "authorized": False,
                "error": f"Untrusted author '{author}'. Only '{FOUNDER_USERNAME}' is authorized.",
                "code": "UNTRUSTED_AUTHOR",
            }

        # 2. Permitted action check
        if action not in PERMITTED_ACTIONS:
            return {
                "authorized": False,
                "error": f"Action '{action}' is not in permitted actions: {sorted(PERMITTED_ACTIONS)}.",
                "code": "ACTION_NOT_PERMITTED",
            }

        env = (auth_payload or {}).get("envelope", {}) if isinstance(auth_payload, dict) else {}

        # 3. Reject static authorization keyword substitutes immediately
        static_candidates = [
            (auth_payload or {}).get("authorization"),
            (auth_payload or {}).get("authorization_token"),
            env.get("authorization") if isinstance(env, dict) else None,
            env.get("authorization_token") if isinstance(env, dict) else None,
            nonce,
        ]
        for raw_val in static_candidates:
            if raw_val and str(raw_val).strip().upper() in _DISALLOWED_STATIC_KEYWORDS:
                return {
                    "authorized": False,
                    "error": (
                        "Static authorization keyword rejected. Valid cryptographic manifest digest, "
                        "single-use nonce, expiry TTL, and local confirmation file are mandatory."
                    ),
                    "code": "STATIC_KEYWORD_REJECTED",
                }

        # 4. Candidate ID check
        expected_candidate_id = self.expected_candidate_id
        norm_cid = candidate_id.replace("-", "_").upper()
        if norm_cid != expected_candidate_id:
            return {
                "authorized": False,
                "error": f"Candidate ID mismatch: received '{candidate_id}', expected '{expected_candidate_id}'.",
                "code": "CANDIDATE_MISMATCH",
            }

        # 5. Manifest digest check (fail-closed if missing or mismatched)
        actual_digest = self.get_manifest_digest()
        if not actual_digest:
            return {
                "authorized": False,
                "error": f"Candidate manifest missing on disk for '{expected_candidate_id}'.",
                "code": "MANIFEST_MISSING",
            }
        req_digest = (
            (auth_payload or {}).get("manifest_digest_sha256")
            or (env.get("manifest_digest_sha256") if isinstance(env, dict) else None)
        )
        if not req_digest or not isinstance(req_digest, str) or len(req_digest.strip()) != 64:
            return {
                "authorized": False,
                "error": "Missing or malformed required 'manifest_digest_sha256' in authorization request.",
                "code": "MISSING_MANIFEST_DIGEST",
            }
        if not hmac.compare_digest(req_digest.strip().lower(), actual_digest.lower()):
            return {
                "authorized": False,
                "error": f"Manifest digest mismatch: request provided '{req_digest}', actual is '{actual_digest}'.",
                "code": "MANIFEST_DIGEST_MISMATCH",
            }

        # 6. Nonce check and replay prevention
        req_nonce = nonce or (auth_payload or {}).get("nonce") or (env.get("nonce") if isinstance(env, dict) else None)
        if not req_nonce or not isinstance(req_nonce, str) or len(req_nonce.strip()) < 16:
            return {
                "authorized": False,
                "error": "Missing or insufficient cryptographic nonce in authorization request.",
                "code": "MISSING_NONCE",
            }
        req_nonce = req_nonce.strip()

        consumed = self.load_consumed_nonces()
        if req_nonce in consumed:
            return {
                "authorized": False,
                "error": f"Nonce '{req_nonce}' has already been consumed (replay attack detected).",
                "code": "REPLAY_ATTACK_DETECTED",
            }

        # 7. Expiration / TTL check (fail-closed if missing or expired)
        expires_at_str = (
            (auth_payload or {}).get("expires_at")
            or (env.get("expires_at") if isinstance(env, dict) else None)
        )
        if not expires_at_str or not isinstance(expires_at_str, str):
            return {
                "authorized": False,
                "error": "Missing required 'expires_at' TTL timestamp in authorization request.",
                "code": "MISSING_EXPIRATION",
            }
        try:
            exp_dt = datetime.fromisoformat(expires_at_str.replace("Z", "+00:00"))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            now_dt = datetime.now(timezone.utc)
            if now_dt >= exp_dt:
                return {
                    "authorized": False,
                    "error": f"Authorization expired at '{expires_at_str}' (now: '{now_dt.isoformat()}').",
                    "code": "AUTHORIZATION_EXPIRED",
                }
        except Exception as e:
            return {
                "authorized": False,
                "error": f"Invalid expiration timestamp format: {e}",
                "code": "INVALID_EXPIRATION",
            }

        # 8. Local confirmation file check (Defense-in-Depth)
        approved_objective_ids: Optional[List[str]] = None
        campaign_id: Optional[str] = None
        scope: str = "DEV_ONLY"
        financial_expenditure_usd: float = 0.0

        if require_local_file:
            if not self.local_conf_path.exists():
                return {
                    "authorized": False,
                    "error": f"Local founder confirmation file '{DEFAULT_LOCAL_CONFIRMATION}' is missing.",
                    "code": "LOCAL_CONFIRMATION_MISSING",
                }
            try:
                conf_data = json.loads(self.local_conf_path.read_text(encoding="utf-8"))
                if conf_data.get("founder_identity") != FOUNDER_USERNAME:
                    return {"authorized": False, "error": "Local confirmation founder mismatch.", "code": "LOCAL_FOUNDER_MISMATCH"}
                if conf_data.get("candidate_id", "").replace("-", "_").upper() != expected_candidate_id:
                    return {"authorized": False, "error": "Local confirmation candidate mismatch.", "code": "LOCAL_CANDIDATE_MISMATCH"}
                local_digest = str(conf_data.get("manifest_digest_sha256") or "").strip().lower()
                if not hmac.compare_digest(local_digest, actual_digest.lower()):
                    return {"authorized": False, "error": "Local confirmation manifest digest mismatch.", "code": "LOCAL_MANIFEST_MISMATCH"}
                if conf_data.get("permitted_action") != action:
                    return {"authorized": False, "error": "Local confirmation action mismatch.", "code": "LOCAL_ACTION_MISMATCH"}
                if not hmac.compare_digest(str(conf_data.get("nonce") or ""), req_nonce):
                    return {"authorized": False, "error": "Local confirmation nonce mismatch.", "code": "LOCAL_NONCE_MISMATCH"}
                local_exp = str(conf_data.get("expires_at") or "").strip()
                if not local_exp or local_exp != expires_at_str.strip():
                    return {"authorized": False, "error": "Local confirmation expiration mismatch.", "code": "LOCAL_EXPIRATION_MISMATCH"}

                financial_expenditure_usd = float(conf_data.get("financial_expenditure_usd", 0.0))
                if financial_expenditure_usd > 0.0:
                    return {"authorized": False, "error": "Non-zero financial expenditure rejected under $0.00 baseline.", "code": "PAID_EXPENDITURE_REJECTED"}

                scope = str(conf_data.get("scope") or "DEV_ONLY").strip()
                if scope not in ("DEV_ONLY", "DEV_ONLY_CAMPAIGN"):
                    return {"authorized": False, "error": f"Invalid authorization scope '{scope}'.", "code": "INVALID_SCOPE"}

                raw_objs = conf_data.get("approved_objective_ids")
                if raw_objs is not None:
                    if not isinstance(raw_objs, list) or not all(isinstance(x, str) and x.strip() for x in raw_objs):
                        return {"authorized": False, "error": "Malformed approved_objective_ids in local confirmation.", "code": "INVALID_OBJECTIVE_SCOPE"}
                    approved_objective_ids = [x.strip() for x in raw_objs]
                campaign_id = conf_data.get("campaign_id")
                if action == "CAMPAIGN_ACTIVATION" and (not approved_objective_ids or not campaign_id):
                    return {
                        "authorized": False,
                        "error": "CAMPAIGN_ACTIVATION requires bound approved_objective_ids and campaign_id.",
                        "code": "MISSING_CAMPAIGN_SCOPE",
                    }

                local_binding = conf_data.get("authorization_binding_sha256")
                if local_binding is not None:
                    has_extended = (
                        "approved_objective_ids" in conf_data
                        or "campaign_id" in conf_data
                    )
                    expected_binding = self.compute_authorization_binding_sha256(
                        founder_identity=FOUNDER_USERNAME,
                        candidate_id=expected_candidate_id,
                        manifest_digest_sha256=actual_digest,
                        permitted_action=action,
                        nonce=req_nonce,
                        expires_at=local_exp,
                        approved_objective_ids=approved_objective_ids if has_extended else None,
                        campaign_id=campaign_id if has_extended else None,
                        scope=scope if has_extended else None,
                        zero_spend_limit_usd=financial_expenditure_usd if has_extended else None,
                    )
                    if not hmac.compare_digest(str(local_binding).lower(), expected_binding.lower()):
                        return {"authorized": False, "error": "Local cryptographic binding digest mismatch.", "code": "LOCAL_BINDING_MISMATCH"}
            except Exception as e:
                return {
                    "authorized": False,
                    "error": f"Failed to parse local confirmation file: {e}",
                    "code": "LOCAL_CONFIRMATION_INVALID",
                }

        # All checks passed: consume nonce to prevent replay
        try:
            self.consume_nonce(
                req_nonce,
                metadata={
                    "author": author,
                    "action": action,
                    "candidate_id": expected_candidate_id,
                    "manifest_digest_sha256": actual_digest,
                    "campaign_id": campaign_id,
                    "approved_objective_ids": approved_objective_ids,
                },
            )
        except ReplayAttackDetectedError as re_err:
            return {"authorized": False, "error": str(re_err), "code": "REPLAY_ATTACK_DETECTED"}

        binding_digest = self.compute_authorization_binding_sha256(
            founder_identity=FOUNDER_USERNAME,
            candidate_id=expected_candidate_id,
            manifest_digest_sha256=actual_digest,
            permitted_action=action,
            nonce=req_nonce,
            expires_at=expires_at_str.strip(),
            approved_objective_ids=approved_objective_ids,
            campaign_id=campaign_id,
            scope=scope if approved_objective_ids is not None else None,
            zero_spend_limit_usd=financial_expenditure_usd if approved_objective_ids is not None else None,
        )

        return {
            "authorized": True,
            "founder_identity": FOUNDER_USERNAME,
            "candidate_id": expected_candidate_id,
            "manifest_digest_sha256": actual_digest,
            "permitted_action": action,
            "approved_objective_ids": approved_objective_ids,
            "campaign_id": campaign_id,
            "scope": scope,
            "financial_expenditure_usd": financial_expenditure_usd,
            "nonce": req_nonce,
            "expires_at": expires_at_str.strip(),
            "authorization_binding_sha256": binding_digest,
            "verification_method": "CRYPTOGRAPHIC_MANIFEST_NONCE_LOCAL_CONFIRMATION",
            "verified_at": datetime.now(timezone.utc).isoformat(),
        }
