"""Targeted V3 Activation Integrity Closure verification tests."""
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
import pytest

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.self_dev.founder_auth import FounderAuthorizationValidator, CANDIDATE_V3_ID
from core.self_dev.genuine_ai_executor import GenuineAIExecutor
from core.self_dev.file_lock_journal import FileLockJournal
from core.council.intelligence_council import IntelligenceCouncilCoordinator, CouncilEscalationPlan, SpecialistRole
from core.self_dev.dev_activation import DevActivationWorkflow


def test_v3_extended_binding_enforces_campaign_scope_and_zero_spend(tmp_path):
    """Extended cryptographic binding must enforce approved_objective_ids, campaign_id, and $0.00 spend."""
    # Copy V3 manifest into isolated tmp workspace
    rc_dir = tmp_path / "release_candidates" / CANDIDATE_V3_ID
    rc_dir.mkdir(parents=True, exist_ok=True)
    src_manifest = _WS / "release_candidates" / CANDIDATE_V3_ID / "candidate_manifest.json"
    (rc_dir / "candidate_manifest.json").write_bytes(src_manifest.read_bytes())

    v = FounderAuthorizationValidator(workspace_root=tmp_path)
    digest = v.get_manifest_digest()
    assert digest is not None

    nonce = "abcdef0123456789abcdef0123456789"
    exp = "2099-01-01T00:00:00+00:00"
    objs = ["AUTODEV-OBJ-005", "AUTODEV-OBJ-006", "AUTODEV-OBJ-007", "AUTODEV-OBJ-008"]
    camp = "AUTODEV-BOUNDED-CAMPAIGN-V3-20261127"

    binding = v.compute_authorization_binding_sha256(
        founder_identity="j08daksh-byte",
        candidate_id=CANDIDATE_V3_ID,
        manifest_digest_sha256=digest,
        permitted_action="CAMPAIGN_ACTIVATION",
        nonce=nonce,
        expires_at=exp,
        approved_objective_ids=objs,
        campaign_id=camp,
        scope="DEV_ONLY_CAMPAIGN",
        zero_spend_limit_usd=0.0,
    )

    conf_file = tmp_path / "data" / "activation" / "founder_authorization.json"
    conf_file.parent.mkdir(parents=True, exist_ok=True)

    # 1. Tampered objective scope must fail closed with LOCAL_BINDING_MISMATCH
    conf_file.write_text(json.dumps({
        "founder_identity": "j08daksh-byte",
        "candidate_id": CANDIDATE_V3_ID,
        "campaign_id": camp,
        "manifest_digest_sha256": digest,
        "permitted_action": "CAMPAIGN_ACTIVATION",
        "approved_objective_ids": ["AUTODEV-OBJ-005"],  # tampered
        "nonce": nonce,
        "expires_at": exp,
        "scope": "DEV_ONLY_CAMPAIGN",
        "financial_expenditure_usd": 0.0,
        "authorization_binding_sha256": binding,
    }), encoding="utf-8")

    bad_res = v.validate_authorization(
        author="j08daksh-byte",
        candidate_id=CANDIDATE_V3_ID,
        action="CAMPAIGN_ACTIVATION",
        nonce=nonce,
        auth_payload={"manifest_digest_sha256": digest, "expires_at": exp},
    )
    assert bad_res["authorized"] is False
    assert bad_res["code"] == "LOCAL_BINDING_MISMATCH"

    # 2. Non-zero spend must fail closed with PAID_EXPENDITURE_REJECTED
    conf_file.write_text(json.dumps({
        "founder_identity": "j08daksh-byte",
        "candidate_id": CANDIDATE_V3_ID,
        "campaign_id": camp,
        "manifest_digest_sha256": digest,
        "permitted_action": "CAMPAIGN_ACTIVATION",
        "approved_objective_ids": objs,
        "nonce": nonce,
        "expires_at": exp,
        "scope": "DEV_ONLY_CAMPAIGN",
        "financial_expenditure_usd": 5.0,
        "authorization_binding_sha256": binding,
    }), encoding="utf-8")
    paid_res = v.validate_authorization(
        author="j08daksh-byte",
        candidate_id=CANDIDATE_V3_ID,
        action="CAMPAIGN_ACTIVATION",
        nonce=nonce,
        auth_payload={"manifest_digest_sha256": digest, "expires_at": exp},
    )
    assert paid_res["authorized"] is False
    assert paid_res["code"] == "PAID_EXPENDITURE_REJECTED"

    # 3. Valid extended binding succeeds and returns full scoped fields, then replay fails
    conf_file.write_text(json.dumps({
        "founder_identity": "j08daksh-byte",
        "candidate_id": CANDIDATE_V3_ID,
        "campaign_id": camp,
        "manifest_digest_sha256": digest,
        "permitted_action": "CAMPAIGN_ACTIVATION",
        "approved_objective_ids": objs,
        "nonce": nonce,
        "expires_at": exp,
        "scope": "DEV_ONLY_CAMPAIGN",
        "financial_expenditure_usd": 0.0,
        "authorization_binding_sha256": binding,
    }), encoding="utf-8")
    ok_res = v.validate_authorization(
        author="j08daksh-byte",
        candidate_id=CANDIDATE_V3_ID,
        action="CAMPAIGN_ACTIVATION",
        nonce=nonce,
        auth_payload={"manifest_digest_sha256": digest, "expires_at": exp},
    )
    assert ok_res["authorized"] is True
    assert ok_res["approved_objective_ids"] == objs
    assert ok_res["campaign_id"] == camp
    assert ok_res["financial_expenditure_usd"] == 0.0

    replay = v.validate_authorization(
        author="j08daksh-byte",
        candidate_id=CANDIDATE_V3_ID,
        action="CAMPAIGN_ACTIVATION",
        nonce=nonce,
        auth_payload={"manifest_digest_sha256": digest, "expires_at": exp},
    )
    assert replay["authorized"] is False
    assert replay["code"] == "REPLAY_ATTACK_DETECTED"


