"""
MILO Core Business Operations — Marketing Campaign & Content Calendar Planner.

Provides automated marketing campaign structuring, multi-channel content calendar
generation, and Value/Effort/Risk prioritization scoring with explicit separation
of verified facts, assumptions, missing information, and recommendations.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import ContentCalendarItem, ContentFormat, MarketingCampaign

logger = logging.getLogger("milo.business.marketing")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".mkt_", suffix=".tmp")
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


class MarketingCampaignPlanner:
    """Plans multi-channel content campaigns with Value/Effort/Risk prioritization."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()
        self.campaigns_file = self.workspace_root / "data" / "business" / "campaigns.json"
        self.calendar_file = self.workspace_root / "data" / "business" / "content_calendar.json"
        self._campaigns: Dict[str, MarketingCampaign] = {}
        self._content_items: Dict[str, ContentCalendarItem] = {}
        self.load()

    def load(self) -> None:
        if self.campaigns_file.exists():
            try:
                data = json.loads(self.campaigns_file.read_text(encoding="utf-8"))
                for k, v in data.items():
                    d = dict(v)
                    c_items = []
                    for itm in d.get("content_items", []):
                        if isinstance(itm, dict):
                            itm_copy = dict(itm)
                            if "format" in itm_copy and isinstance(itm_copy["format"], str):
                                itm_copy["format"] = ContentFormat(itm_copy["format"])
                            c_items.append(ContentCalendarItem(**itm_copy))
                    d["content_items"] = c_items
                    self._campaigns[k] = MarketingCampaign(**d)
            except Exception as e:
                logger.warning(f"Error loading campaigns from {self.campaigns_file}: {e}")

        if self.calendar_file.exists():
            try:
                data = json.loads(self.calendar_file.read_text(encoding="utf-8"))
                for k, v in data.items():
                    d = dict(v)
                    if "format" in d and isinstance(d["format"], str):
                        d["format"] = ContentFormat(d["format"])
                    self._content_items[k] = ContentCalendarItem(**d)
            except Exception as e:
                logger.warning(f"Error loading content calendar from {self.calendar_file}: {e}")

    def save(self) -> None:
        camp_data = {k: v.to_dict() for k, v in self._campaigns.items()}
        _atomic_write_json(self.campaigns_file, camp_data)

        cal_data = {k: v.to_dict() for k, v in self._content_items.items()}
        _atomic_write_json(self.calendar_file, cal_data)

    @staticmethod
    def calculate_priority_score(
        expected_value: float,
        effort_hours: float,
        risk_level: str = "LOW",
    ) -> float:
        """
        Calculates prioritization score:
        PriorityScore = (ExpectedValue * 100) / (EffortHours * RiskFactor)
        Higher score = higher priority.
        """
        risk_multipliers = {
            "LOW": 1.0,
            "MEDIUM": 1.5,
            "HIGH": 2.5,
            "CRITICAL": 4.0,
        }
        factor = risk_multipliers.get(risk_level.upper(), 1.5)
        eff = max(0.5, float(effort_hours))
        val = max(0.0, min(1.0, float(expected_value)))
        score = (val * 100.0) / (eff * factor)
        return round(score, 2)

    def plan_campaign(
        self,
        campaign_id: str,
        title: str,
        objective: str,
        target_persona: str,
        channels: List[str],
        content_blueprints: List[Dict[str, Any]],
        projected_reach: int = 15000,
        expected_roi_multiplier: float = 4.0,
    ) -> MarketingCampaign:
        """
        Creates and schedules a complete marketing campaign with scored content calendar items.
        """
        calendar_items: List[ContentCalendarItem] = []

        for bp in content_blueprints:
            item_id = bp.get("item_id", f"{campaign_id}_ITEM_{len(calendar_items) + 1}")
            fmt_str = bp.get("format", "ARTICLE")
            fmt = ContentFormat(fmt_str) if isinstance(fmt_str, str) else fmt_str
            val = float(bp.get("expected_value_score", 0.75))
            eff = float(bp.get("effort_estimate_hours", 3.0))
            risk = bp.get("risk_level", "LOW")

            item = ContentCalendarItem(
                item_id=item_id,
                title=bp.get("title", f"Content piece for {title}"),
                format=fmt,
                channel=bp.get("channel", channels[0] if channels else "LinkedIn"),
                target_date=bp.get("target_date", datetime.now(timezone.utc).strftime("%Y-%m-%d")),
                summary_or_draft=bp.get("summary_or_draft", f"Draft summary for {title}"),
                expected_value_score=val,
                effort_estimate_hours=eff,
                risk_level=risk,
                status="DRAFT_READY",
                assumptions=bp.get("assumptions", [
                    "Target audience actively engages during business morning hours",
                    "Content uses verified technical claims with zero fabricated benchmarks",
                ]),
            )
            calendar_items.append(item)
            self._content_items[item_id] = item

        campaign = MarketingCampaign(
            campaign_id=campaign_id,
            title=title,
            objective=objective,
            target_persona=target_persona,
            channels=channels,
            content_items=calendar_items,
            projected_reach=projected_reach,
            expected_roi_multiplier=expected_roi_multiplier,
            status="PLANNED",
        )

        self._campaigns[campaign_id] = campaign
        self.save()
        logger.info(f"Planned marketing campaign '{title}' ({campaign_id}) with {len(calendar_items)} content items.")
        return campaign

    def get_ranked_content_calendar(self) -> List[Dict[str, Any]]:
        """
        Returns all content calendar items ranked descending by prioritization score.
        """
        ranked = []
        for item in self._content_items.values():
            score = self.calculate_priority_score(
                expected_value=item.expected_value_score,
                effort_hours=item.effort_estimate_hours,
                risk_level=item.risk_level,
            )
            d = item.to_dict()
            d["priority_score"] = score
            ranked.append(d)

        ranked.sort(key=lambda x: x["priority_score"], reverse=True)
        return ranked

    def get_campaign(self, campaign_id: str) -> Optional[MarketingCampaign]:
        return self._campaigns.get(campaign_id)
