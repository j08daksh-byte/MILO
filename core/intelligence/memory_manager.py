"""
MILO Core Intelligence — Multi-Tier Persistent Memory & Multi-Factor Context Retrieval.

Connects to MemoryIndex for SQLite FTS5 search and provides:
1. Multi-tier namespace isolation:
   - 'long_term': Core project principles, founder invariants, non-negotiable rules.
   - 'project_context': Active specifications, architecture blueprints, deliverable schemas.
   - 'short_term_session': Recent task outputs, execution logs, working session milestones.
2. Multi-factor scoring formula:
   Score = (Relevance_BM25 * w_rel) + (Recency_Decay * w_rec) + (Importance * w_imp) + (Provenance_Trust * w_prov)
3. Verified provenance tagging and prompt isolation escaping.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.context.memory_index import MemoryIndex, MemoryRecord, escape_retrieved_tags

logger = logging.getLogger("milo.intelligence.memory")


class MemoryTier(str):
    LONG_TERM = "long_term"
    PROJECT_CONTEXT = "project_context"
    SHORT_TERM = "short_term_session"


PROVENANCE_TRUST_WEIGHTS: Dict[str, float] = {
    "founder_bible_invariant": 1.0,
    "verified_deliverable": 0.95,
    "system_policy": 0.90,
    "workspace_source": 0.80,
    "session_telemetry": 0.70,
    "unverified_external": 0.30,
}


@dataclass
class ScoredContextItem:
    record_id: str
    namespace: str
    source_path: str
    content: str
    trust_level: str
    importance: int  # 1 to 5
    updated_at: str
    relevance_score: float
    recency_score: float
    importance_score: float
    provenance_score: float
    composite_score: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class MultiTierMemoryManager:
    """Manages short-term, long-term, and project-specific memory with multi-factor retrieval."""

    def __init__(self, workspace_root: Path, db_path: Optional[Path] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.db_path = db_path or (self.workspace_root / "data" / "context" / "memory_index.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.index = MemoryIndex(str(self.db_path))
        self._importance_cache: Dict[str, int] = {}

    def store_memory(
        self,
        tier: str,
        source_key: str,
        content: str,
        importance: int = 3,
        trust_level: str = "workspace_source",
    ) -> str:
        """Store or update a memory record in a specific tier."""
        clean_key = source_key.replace("\\", "/").strip()
        rec_id = self.index.make_record_id(tier, clean_key)
        self._importance_cache[rec_id] = max(1, min(importance, 5))
        self.index.upsert_record(
            namespace=tier,
            source_path=clean_key,
            content=content,
            trust_level=trust_level,
        )
        logger.info(f"Stored memory in tier '{tier}': {clean_key} (trust={trust_level}, importance={importance})")
        return rec_id

    def retrieve_context(
        self,
        query: str,
        tier: Optional[str] = None,
        top_k: int = 5,
        min_score: float = 0.25,
        w_rel: float = 0.40,
        w_rec: float = 0.25,
        w_imp: float = 0.20,
        w_prov: float = 0.15,
    ) -> List[ScoredContextItem]:
        """
        Multi-factor context retrieval:
        Combines keyword BM25 relevance, exponential recency decay, importance weight, and provenance trust.
        """
        if tier:
            raw_results = self.index.search(query=query, namespace=tier, limit=top_k * 3)
        else:
            raw_results = []
            for t in [MemoryTier.LONG_TERM, MemoryTier.PROJECT_CONTEXT, MemoryTier.SHORT_TERM]:
                raw_results.extend(self.index.search(query=query, namespace=t, limit=top_k * 2))
        now_dt = datetime.now(timezone.utc)
        scored_items: List[ScoredContextItem] = []

        for r in raw_results:
            # 1. Relevance: normalize BM25 rank (lower rank is better in SQLite FTS5)
            # In FTS5, bm25() returns negative numbers where more negative = better match
            raw_rank = abs(float(r.rank)) if r.rank != 0.0 else 1.0
            relevance = 1.0 / (1.0 + raw_rank * 0.1)

            # 2. Recency: exponential decay based on updated_at timestamp
            recency = 0.5
            if r.updated_at:
                try:
                    up_dt = datetime.fromisoformat(r.updated_at.replace("Z", "+00:00"))
                    if up_dt.tzinfo is None:
                        up_dt = up_dt.replace(tzinfo=timezone.utc)
                    age_hours = max(0.0, (now_dt - up_dt).total_seconds() / 3600.0)
                    # Half-life of 48 hours for short-term, 720 hours for long-term
                    half_life = 720.0 if r.namespace == MemoryTier.LONG_TERM else 48.0
                    recency = math.exp(-0.693 * age_hours / half_life)
                except Exception:
                    pass

            # 3. Importance score: normalize 1..5 to 0.2..1.0
            imp_val = self._importance_cache.get(r.record_id, 3)
            importance = imp_val / 5.0

            # 4. Provenance score based on verified trust level
            prov_weight = PROVENANCE_TRUST_WEIGHTS.get(r.trust_level, 0.5)

            # Composite multi-factor score
            composite = (
                (relevance * w_rel)
                + (recency * w_rec)
                + (importance * w_imp)
                + (prov_weight * w_prov)
            )

            if composite >= min_score:
                scored_items.append(
                    ScoredContextItem(
                        record_id=r.record_id,
                        namespace=r.namespace,
                        source_path=r.source_path,
                        content=escape_retrieved_tags(r.content),
                        trust_level=r.trust_level,
                        importance=imp_val,
                        updated_at=r.updated_at,
                        relevance_score=round(relevance, 4),
                        recency_score=round(recency, 4),
                        importance_score=round(importance, 4),
                        provenance_score=round(prov_weight, 4),
                        composite_score=round(composite, 4),
                    )
                )

        scored_items.sort(key=lambda x: x.composite_score, reverse=True)
        return scored_items[:top_k]

    def build_grounded_context_pack(
        self,
        query: str,
        max_tokens_budget: int = 2000,
        max_items: int = 6,
    ) -> Dict[str, Any]:
        """Assembles a bounded, deduplicated, prioritized prompt package of verified context across tiers."""
        items = self.retrieve_context(query=query, top_k=max(1, max_items) * 2)
        formatted_blocks: List[str] = []
        included_items: List[ScoredContextItem] = []
        seen_keys: set[tuple[str, str]] = set()
        char_budget = max_tokens_budget * 4
        total_chars = 0

        for itm in items:
            dedup_key = (itm.namespace, itm.source_path)
            if dedup_key in seen_keys:
                continue
            header = f"[TIER: {itm.namespace.upper()} | PROVENANCE: {itm.trust_level} | TRUST: {itm.provenance_score}] {itm.source_path}"
            snippet = itm.content[:800]
            block = f"--- {header} ---\n{snippet}"
            if total_chars + len(block) > char_budget:
                break
            seen_keys.add(dedup_key)
            included_items.append(itm)
            formatted_blocks.append(block)
            total_chars += len(block)
            if len(included_items) >= max_items:
                break

        return {
            "query": query,
            "items_count": len(included_items),
            "context_pack_text": "\n\n".join(formatted_blocks),
            "retrieved_sources": [i.source_path for i in included_items],
            "average_trust_score": round(sum(i.provenance_score for i in included_items) / len(included_items), 3) if included_items else 0.0,
        }