def test_file_lock_contention_halts_fail_closed(tmp_path):
    """FileLockJournal acquisition failure must halt campaign with HALTED_LOCK_CONTENTION."""
    (tmp_path / "core" / "self_dev").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "autonomous_dev").mkdir(parents=True, exist_ok=True)
    ex = GenuineAIExecutor(workspace_root=tmp_path, mock_provider=True)

    with patch.object(FileLockJournal, "acquire_lock", return_value=False):
        res = ex.execute_campaign_sequence(
            start_objective_id="AUTODEV-OBJ-005",
            max_objectives=1,
            campaign_id="TEST-LOCK-HALT",
        )
    assert res["status"] == "HALTED_LOCK_CONTENTION"
    assert "FILE_LOCK_CONTENTION" in res["halt_reason"]


def test_missing_critical_dependency_halts_fail_closed(tmp_path):
    """Missing FileLockJournal/RevisionEngine/Council dependency must halt fail-closed."""
    (tmp_path / "data" / "autonomous_dev").mkdir(parents=True, exist_ok=True)
    ex = GenuineAIExecutor(workspace_root=tmp_path, mock_provider=True)

    with patch("core.self_dev.file_lock_journal.FileLockJournal", side_effect=RuntimeError("missing lock journal")):
        res = ex.execute_campaign_sequence(
            start_objective_id="AUTODEV-OBJ-005",
            max_objectives=1,
        )
    assert res["status"] == "HALTED_SECURITY_FAILURE"
    assert "CRITICAL_DEPENDENCY_MISSING" in res["halt_reason"]


