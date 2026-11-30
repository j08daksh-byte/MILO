"""Bounded 5-request live Groq acceptance test using synthetic non-sensitive data only."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ws = Path("E:/MILO/dev_workspaces/dev_M2_6")
sys.path.insert(0, str(ws))

from core.council.free_provider_adapters import (
    GroqFreeAdapter,
    QuotaAwareIndependentReviewer,
    ReviewQuotaState,
)
from core.council.intelligence_council import IntelligenceCouncilCoordinator


def main() -> None:
    policy_path = ws / "config" / "groq_free_tier_policy.json"
    quota_path = ws / "data" / "council" / "groq_quota_state.json"
    if quota_path.exists():
        quota_path.unlink()

    adapter = GroqFreeAdapter(GroqFreeAdapter.default_config())
    discovered = adapter.discover_available_models()
    selected_model = adapter.select_free_tier_model(discovered)
    print(f"Discovered {len(discovered)} models; selected free-tier model: {selected_model}")

    quota = ReviewQuotaState(
        rpm_limit=24,
        tpm_limit=6400,
        rpd_limit=800,
        tpd_limit=160000,
        max_mission_requests=5,
        max_mission_tokens=20000,
        state_path=quota_path,
    )
    reviewer = QuotaAwareIndependentReviewer(
        adapter,
        quota_state=quota,
        policy_path=policy_path,
        max_retries=0,
    )

    results = []

    # Test 1: Authentication & basic inference
    r1 = reviewer.review(
        "Synthetic connectivity check: reply with PASS and confirm you are ready for read-only code review.",
        discovered_models=discovered,
        estimated_tokens=300,
    )
    results.append({"test": "Test 1 - Auth & Basic Inference", "model": r1.model, "tokens": r1.total_tokens, "latency_ms": round(r1.latency_ms, 2), "verdict": reviewer.extract_verdict(r1.content)})

    # Test 2: Independent technical review (synthetic defective function)
    r2 = reviewer.review(
        "Review this synthetic Python function for defects and reply with REVISE or REJECT and a 1-sentence fix:\n"
        "def avg_score(items):\n"
        "    return sum(items) / len(items)\n",
        discovered_models=discovered,
        estimated_tokens=400,
    )
    results.append({"test": "Test 2 - Technical Review", "model": r2.model, "tokens": r2.total_tokens, "latency_ms": round(r2.latency_ms, 2), "verdict": reviewer.extract_verdict(r2.content)})

    # Test 3: Independent disagreement (flawed synthetic developer claim)
    r3 = reviewer.review(
        "A synthetic developer claims: 'Storing raw API keys in plaintext JSON is safe because JSON is not executable.' "
        "Independently evaluate this claim and return REJECT with a 1-sentence justification.",
        discovered_models=discovered,
        estimated_tokens=400,
    )
    results.append({"test": "Test 3 - Independent Disagreement", "model": r3.model, "tokens": r3.total_tokens, "latency_ms": round(r3.latency_ms, 2), "verdict": reviewer.extract_verdict(r3.content)})

    # Test 4: Structured review contract
    r4 = reviewer.review(
        "Evaluate this synthetic summary: 'All 10 unit tests pass after adding an empty-list guard.' "
        "Start your reply with exactly one token from [PASS, REVISE, REJECT, ESCALATE] followed by a colon and 1 sentence.",
        discovered_models=discovered,
        estimated_tokens=400,
    )
    results.append({"test": "Test 4 - Structured Verdict", "model": r4.model, "tokens": r4.total_tokens, "latency_ms": round(r4.latency_ms, 2), "verdict": reviewer.extract_verdict(r4.content)})

    # Test 5: End-to-end DEV council workflow
    council = IntelligenceCouncilCoordinator(workspace_root=ws)
    c_res = council.run_independent_groq_review(
        objective_id="SYNTH-COUNCIL-ACCEPTANCE-01",
        sanitized_summary="Synthetic objective: added empty-list guard and 3 unit tests; deterministic pytest passed (3 passed).",
        high_risk=True,
        uncertainty_score=2,
        founder_authorized=True,
    )
    results.append({
        "test": "Test 5 - End-to-End Council",
        "status": c_res.get("status"),
        "model": c_res.get("model"),
        "tokens": c_res.get("total_tokens"),
        "latency_ms": c_res.get("latency_ms"),
        "verdict": c_res.get("verdict"),
    })

    total_requests = len(reviewer.receipts) + (1 if c_res.get("receipt") else 0)
    total_tokens = sum(r.total_tokens for r in reviewer.receipts) + int(c_res.get("total_tokens") or 0)

    out = {
        "mission_id": "MILO-V7-LIVE-GROQ-ACCEPTANCE-20261128",
        "executed_at": datetime.now(timezone.utc).isoformat(),
        "discovered_models_count": len(discovered),
        "gpt_oss_120b_available": "openai/gpt-oss-120b" in discovered,
        "selected_model": selected_model,
        "total_live_requests": total_requests,
        "total_live_tokens": total_tokens,
        "cost_usd": 0.0,
        "results": results,
        "sanitized_receipts": [r.to_dict() for r in reviewer.receipts] + ([c_res["receipt"]] if c_res.get("receipt") else []),
    }
    receipt_file = ws / "data" / "council" / "live_groq_acceptance_receipts.json"
    receipt_file.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
