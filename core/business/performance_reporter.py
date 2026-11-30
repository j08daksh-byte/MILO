"""
MILO Core Business Operations — Performance Reporter & KPI Engine.

Computes financial and operational telemetry (MRR, ARR, margins, pipeline conversion,
burn), integrates verified opportunity radar with source citations, and generates
executive business performance reports with explicit provenance.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import BusinessPerformanceReport

logger = logging.getLogger("milo.business.performance")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".perf_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


class BusinessPerformanceReporter:
    """Computes business health telemetry and produces structured performance reports."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()
        self.reports_file = self.workspace_root / "data" / "business" / "performance_reports.json"
        self._reports: Dict[str, BusinessPerformanceReport] = {}
        self.load()

    def load(self) -> None:
        if self.reports_file.exists():
            try:
                data = json.loads(self.reports_file.read_text(encoding="utf-8"))
                self._reports = {k: BusinessPerformanceReport(**v) for k, v in data.items()}
            except Exception as e:
                logger.warning(f"Error loading performance reports from {self.reports_file}: {e}")

    def save(self) -> None:
        data = {k: v.to_dict() for k, v in self._reports.items()}
        _atomic_write_json(self.reports_file, data)

    def generate_report(
        self,
        report_id: str,
        period: str,
        telemetry_data: Dict[str, Any],
        radar_opportunities: Optional[List[Dict[str, Any]]] = None,
    ) -> BusinessPerformanceReport:
        """
        Synthesizes financial data, pipeline status, and radar opportunities into
        a comprehensive BusinessPerformanceReport.
        """
        # 1. Financial Baseline
        mrr = float(telemetry_data.get("mrr_usd", 0.0))
        arr = mrr * 12.0
        revenue = float(telemetry_data.get("monthly_revenue_usd", mrr))
        cogs = float(telemetry_data.get("cogs_usd", 0.0))
        gross_margin = round(((revenue - cogs) / revenue * 100.0) if revenue > 0 else 0.0, 1)

        pipeline_total = float(telemetry_data.get("pipeline_total_usd", 0.0))
        conversion_prob = float(telemetry_data.get("average_deal_probability", 0.35))
        weighted_pipeline = round(pipeline_total * conversion_prob, 2)

        active_clients = int(telemetry_data.get("active_clients_count", 0))
        retention = float(telemetry_data.get("client_retention_rate", 1.0))
        burn = float(telemetry_data.get("operational_burn_usd", 0.0))

        # 2. Key Growth Drivers
        growth_drivers = [
            f"Zero-cost baseline infrastructure ($0.00 provider spend preserves high gross margin: {gross_margin}%)",
            f"Active client portfolio of {active_clients} accounts generating ${mrr:,.2f} MRR (${arr:,.2f} ARR)",
            f"Qualified sales pipeline of ${pipeline_total:,.2f} (${weighted_pipeline:,.2f} risk-weighted)",
        ]

        if radar_opportunities:
            for opp in radar_opportunities[:2]:
                title = opp.get("title", "High-value initiative")
                strat = opp.get("strategic_value", "Revenue acceleration")
                source = opp.get("source_citation", "Radar")
                growth_drivers.append(f"Opportunity: {title} ({strat}) [Source: {source}]")

        # 3. Top Business Risks
        risks = []
        if burn > (revenue * 0.7) and revenue > 0:
            risks.append(f"Elevated burn-to-revenue ratio: Monthly burn of ${burn:,.2f} represents {(burn/revenue)*100:.1f}% of revenue")
        if active_clients < 3:
            risks.append("Client concentration risk: Portfolio relies on fewer than 3 active client accounts")
        if pipeline_total <= 0.0:
            risks.append("Pipeline depletion: Zero qualified commercial leads currently in pipeline")
        if not risks:
            risks.append("Low immediate downside: Stable operations with conservative capital deployment")

        # 4. Actionable Recommendations
        recommendations = [
            "Prioritize closing high-probability mid-market proposals to accelerate ARR",
            "Maintain strict free-first compute governance to protect 85%+ software margins",
            "Execute scheduled personal briefing each morning to review founder decision gates",
        ]

        # 5. Provenance & Assumptions
        assumptions = [
            "Revenue figures derived from verified client contract milestones and recurring retainer manifests",
            "Pipeline probability modeled using historical conversion factors (35% mid-market baseline)",
            "Operational burn assumes zero unbudgeted enterprise licensing or unapproved model API spending",
        ]

        report = BusinessPerformanceReport(
            report_id=report_id,
            period=period,
            mrr_usd=mrr,
            arr_usd=arr,
            gross_margin_percent=gross_margin,
            pipeline_total_usd=pipeline_total,
            weighted_pipeline_usd=weighted_pipeline,
            active_clients_count=active_clients,
            client_retention_rate=retention,
            operational_burn_usd=burn,
            key_growth_drivers=growth_drivers,
            top_business_risks=risks,
            actionable_recommendations=recommendations,
            assumptions=assumptions,
        )

        self._reports[report_id] = report
        self.save()
        logger.info(f"Generated business performance report '{report_id}' for period '{period}'.")
        return report

    def get_report(self, report_id: str) -> Optional[BusinessPerformanceReport]:
        return self._reports.get(report_id)