def test_hydrogen_escalation_does_not_claim_independent_provider(tmp_path):
    """Hydrogen Medium -> High escalation must set is_independent_provider=False and reasoning_escalation_only=True."""
    coord = IntelligenceCouncilCoordinator(workspace_root=tmp_path)
    plan = coord.assess_confidence_and_plan(
        objective_id="AUTODEV-OBJ-005",
        spec={"max_complexity": 3.0, "domain": "engineering"},
        attempt=2,
        is_simulated=True,
    )
    assert plan.use_multi_model is True
    assert plan.is_independent_provider is False
    assert plan.reasoning_escalation_only is True

    synth = coord.synthesize_and_reconcile_outcome(
        objective_id="AUTODEV-OBJ-005",
        plan=plan,
        sandbox_passed=True,
        sandbox_summary="All tests passed",
    )
    assert synth.is_independent_provider_consensus is False
    assert synth.escalation_classification == "REASONING_LEVEL_ESCALATION_SAME_FAMILY"


def test_v3_manifest_covers_full_v2_plus_p1_baseline():
    """V3 manifest must cover >= 75 artifacts (all 62 V2 baseline + P1/Hydrogen modules) and validate cleanly."""
    for root in (
        Path("E:/MILO/dev_workspaces/dev_M2_6"),
        Path("E:/MILO/dev_workspaces/dev_candidate_p0"),
    ):
        res = DevActivationWorkflow(workspace_root=root).validate_release_candidate()
        d = res.to_dict()
        assert d["is_valid"] is True, f"Invalid manifest in {root}: {d}"
        assert d["total_artifacts"] >= 75, f"Expected >=75 artifacts in {root}, got {d['total_artifacts']}"


