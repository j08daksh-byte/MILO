"""
Workstream A: Natural Language Objective Parser & TaskStore Integration.
Extracts structured objective metadata deterministically from user input with source provenance.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .models import ObjectiveCategory, ObjectivePriority, PersonalObjective


class NaturalLanguageObjectiveParser:
    """Parses natural-language objectives deterministically without requiring paid models."""

    @staticmethod
    def parse(
        text: str,
        now: Optional[datetime] = None,
        source_label: str = "founder_input",
    ) -> Dict[str, Any]:
        raw_text = (text or "").strip()
        now_dt = now or datetime.now(timezone.utc)

        # 1. Priority extraction
        priority = ObjectivePriority.P1_HIGH
        if re.search(r"\b(p0|critical|urgent|highest)\b", raw_text, re.IGNORECASE):
            priority = ObjectivePriority.P0_CRITICAL
        elif re.search(r"\b(p1|high)\b", raw_text, re.IGNORECASE):
            priority = ObjectivePriority.P1_HIGH
        elif re.search(r"\b(p2|medium|normal)\b", raw_text, re.IGNORECASE):
            priority = ObjectivePriority.P2_MEDIUM
        elif re.search(r"\b(p3|low)\b", raw_text, re.IGNORECASE):
            priority = ObjectivePriority.P3_LOW

        # 2. Category extraction
        category = ObjectiveCategory.EXECUTIVE
        if re.search(r"\b(venture|business|client|sales|revenue|horology)\b", raw_text, re.IGNORECASE):
            category = ObjectiveCategory.VENTURE
        elif re.search(r"\b(technical|code|bug|refactor|test|runtime|supervisor)\b", raw_text, re.IGNORECASE):
            category = ObjectiveCategory.TECHNICAL
        elif re.search(r"\b(personal|health|calendar|reading)\b", raw_text, re.IGNORECASE):
            category = ObjectiveCategory.PERSONAL

        # 3. Hashtag extraction
        tags = re.findall(r"#([a-zA-Z0-9_-]+)", raw_text)
        if not tags:
            # Domain-based auto-tagging
            if category == ObjectiveCategory.VENTURE:
                tags.append("venture")
            elif category == ObjectiveCategory.TECHNICAL:
                tags.append("technical")
            else:
                tags.append("executive")

        # 4. Deadline extraction
        deadline_iso = None
        # Check explicit ISO format (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS)
        iso_match = re.search(r"\b(\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})?)?)\b", raw_text)
        if iso_match:
            dl_str = iso_match.group(1)
            if "T" not in dl_str:
                dl_str = f"{dl_str}T23:59:59Z"
            deadline_iso = dl_str
        elif re.search(r"\b(tomorrow)\b", raw_text, re.IGNORECASE):
            deadline_iso = (now_dt + timedelta(days=1)).strftime("%Y-%m-%dT23:59:59Z")
        elif re.search(r"\b(next week)\b", raw_text, re.IGNORECASE):
            deadline_iso = (now_dt + timedelta(days=7)).strftime("%Y-%m-%dT23:59:59Z")
        elif re.search(r"\b(today|tonight)\b", raw_text, re.IGNORECASE):
            deadline_iso = now_dt.strftime("%Y-%m-%dT23:59:59Z")

        # 5. Clean Title (strip priority tags and hashtags for clean presentation)
        clean_title = re.sub(r"#([a-zA-Z0-9_-]+)", "", raw_text)
        clean_title = re.sub(r"\b(with\s+)?(p0|p1|p2|p3|critical|urgent|high|priority)\b", "", clean_title, flags=re.IGNORECASE)
        clean_title = " ".join(clean_title.split()).strip()
        if not clean_title:
            clean_title = raw_text[:60]

        obj_id = f"OBJ-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{abs(hash(raw_text)) % 10000:04d}"

        return {
            "objective_id": obj_id,
            "title": clean_title,
            "description": raw_text,
            "category": category,
            "priority": priority,
            "target_deadline": deadline_iso,
            "context_tags": tags,
            "metadata": {
                "source": source_label,
                "parsed_at": now_dt.isoformat(),
                "original_input": raw_text,
                "provenance": f"DeterministicParser: {source_label} -> {obj_id}",
            },
        }
