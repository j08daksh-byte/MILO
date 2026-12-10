"""
MILO Mastermind Upgrade #7 — Semantic + Entity-Relationship Long-Term Memory.

Uses stdlib `sqlite3` (FTS5) + installed `scikit-learn` TF-IDF cosine similarity
($0.00, offline) to store and retrieve memories, client contexts, bugs solved,
and entity relationships across months.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import assert_dev_path_contained, is_production_root


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SemanticGraphMemory:
    """Offline SQLite FTS5 + TF-IDF semantic recall + entity-relation graph."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing SemanticGraphMemory inside READ-ONLY production '{self.ws}'.")
        mem_dir = assert_dev_path_contained(self.ws / "data" / "memory", self.ws)
        mem_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = assert_dev_path_contained(mem_dir / "semantic_graph.db", self.ws)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    memory_id TEXT PRIMARY KEY,
                    namespace TEXT NOT NULL,
                    text TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS relations (
                    rel_id TEXT PRIMARY KEY,
                    subject TEXT NOT NULL,
                    predicate TEXT NOT NULL,
                    object TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(memory_id UNINDEXED, namespace, text, tags)"
            )

    def remember(
        self,
        *,
        text: str,
        namespace: str = "general",
        tags: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        clean = str(text or "").strip()
        if not clean:
            raise ValueError("Memory text cannot be empty.")
        mid = f"mem_{uuid.uuid4().hex[:10]}"
        tag_list = [str(t).strip() for t in (tags or []) if str(t).strip()]
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO memories (memory_id, namespace, text, tags_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (mid, namespace, clean, json.dumps(tag_list), now),
            )
            conn.execute(
                "INSERT INTO memories_fts (memory_id, namespace, text, tags) VALUES (?, ?, ?, ?)",
                (mid, namespace, clean, " ".join(tag_list)),
            )
        return {"memory_id": mid, "namespace": namespace, "text": clean, "tags": tag_list, "created_at": now}

    def forget_by_thread_or_texts(self, *, thread_id: str, texts: Optional[List[str]] = None) -> int:
        """Delete memories tagged with thread_id or matching deleted chat message texts."""
        clean_tid = str(thread_id or "").strip()
        clean_texts = {str(t or "").strip() for t in (texts or []) if str(t or "").strip()}
        if not clean_tid and not clean_texts:
            return 0
        removed = 0
        with self._connect() as conn:
            rows = conn.execute("SELECT memory_id, text, tags_json FROM memories").fetchall()
            to_delete: List[str] = []
            for r in rows:
                mid = str(r["memory_id"])
                txt = str(r["text"] or "").strip()
                try:
                    tags = [str(x) for x in json.loads(r["tags_json"] or "[]")]
                except Exception:
                    tags = []
                if (clean_tid and clean_tid in tags) or (txt and txt in clean_texts):
                    to_delete.append(mid)
            for mid in to_delete:
                conn.execute("DELETE FROM memories WHERE memory_id = ?", (mid,))
                conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (mid,))
                removed += 1
        return removed

    def link_entities(
        self,
        *,
        subject: str,
        predicate: str,
        obj: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        rid = f"rel_{uuid.uuid4().hex[:10]}"
        now = _utc_now_iso()
        sub = str(subject).strip()
        pred = str(predicate).strip()
        ob = str(obj).strip()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO relations (rel_id, subject, predicate, object, metadata_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (rid, sub, pred, ob, json.dumps(metadata or {}), now),
            )
        return {"rel_id": rid, "subject": sub, "predicate": pred, "object": ob, "created_at": now}

    def semantic_search(self, query: str, *, top_k: int = 5) -> Dict[str, Any]:
        q = str(query or "").strip()
        if not q:
            return {"query": q, "memories": [], "relations": []}

        with self._connect() as conn:
            rows = conn.execute(
                "SELECT memory_id, namespace, text, tags_json, created_at FROM memories"
            ).fetchall()
            rels = conn.execute(
                "SELECT rel_id, subject, predicate, object, metadata_json, created_at FROM relations"
            ).fetchall()

        scored_memories: List[Dict[str, Any]] = []
        if rows:
            texts = [r["text"] + " " + " ".join(json.loads(r["tags_json"])) for r in rows]
            try:
                from sklearn.feature_extraction.text import TfidfVectorizer
                from sklearn.metrics.pairwise import cosine_similarity

                vec = TfidfVectorizer(ngram_range=(1, 2), stop_words=None)
                mat = vec.fit_transform(texts + [q])
                sims = cosine_similarity(mat[-1], mat[:-1]).flatten()
                for row, sim in zip(rows, sims):
                    if sim > 0.01:
                        scored_memories.append({
                            "memory_id": row["memory_id"],
                            "namespace": row["namespace"],
                            "text": row["text"],
                            "tags": json.loads(row["tags_json"]),
                            "score": round(float(sim), 4),
                            "created_at": row["created_at"],
                        })
                scored_memories.sort(key=lambda x: x["score"], reverse=True)
            except Exception:
                ql = q.lower()
                for row in rows:
                    if any(tok in row["text"].lower() for tok in ql.split()):
                        scored_memories.append({
                            "memory_id": row["memory_id"],
                            "namespace": row["namespace"],
                            "text": row["text"],
                            "tags": json.loads(row["tags_json"]),
                            "score": 0.5,
                            "created_at": row["created_at"],
                        })

        q_tokens = {tok for tok in q.lower().split() if len(tok) > 1}
        matched_rels: List[Dict[str, Any]] = []
        for r in rels:
            blob = f"{r['subject']} {r['predicate']} {r['object']}".lower()
            if any(tok in blob for tok in q_tokens):
                matched_rels.append({
                    "rel_id": r["rel_id"],
                    "subject": r["subject"],
                    "predicate": r["predicate"],
                    "object": r["object"],
                    "created_at": r["created_at"],
                })

        return {
            "query": q,
            "memories": scored_memories[:top_k],
            "relations": matched_rels[:top_k],
        }

    def stats(self) -> Dict[str, Any]:
        with self._connect() as conn:
            m_cnt = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            r_cnt = conn.execute("SELECT COUNT(*) FROM relations").fetchone()[0]
        return {"memories_count": int(m_cnt), "relations_count": int(r_cnt), "db_path": str(self.db_path)}
