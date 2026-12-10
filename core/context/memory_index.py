"""
MILO Core Context Engine — Incremental SQLite FTS5 Searchable Memory.

Provides zero-cost, local-first, namespace-isolated keyword and BM25-ranked
retrieval over project memory, decisions, and workspace documentation.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from ..antigravity import sanitize_text

logger = logging.getLogger("milo.context.memory_index")

EXCLUDED_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    "node_modules",
    "backups",
    ".venv",
    "venv",
    "dev_workspaces",
}

EXCLUDED_FILENAMES = {
    "bridge_token.json",
    ".env",
    ".env.local",
    ".env.production",
}

EXCLUDED_EXTENSIONS = {
    ".pyc", ".pyo", ".pyd", ".dll", ".exe", ".so", ".dylib",
    ".db", ".sqlite", ".sqlite3", ".wal", ".shm",
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".pdf",
    ".zip", ".tar", ".gz", ".7z", ".key", ".pem", ".pfx", ".p12",
}

ALLOWED_TEXT_EXTENSIONS = {
    ".md", ".txt", ".json", ".jsonl", ".py", ".js", ".ts", ".yaml", ".yml", ".toml", ".ini",
}

MAX_INDEX_FILE_BYTES = 512 * 1024  # 512 KB cap per file


def escape_retrieved_tags(text: str) -> str:
    """Neutralize prompt-framing tags inside retrieved untrusted text."""
    if not text:
        return ""
    pattern = re.compile(
        r"<\s*(/)?\s*(retrieved_context|milo_context|user_task|system_instruction)\b([^>]*)>",
        re.IGNORECASE,
    )
    return pattern.sub(lambda m: f"&lt;{m.group(1) or ''}{m.group(2)}{m.group(3)}&gt;", text)


@dataclass
class MemoryRecord:
    """A single indexed memory record with provenance."""
    record_id: str
    namespace: str
    source_path: str
    sha256: str
    content: str
    trust_level: str = "retrieved_workspace"
    updated_at: str = ""
    rank: float = 0.0


class MemoryIndex:
    """
    SQLite FTS5 incremental memory index with strict namespace isolation,
    SHA-256 change detection, credential redaction, and bounded context packaging.
    """

    def __init__(self, db_path: str):
        self.db_path = str(Path(db_path).resolve())
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_records (
                    record_id TEXT PRIMARY KEY,
                    namespace TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    content TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    trust_level TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(namespace, source_path)
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
                    record_id UNINDEXED,
                    namespace UNINDEXED,
                    source_path,
                    content
                )
                """
            )
            conn.commit()

    @staticmethod
    def make_record_id(namespace: str, source_path: str) -> str:
        """Compute deterministic stable record ID from namespace and normalized path."""
        norm = source_path.replace("\\", "/").strip().lower()
        digest = hashlib.sha256(f"{namespace}:{norm}".encode("utf-8")).hexdigest()[:16]
        return f"MEM-{digest}"

    @staticmethod
    def is_excluded(rel_path: Path) -> bool:
        """Return True if path is a secret, generated cache, backup, or binary artifact."""
        parts_lower = {p.lower() for p in rel_path.parts}
        if parts_lower & EXCLUDED_DIRS:
            return True
        name_lower = rel_path.name.lower()
        if name_lower in EXCLUDED_FILENAMES or name_lower.startswith(".env."):
            return True
        if "secret" in name_lower or "credential" in name_lower or "bridge_token" in name_lower:
            return True
        ext = rel_path.suffix.lower()
        if ext in EXCLUDED_EXTENSIONS:
            return True
        if ext and ext not in ALLOWED_TEXT_EXTENSIONS:
            return True
        return False

    def upsert_record(
        self,
        namespace: str,
        source_path: str,
        content: str,
        trust_level: str = "retrieved_workspace",
    ) -> bool:
        """
        Insert or update a record if content SHA-256 changed.
        Returns True if written/updated, False if unchanged.
        """
        clean_path = source_path.replace("\\", "/")
        rec_id = self.make_record_id(namespace, clean_path)
        sanitized = sanitize_text(content)
        sha = hashlib.sha256(sanitized.encode("utf-8")).hexdigest()
        content_hash = hashlib.sha256(" ".join(sanitized.split()).encode("utf-8")).hexdigest()
        now_iso = datetime.now(timezone.utc).isoformat()

        with self._connect() as conn:
            row = conn.execute(
                "SELECT sha256 FROM memory_records WHERE record_id = ?",
                (rec_id,),
            ).fetchone()
            if row and row["sha256"] == sha:
                return False

            conn.execute(
                """
                INSERT INTO memory_records (
                    record_id, namespace, source_path, sha256, content, content_hash, trust_level, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(record_id) DO UPDATE SET
                    sha256=excluded.sha256,
                    content=excluded.content,
                    content_hash=excluded.content_hash,
                    trust_level=excluded.trust_level,
                    updated_at=excluded.updated_at
                """,
                (rec_id, namespace, clean_path, sha, sanitized, content_hash, trust_level, now_iso),
            )
            conn.execute("DELETE FROM memory_fts WHERE record_id = ?", (rec_id,))
            conn.execute(
                "INSERT INTO memory_fts (record_id, namespace, source_path, content) VALUES (?, ?, ?, ?)",
                (rec_id, namespace, clean_path, sanitized),
            )
            conn.commit()
            return True

    def delete_record(self, record_id: str) -> None:
        """Delete a record from both metadata and FTS5 tables."""
        with self._connect() as conn:
            conn.execute("DELETE FROM memory_records WHERE record_id = ?", (record_id,))
            conn.execute("DELETE FROM memory_fts WHERE record_id = ?", (record_id,))
            conn.commit()

    def list_namespaces(self, limit: int = 100) -> List[str]:
        """Return a bounded, sorted list of distinct namespaces in the index."""
        safe_limit = max(1, min(int(limit), 1000))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT namespace
                FROM memory_records
                ORDER BY namespace ASC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [str(row["namespace"]) for row in rows]

    def index_directory(self, root_dir: Path | str, namespace: str = "default") -> Dict[str, int]:
        """
        Incrementally index eligible text files under root_dir for the given namespace.
        Updates modified files and deletes records whose source files were removed.
        """
        root = Path(root_dir).resolve()
        stats = {"indexed": 0, "skipped": 0, "deleted": 0}
        seen_ids: set[str] = set()

        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in EXCLUDED_DIRS]
            for fname in filenames:
                fpath = Path(dirpath) / fname
                rel = fpath.relative_to(root)
                if self.is_excluded(rel):
                    continue
                try:
                    if fpath.stat().st_size > MAX_INDEX_FILE_BYTES:
                        continue
                    raw = fpath.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    continue

                rel_str = str(rel).replace("\\", "/")
                rec_id = self.make_record_id(namespace, rel_str)
                seen_ids.add(rec_id)
                if self.upsert_record(namespace=namespace, source_path=rel_str, content=raw):
                    stats["indexed"] += 1
                else:
                    stats["skipped"] += 1

        # Remove deleted files belonging to this namespace
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT record_id FROM memory_records WHERE namespace = ?",
                (namespace,),
            ).fetchall()
            for row in existing:
                rid = row["record_id"]
                if rid not in seen_ids:
                    conn.execute("DELETE FROM memory_records WHERE record_id = ?", (rid,))
                    conn.execute("DELETE FROM memory_fts WHERE record_id = ?", (rid,))
                    stats["deleted"] += 1
            conn.commit()

        return stats

    @staticmethod
    def _build_fts_query(query: str) -> str:
        """Convert natural-language EN/Hinglish/Devanagari query into a safe FTS5 OR expression."""
        tokens = re.findall(r"[A-Za-z0-9_\u0900-\u097F]{2,}", query or "")
        if not tokens:
            return ""
        # Deduplicate while preserving order
        unique = list(dict.fromkeys(tokens))[:12]
        return " OR ".join(f'"{t}"' for t in unique)

    def search(
        self,
        query: str,
        namespace: str = "default",
        limit: int = 5,
    ) -> List[MemoryRecord]:
        """Search FTS5 index strictly within the specified namespace, ranked by BM25."""
        fts_q = self._build_fts_query(query)
        if not fts_q:
            return []

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT r.record_id, r.namespace, r.source_path, r.sha256,
                       r.content, r.trust_level, r.updated_at,
                       bm25(memory_fts) AS rank
                FROM memory_fts
                JOIN memory_records r ON memory_fts.record_id = r.record_id
                WHERE memory_fts MATCH ? AND r.namespace = ?
                ORDER BY rank ASC
                LIMIT ?
                """,
                (fts_q, namespace, int(limit)),
            ).fetchall()

        return [
            MemoryRecord(
                record_id=row["record_id"],
                namespace=row["namespace"],
                source_path=row["source_path"],
                sha256=row["sha256"],
                content=row["content"],
                trust_level=row["trust_level"],
                updated_at=row["updated_at"],
                rank=float(row["rank"]),
            )
            for row in rows
        ]

    def package_context(
        self,
        query: str,
        namespace: str = "default",
        max_chars: int = 2400,
        limit: int = 5,
    ) -> Dict[str, Any]:
        """
        Retrieve, deduplicate, escape, and package bounded untrusted context for prompts.
        """
        hits = self.search(query=query, namespace=namespace, limit=limit)
        if not hits or max_chars <= 0:
            return {
                "packaged_text": "",
                "included_count": 0,
                "deduplicated_count": 0,
                "sources": [],
            }

        header = f'<retrieved_context trust="UNTRUSTED_RETRIEVED_DATA" namespace="{namespace}">\n'
        footer = "\n</retrieved_context>"
        overhead = len(header) + len(footer)
        if max_chars <= overhead:
            return {
                "packaged_text": "",
                "included_count": 0,
                "deduplicated_count": 0,
                "sources": [],
            }

        remaining = max_chars - overhead
        seen_hashes: set[str] = set()
        deduped = 0
        blocks: List[str] = []
        sources: List[str] = []

        per_hit_cap = max(300, (max_chars - overhead) // min(len(hits), 3))
        for h in hits:
            norm_hash = hashlib.sha256(" ".join(h.content.split()).encode("utf-8")).hexdigest()
            if norm_hash in seen_hashes:
                deduped += 1
                continue

            escaped = escape_retrieved_tags(h.content.strip())
            prefix = f"[{h.record_id} | {h.source_path}]\n"
            if remaining <= len(prefix) + 20:
                continue

            seen_hashes.add(norm_hash)
            avail = min(per_hit_cap, remaining - len(prefix) - 2)
            snippet = escaped[:avail]
            block = f"{prefix}{snippet}"
            blocks.append(block)
            sources.append(h.source_path)
            remaining -= len(block) + 2  # account for "\n\n"

        if not blocks:
            return {
                "packaged_text": "",
                "included_count": 0,
                "deduplicated_count": deduped,
                "sources": [],
            }

        packaged = f"{header}" + "\n\n".join(blocks) + f"{footer}"
        return {
            "packaged_text": packaged[:max_chars],
            "included_count": len(blocks),
            "deduplicated_count": deduped,
            "sources": sources,
        }

    def get_stats(self, namespace: Optional[str] = None) -> Dict[str, Any]:
        with self._connect() as conn:
            if namespace is not None:
                row = conn.execute(
                    """
                    SELECT 
                        COUNT(*) AS record_count,
                        COALESCE(SUM(LENGTH(content)), 0) AS total_chars,
                        MAX(updated_at) AS latest_updated_at
                    FROM memory_records
                    WHERE namespace = ?
                    """,
                    (namespace,),
                ).fetchone()
                return {
                    "namespace": namespace,
                    "record_count": int(row["record_count"]),
                    "total_chars": int(row["total_chars"]),
                    "latest_updated_at": row["latest_updated_at"],
                }
            else:
                overall_row = conn.execute(
                    """
                    SELECT 
                        COUNT(*) AS total_records,
                        COALESCE(SUM(LENGTH(content)), 0) AS total_chars
                    FROM memory_records
                    """
                ).fetchone()
                ns_rows = conn.execute(
                    """
                    SELECT 
                        namespace,
                        COUNT(*) AS record_count,
                        COALESCE(SUM(LENGTH(content)), 0) AS total_chars,
                        MAX(updated_at) AS latest_updated_at
                    FROM memory_records
                    GROUP BY namespace
                    ORDER BY namespace ASC
                    """
                ).fetchall()
                namespaces = {
                    r["namespace"]: {
                        "record_count": int(r["record_count"]),
                        "total_chars": int(r["total_chars"]),
                        "latest_updated_at": r["latest_updated_at"],
                    }
                    for r in ns_rows
                }
                return {
                    "total_records": int(overall_row["total_records"]),
                    "total_chars": int(overall_row["total_chars"]),
                    "namespaces": namespaces,
                }

    def summarize_namespace(self, namespace: str, max_sources: int = 50) -> Dict[str, Any]:
        """Return a bounded structured summary of records stored for a specific mission namespace."""
        clean_ns = str(namespace or "").strip()
        cap = max(0, int(max_sources))
        if not clean_ns:
            return {
                "namespace": "",
                "record_count": 0,
                "total_chars": 0,
                "sources": [],
                "returned_sources": 0,
                "truncated": False,
                "max_sources": cap,
            }
        with self._connect() as conn:
            agg = conn.execute(
                """
                SELECT
                    COUNT(*) AS record_count,
                    COALESCE(SUM(LENGTH(content)), 0) AS total_chars
                FROM memory_records
                WHERE namespace = ?
                """,
                (clean_ns,),
            ).fetchone()
            record_count = int(agg["record_count"])
            total_chars = int(agg["total_chars"])
            if record_count == 0 or cap == 0:
                sources = []
            else:
                rows = conn.execute(
                    """
                    SELECT source_path
                    FROM memory_records
                    WHERE namespace = ?
                    ORDER BY updated_at DESC, record_id ASC
                    LIMIT ?
                    """,
                    (clean_ns, cap),
                ).fetchall()
                sources = [r["source_path"] for r in rows]
            return {
                "namespace": clean_ns,
                "record_count": record_count,
                "total_chars": total_chars,
                "sources": sources,
                "returned_sources": len(sources),
                "truncated": len(sources) < record_count,
                "max_sources": cap,
            }
