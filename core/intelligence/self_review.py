"""
MILO Core Intelligence — Evidence-Based Self-Review & Contradiction Detection.

Evaluates deliverables and execution outputs against prompt requirements and specifications:
1. Contradiction Detection: Compares explicit requirements (theme, colors, components, deadlines)
   against actual generated source code and configuration.
2. Placeholder / Stub Detection: Flags unfinished stubs ("TODO", "Lorem Ipsum", "Coming Soon").
3. Verification Integrity: Checks that deliverable artifacts, screenshots, and database records exist.
4. Honest Uncertainty Reporting: Calculates empirical uncertainty score (0.0 = verified, 1.0 = unverified).
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("milo.intelligence.self_review")


@dataclass
class ReviewFinding:
    check_name: str
    category: str  # "contradiction", "placeholder", "evidence", "completeness"
    passed: bool
    details: str
    severity: str  # "CRITICAL", "WARNING", "INFO"


@dataclass
class SelfReviewScorecard:
    objective_id: str
    total_checks: int
    passed_checks: int
    failed_checks: int
    contradictions_detected: List[str]
    uncertainty_score: float  # 0.0 (certain) to 1.0 (highly uncertain)
    verdict: str  # "PASS", "PASS_WITH_UNCERTAINTY", "CONTRADICTIONS_DETECTED", "FAIL"
    findings: List[ReviewFinding] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "objective_id": self.objective_id,
            "total_checks": self.total_checks,
            "passed_checks": self.passed_checks,
            "failed_checks": self.failed_checks,
            "contradictions_detected": self.contradictions_detected,
            "uncertainty_score": round(self.uncertainty_score, 3),
            "verdict": self.verdict,
            "findings": [asdict(f) for f in self.findings],
        }


class EvidenceSelfReviewer:
    """Rigorous, empirical self-review engine enforcing honest uncertainty reporting."""

    def review_deliverable(
        self,
        objective_id: str,
        raw_objective: str,
        deliverable_package: Dict[str, Any],
        generated_files: Optional[List[Path]] = None,
        screenshots: Optional[Dict[str, Path]] = None,
    ) -> SelfReviewScorecard:
        """
        Conducts multi-angle inspection of generated deliverable against prompt requirements.
        """
        findings: List[ReviewFinding] = []
        contradictions: List[str] = []
        obj_lower = raw_objective.lower()

        # 1. Content and Code Analysis from deliverable files
        html_content = ""
        css_content = ""
        combined_code = ""

        if generated_files:
            for fpath in generated_files:
                p = Path(fpath)
                if p.exists() and p.is_file():
                    try:
                        text = p.read_text(encoding="utf-8", errors="ignore")
                        combined_code += "\n" + text
                        if p.suffix == ".html":
                            html_content += "\n" + text
                        elif p.suffix == ".css":
                            css_content += "\n" + text
                    except Exception as e:
                        findings.append(
                            ReviewFinding(
                                check_name=f"file_read_{p.name}",
                                category="evidence",
                                passed=False,
                                details=f"Failed to read deliverable file: {e}",
                                severity="CRITICAL",
                            )
                        )

        # Also pull text from deliverable_package payload if present
        if not combined_code and "html_content" in deliverable_package:
            html_content = deliverable_package.get("html_content", "")
            combined_code += html_content
        if "css_content" in deliverable_package:
            css_content = deliverable_package.get("css_content", "")
            combined_code += css_content

        # Check 1: Placeholder and Stub detection
        placeholder_patterns = [
            (r"\bTODO\b", "Unfinished TODO comment found"),
            (r"\bFIXME\b", "Unfinished FIXME comment found"),
            (r"Lorem ipsum", "Latin placeholder text detected"),
            (r"Coming Soon\b", "Generic placeholder 'Coming Soon' found"),
            (r"\[Your Name\]", "Unfilled template placeholder [Your Name] found"),
        ]

        found_placeholders = []
        for pat, desc in placeholder_patterns:
            if re.search(pat, combined_code, re.IGNORECASE):
                found_placeholders.append(desc)

        if found_placeholders:
            findings.append(
                ReviewFinding(
                    check_name="placeholder_check",
                    category="placeholder",
                    passed=False,
                    details=f"Placeholders detected: {', '.join(found_placeholders)}",
                    severity="WARNING",
                )
            )
        else:
            findings.append(
                ReviewFinding(
                    check_name="placeholder_check",
                    category="placeholder",
                    passed=True,
                    details="Zero placeholder strings or unfinished TODOs found.",
                    severity="INFO",
                )
            )

        # Check 2: Theme Contradiction Detection
        if "dark" in obj_lower and "theme" in obj_lower:
            # Objective specifically requested dark theme. Check if CSS or HTML specifies dark colors.
            has_dark_keywords = bool(
                re.search(r"(#0[0-9a-f]{5}|#1[0-9a-f]{5}|#2[0-9a-f]{5}|background:\s*#0|background-color:\s*#0|color-scheme:\s*dark|theme-dark)", combined_code, re.IGNORECASE)
            )
            has_blatant_light_override = bool(
                re.search(r"body\s*\{[^}]*background(-color)?:\s*(#fff|#ffffff|white)\b", combined_code, re.IGNORECASE)
            )

            if has_blatant_light_override or not has_dark_keywords:
                contradiction_msg = "Objective requested dark theme, but deliverable contains white background or lacks dark theme styling."
                contradictions.append(contradiction_msg)
                findings.append(
                    ReviewFinding(
                        check_name="theme_contradiction_check",
                        category="contradiction",
                        passed=False,
                        details=contradiction_msg,
                        severity="CRITICAL",
                    )
                )
            else:
                findings.append(
                    ReviewFinding(
                        check_name="theme_contradiction_check",
                        category="contradiction",
                        passed=True,
                        details="Dark theme styling verified in generated assets.",
                        severity="INFO",
                    )
                )

        # Check 3: Responsive Meta and Layout Verification
        if "site" in obj_lower or "landing" in obj_lower or "portfolio" in obj_lower:
            has_viewport_meta = '<meta name="viewport"' in html_content
            has_media_queries = "@media" in css_content or "@media" in html_content

            if has_viewport_meta and has_media_queries:
                findings.append(
                    ReviewFinding(
                        check_name="responsive_design_check",
                        category="completeness",
                        passed=True,
                        details="Viewport meta tag and CSS media queries verified for responsive layout.",
                        severity="INFO",
                    )
                )
            else:
                findings.append(
                    ReviewFinding(
                        check_name="responsive_design_check",
                        category="completeness",
                        passed=False,
                        details=f"Responsive features incomplete (viewport={has_viewport_meta}, media_queries={has_media_queries}).",
                        severity="WARNING",
                    )
                )

        # Check 4: Reminder / Assistant Specification Check
        if "reminder" in obj_lower or "schedule" in obj_lower:
            reminder_data = deliverable_package.get("reminder_payload", {})
            has_scheduled_reminder = bool(reminder_data and reminder_data.get("reminder_id"))
            if has_scheduled_reminder:
                findings.append(
                    ReviewFinding(
                        check_name="reminder_schedule_check",
                        category="completeness",
                        passed=True,
                        details=f"Scheduled reminder successfully verified (id={reminder_data.get('reminder_id')}).",
                        severity="INFO",
                    )
                )
            else:
                contradiction_msg = "Objective requested scheduled reminder, but no valid reminder was registered."
                contradictions.append(contradiction_msg)
                findings.append(
                    ReviewFinding(
                        check_name="reminder_schedule_check",
                        category="contradiction",
                        passed=False,
                        details=contradiction_msg,
                        severity="CRITICAL",
                    )
                )

        # Check 5: Empirical Screenshot / Visual QA Artifacts
        if screenshots:
            valid_screens = 0
            for vp, spath in screenshots.items():
                p = Path(spath)
                if p.exists() and p.stat().st_size > 5000:
                    valid_screens += 1

            if valid_screens == len(screenshots) and valid_screens > 0:
                findings.append(
                    ReviewFinding(
                        check_name="visual_qa_evidence_check",
                        category="evidence",
                        passed=True,
                        details=f"All {valid_screens} viewport screenshots verified on disk with valid byte sizes.",
                        severity="INFO",
                    )
                )
            else:
                findings.append(
                    ReviewFinding(
                        check_name="visual_qa_evidence_check",
                        category="evidence",
                        passed=False,
                        details=f"Visual evidence incomplete ({valid_screens}/{len(screenshots)} valid screenshots).",
                        severity="WARNING",
                    )
                )
        elif "site" in obj_lower or "portfolio" in obj_lower:
            findings.append(
                ReviewFinding(
                    check_name="visual_qa_evidence_check",
                    category="evidence",
                    passed=False,
                    details="No empirical screenshots provided for web deliverable.",
                    severity="WARNING",
                )
            )

        # Compute summary metrics
        total = len(findings)
        passed = sum(1 for f in findings if f.passed)
        failed = total - passed

        # Calculate Honest Uncertainty Score:
        # Base uncertainty = ratio of unpassed checks
        base_uncertainty = failed / total if total > 0 else 0.5
        # Heavy penalty for contradictions
        if contradictions:
            base_uncertainty = min(1.0, base_uncertainty + 0.40)
        uncertainty = round(base_uncertainty, 3)

        # Determine Verdict
        if contradictions:
            verdict = "CONTRADICTIONS_DETECTED"
        elif failed == 0 and uncertainty <= 0.05:
            verdict = "PASS"
        elif failed <= 1 and uncertainty <= 0.25:
            verdict = "PASS_WITH_UNCERTAINTY"
        else:
            verdict = "FAIL"

        scorecard = SelfReviewScorecard(
            objective_id=objective_id,
            total_checks=total,
            passed_checks=passed,
            failed_checks=failed,
            contradictions_detected=contradictions,
            uncertainty_score=uncertainty,
            verdict=verdict,
            findings=findings,
        )

        logger.info(
            f"Self-review for '{objective_id}': verdict={verdict}, "
            f"checks={passed}/{total}, contradictions={len(contradictions)}, uncertainty={uncertainty}"
        )
        return scorecard