def test_end_to_end_v3_campaign_activation_dispatch_pathway(tmp_path):
    """
    Reproduce actual V3 CAMPAIGN_ACTIVATION dispatch across:
    GitHubInboxManager -> FounderAuthorizationValidator -> DevActivationWorkflow -> GenuineAIExecutor
    without mocking any authorization layer.
    """
    import hashlib
    import shutil
    from datetime import datetime, timedelta, timezone
    from unittest.mock import MagicMock
    from core.self_dev.github_inbox import GitHubInboxManager, GitHubTaskRequest

    # Prepare isolated workspace with V3 manifest, github_inbox.json, and genuine_ai_executor marker
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "core" / "self_dev").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "activation").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "autonomous_dev").mkdir(parents=True, exist_ok=True)
    (tmp_path / "core" / "self_dev" / "genuine_ai_executor.py").write_text("# marker\n", encoding="utf-8")

    shutil.copy2(_WS / "config" / "github_inbox.json", tmp_path / "config" / "github_inbox.json")
    rc_dir = tmp_path / "release_candidates" / CANDIDATE_V3_ID
    rc_dir.mkdir(parents=True, exist_ok=True)
    m_dst = rc_dir / "candidate_manifest.json"
    shutil.copy2(_WS / "release_candidates" / CANDIDATE_V3_ID / "candidate_manifest.json", m_dst)
    digest = hashlib.sha256(m_dst.read_bytes()).hexdigest()

    nonce = "1234567890abcdef1234567890abcdef"
    exp = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    objs = ["AUTODEV-OBJ-005", "AUTODEV-OBJ-006", "AUTODEV-OBJ-007", "AUTODEV-OBJ-008"]
    camp = "AUTODEV-BOUNDED-CAMPAIGN-V3-20261127"

    binding = FounderAuthorizationValidator.compute_authorization_binding_sha256(
        founder_identity="j08daksh-byte",
        candidate_id=CANDIDATE_V3_ID,
        manifest_digest_sha256=digest,
        permitted_action="CAMPAIGN_ACTIVATION",
        nonce=nonce,
        expires_at=exp,
        approved_objective_ids=objs,
        campaign_id=camp,
        scope="DEV_ONLY_CAMPAIGN",
        zero_spend_limit_usd=0.0,
    )
    (tmp_path / "data" / "activation" / "founder_authorization.json").write_text(
        json.dumps({
            "founder_identity": "j08daksh-byte",
            "candidate_id": CANDIDATE_V3_ID,
            "campaign_id": camp,
            "manifest_digest_sha256": digest,
            "permitted_action": "CAMPAIGN_ACTIVATION",
            "approved_objective_ids": objs,
            "nonce": nonce,
            "expires_at": exp,
            "scope": "DEV_ONLY_CAMPAIGN",
            "financial_expenditure_usd": 0.0,
            "authorization_binding_sha256": binding,
        }),
        encoding="utf-8",
    )

    mock_client = MagicMock()
    mock_client.post_comment.return_value = {"id": 999999}
    mgr = GitHubInboxManager(workspace_root=tmp_path, client=mock_client)

    task = GitHubTaskRequest(
        task_id="GH-TEST-V3-DISPATCH-01",
        issue_number=1,
        comment_id=1001,
        author="j08daksh-byte",
        task_type="activate",
        payload={
            "candidate_id": CANDIDATE_V3_ID,
            "manifest_digest_sha256": digest,
            "permitted_action": "CAMPAIGN_ACTIVATION",
            "nonce": nonce,
            "expires_at": exp,
            "envelope": {
                "candidate_id": CANDIDATE_V3_ID,
                "manifest_digest_sha256": digest,
                "permitted_action": "CAMPAIGN_ACTIVATION",
                "nonce": nonce,
                "expires_at": exp,
                "mock_provider": False,
            },
        },
        raw_text="activate v3",
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    # Patch only the CLI subprocess invocation inside execute_authorized_objective to verify
    # that authorization propagation reaches live execution WITHOUT hitting FOUNDER_AUTHORIZATION_REQUIRED.
    observed_calls = []

    def fake_exec_auth_obj(self, objective_id, task_id, author, authorization_token=None, next_objective_id=None, auth_context=None):
        ok, reason = self.validate_cryptographic_auth_context(auth_context, authorization_token)
        assert ok, f"Internal gate rejected auth_context: {reason}"
        self.validate_objective_authorization(objective_id, author, authorization_token=authorization_token, auth_context=auth_context)
        observed_calls.append(objective_id)
        from core.self_dev.genuine_ai_executor import AcceptanceExecutionReceipt, ModelExecutionTelemetry
        r_path = self.receipts_dir / f"RECEIPT-{objective_id}-TEST.json"
        return AcceptanceExecutionReceipt(
            receipt_id=f"RECEIPT-{objective_id}-TEST",
            objective_id=objective_id,
            task_id=task_id,
            title=objective_id,
            author=author,
            status="VERIFIED_SUCCESS",
            model_telemetry=ModelExecutionTelemetry(
                is_genuine_ai=True,
                model_name="gemini-4-hydrogen-medium",
                provider_mode="LIVE_ANTIGRAVITY_CLI",
                prompt_tokens=10,
                completion_tokens=10,
                total_tokens=20,
                cost_usd=0.0,
                duration_seconds=0.1,
                invoked_at=datetime.now(timezone.utc).isoformat(),
                cli_permission_audit={"verified": True},
            ),
            sandbox_results={"exit_code": 0, "status": "PASSED", "offline_enforced": True, "network_attempted": False},
            deliverable_files=[],
            durable_receipt_path=str(r_path),
            next_eligible_objective_id=next_objective_id,
        )

    with patch.object(GenuineAIExecutor, "execute_authorized_objective", fake_exec_auth_obj):
        result = mgr.execute_task(task)

    assert result["status"] == "AUTHORIZED_DEV_ONLY", f"Unexpected dispatch result: {result}"
    assert result["dispatch_result"]["status"] == "CAMPAIGN_COMPLETED"
    assert result["dispatch_result"]["executed_objectives"] == objs
    assert observed_calls == objs, f"Expected {objs}, got {observed_calls}"


def test_cumulative_campaign_accounting_counts_only_genuine_live_history(tmp_path):
    """Cumulative accounting counts verified prior live objectives toward max_objectives, never simulated ones."""
    (tmp_path / "data" / "autonomous_dev" / "receipts").mkdir(parents=True, exist_ok=True)
    rc_dir = tmp_path / "release_candidates" / CANDIDATE_V3_ID
    rc_dir.mkdir(parents=True, exist_ok=True)
    (rc_dir / "candidate_manifest.json").write_text("{}", encoding="utf-8")

    # Seed continuation_journal.json with genuine AUTODEV-OBJ-005 and simulated AUTODEV-OBJ-006
    (tmp_path / "data" / "autonomous_dev" / "continuation_journal.json").write_text(
        json.dumps({
            "version": "1.0.0",
            "journal_kind": "LIVE_GENUINE",
            "executions": {
                "AUTODEV-OBJ-005": {
                    "receipt_id": "RECEIPT-AUTODEV-OBJ-005-LIVE",
                    "status": "VERIFIED_SUCCESS",
                    "is_genuine_ai": True,
                    "provider_mode": "LIVE_ANTIGRAVITY_CLI",
                },
                "AUTODEV-OBJ-006": {
                    "receipt_id": "RECEIPT-AUTODEV-OBJ-006-SIM",
                    "status": "VERIFIED_SUCCESS",
                    "is_genuine_ai": False,
                    "provider_mode": "MOCKED_PRE_ACTIVATION",
                },
            },
        }),
        encoding="utf-8",
    )

    ex = GenuineAIExecutor(workspace_root=tmp_path, mock_provider=False)
    auth_ctx = {
        "authorized": True,
        "founder_identity": "j08daksh-byte",
        "permitted_action": "CAMPAIGN_ACTIVATION",
        "manifest_digest_sha256": "a" * 64,
        "nonce": "1234567890abcdef1234567890abcdef",
        "verified_at": "2026-11-27T00:00:00+00:00",
        "verification_method": "CRYPTOGRAPHIC_MANIFEST_NONCE_LOCAL_CONFIRMATION",
        "approved_objective_ids": ["AUTODEV-OBJ-005", "AUTODEV-OBJ-006"],
        "campaign_id": "AUTODEV-BOUNDED-CAMPAIGN-V3-20261127",
        "financial_expenditure_usd": 0.0,
    }

    from core.self_dev.genuine_ai_executor import AcceptanceExecutionReceipt, ModelExecutionTelemetry

    executed = []

    def fake_exec(self, objective_id, task_id, author, authorization_token=None, next_objective_id=None, auth_context=None):
        executed.append(objective_id)
        rp = self.receipts_dir / f"RECEIPT-{objective_id}-LIVE.json"
        r = AcceptanceExecutionReceipt(
            receipt_id=f"RECEIPT-{objective_id}-LIVE",
            objective_id=objective_id,
            task_id=task_id,
            title=objective_id,
            author=author,
            status="VERIFIED_SUCCESS",
            model_telemetry=ModelExecutionTelemetry(
                is_genuine_ai=True,
                model_name="gemini-4-hydrogen-medium",
                provider_mode="LIVE_ANTIGRAVITY_CLI",
                prompt_tokens=10,
                completion_tokens=10,
                total_tokens=20,
                cost_usd=0.0,
                duration_seconds=0.1,
                invoked_at="2026-11-27T00:00:00+00:00",
                cli_permission_audit={"verified": True},
            ),
            sandbox_results={"exit_code": 0, "status": "SUCCESS", "offline_enforced": True, "network_attempted": False},
            deliverable_files=[],
            durable_receipt_path=str(rp),
            next_eligible_objective_id=next_objective_id,
        )
        rp.write_text(json.dumps(r.to_dict()), encoding="utf-8")
        return r

    with patch.object(GenuineAIExecutor, "execute_authorized_objective", fake_exec):
        res = ex.execute_campaign_sequence(
            start_objective_id="AUTODEV-OBJ-005",
            max_objectives=2,
            auth_context=auth_ctx,
            approved_objective_ids=["AUTODEV-OBJ-005", "AUTODEV-OBJ-006"],
        )

    assert executed == ["AUTODEV-OBJ-006"]  # 005 skipped (live verified), 006 NOT skipped (simulated)
    assert res["prior_verified_in_scope"] == ["AUTODEV-OBJ-005"]
    assert res["cumulative_completed_count"] == 2
    assert res["status"] == "CAMPAIGN_COMPLETED"
    assert res["acceptance_review"]["acceptance_classification"] == "ACCEPTED_GENUINE_LIVE_CAMPAIGN"

