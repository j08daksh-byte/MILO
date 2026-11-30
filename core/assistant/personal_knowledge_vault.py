"""Local Personal Knowledge & Note Search Vault."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
from typing import Any, Iterable

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_INLINE_TAG_RE = re.compile(r"(?:^|[\s(])#([a-zA-Z][a-zA-Z0-9_-]*)")
_HEADING_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)

SUPPORTED_EXTENSIONS = frozenset({".md", ".markdown", ".json"})


@dataclass(frozen=True, slots=True)
class NoteRecord:
    """Normalized representation of an indexed personal note."""

    note_id: str
    title: str
    content: str
    tags: tuple[str, ...]
    source_path: str = ""
    format: str = "markdown"
    created_at: str = ""
    updated_at: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    word_count: int = 0


@dataclass(frozen=True, slots=True)
class SearchResult:
    """Ranked search result for a vault query."""

    note: NoteRecord
    score: float
    matched_terms: tuple[str, ...]
    matched_tags: tuple[str, ...]
    snippet: str


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _strip_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        return value[1:-1]
    return value


def _normalize_tags(raw_tags: Any) -> tuple[str, ...]:
    if raw_tags is None:
        return ()
    if isinstance(raw_tags, str):
        items: Iterable[Any] = [part.strip() for part in raw_tags.split(",")]
    elif isinstance(raw_tags, Iterable):
        items = raw_tags
    else:
        items = [raw_tags]

    seen: set[str] = set()
    normalized: list[str] = []
    for item in items:
        tag = str(item).strip().lstrip("#").lower()
        if tag and tag not in seen:
            seen.add(tag)
            normalized.append(tag)
    return tuple(normalized)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _file_mtime_iso(path: Path) -> str:
    ts = path.stat().st_mtime
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    normalized = text.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        return {}, normalized

    end_idx = normalized.find("\n---\n", 4)
    if end_idx == -1:
        if normalized.endswith("\n---"): 
            end_idx = len(normalized) - 3
            body = ""
        else:
            return {}, normalized
    else:
        body = normalized[end_idx + 5 :]

    raw_block = normalized[4:end_idx]
    meta: dict[str, Any] = {}
    current_list_key: str | None = None

    for line in raw_block.split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key is not None:
            item = _strip_quotes(stripped[2:].strip())
            existing = meta.get(current_list_key)
            if isinstance(existing, list):
                existing.append(item)
            else:
                meta[current_list_key] = [item]
            continue

        current_list_key = None
        if ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        key = key.strip()
        val = raw_val.strip()
        if not val:
            meta[key] = []
            current_list_key = key
        elif val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            meta[key] = (
                [_strip_quotes(part.strip()) for part in inner.split(",") if part.strip()]
                if inner
                else []
            )
        else:
            meta[key] = _strip_quotes(val)

    return meta, body.lstrip("\n")


def _extract_inline_tags(text: str) -> list[str]:
    return [match.group(1).lower() for match in _INLINE_TAG_RE.finditer(text)]


def _build_snippet(content: str, query_terms: list[str], max_len: int = 140) -> str:
    collapsed = " ".join(content.split())
    if not collapsed:
        return ""
    if len(collapsed) <= max_len:
        return collapsed

    lower = collapsed.lower()
    best_pos = -1
    for term in query_terms:
        pos = lower.find(term)
        if pos != -1 and (best_pos == -1 or pos < best_pos):
            best_pos = pos

    if best_pos == -1:
        return collapsed[: max_len - 3].rstrip() + "..."

    start = max(0, best_pos - max_len // 3)
    end = min(len(collapsed), start + max_len)
    if end - start < max_len:
        start = max(0, end - max_len)

    snippet = collapsed[start:end].strip()
    if start > 0:
        snippet = "..." + snippet
    if end < len(collapsed):
        snippet = snippet + "..."
    return snippet


def _sanitize_note_id(raw_id: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._/-]+", "-", raw_id.strip()).strip("-")
    return cleaned or "note"


class PersonalKnowledgeVault:
    """In-memory inverted-index vault for local Markdown and JSON notes."""

    def __init__(self, vault_dir: str | Path | None = None, auto_index: bool = True) -> None:
        self.vault_dir: Path | None = Path(vault_dir) if vault_dir is not None else None
        self._notes: dict[str, NoteRecord] = {}
        self._keyword_index: dict[str, dict[str, int]] = defaultdict(dict)
        self._title_index: dict[str, set[str]] = defaultdict(set)
        self._tag_index: dict[str, set[str]] = defaultdict(set)
        self._note_tokens: dict[str, set[str]] = {}
        self._note_title_tokens: dict[str, set[str]] = {}

        if self.vault_dir is not None and auto_index and self.vault_dir.exists():
            self.index_directory(self.vault_dir)

    def _remove_from_index(self, note_id: str) -> None:
        existing = self._notes.pop(note_id, None)
        if existing is None:
            return

        for token in self._note_tokens.pop(note_id, ()):
            postings = self._keyword_index.get(token)
            if postings is not None:
                postings.pop(note_id, None)
                if not postings:
                    del self._keyword_index[token]

        for token in self._note_title_tokens.pop(note_id, ()):
            title_ids = self._title_index.get(token)
            if title_ids is not None:
                title_ids.discard(note_id)
                if not title_ids:
                    del self._title_index[token]

        for tag in existing.tags:
            tag_ids = self._tag_index.get(tag)
            if tag_ids is not None:
                tag_ids.discard(note_id)
                if not tag_ids:
                    del self._tag_index[tag]

    def _add_to_index(self, note: NoteRecord) -> None:
        if note.note_id in self._notes:
            self._remove_from_index(note.note_id)

        self._notes[note.note_id] = note
        content_counts = Counter(_tokenize(note.content))
        title_tokens = set(_tokenize(note.title))

        for token, count in content_counts.items():
            self._keyword_index[token][note.note_id] = count
        for token in title_tokens:
            self._title_index[token].add(note.note_id)
        for tag in note.tags:
            self._tag_index[tag].add(note.note_id)

        self._note_tokens[note.note_id] = set(content_counts.keys())
        self._note_title_tokens[note.note_id] = title_tokens

    def _parse_file(self, path: Path, note_id: str) -> NoteRecord:
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            raise ValueError(f"Unsupported note file extension: {path.suffix}")

        raw_text = path.read_text(encoding="utf-8")
        default_ts = _file_mtime_iso(path)

        if suffix in {".md", ".markdown"}:
            meta, body = _parse_frontmatter(raw_text)
            title = str(meta.get("title") or "").strip()
            if not title:
                heading_match = _HEADING_RE.search(body)
                title = heading_match.group(1).strip() if heading_match else path.stem
            fm_tags = _normalize_tags(meta.get("tags"))
            inline_tags = _extract_inline_tags(body)
            tags = _normalize_tags([*fm_tags, *inline_tags])
            created_at = str(meta.get("created_at") or default_ts)
            updated_at = str(meta.get("updated_at") or default_ts)
            extra_meta = {
                k: v
                for k, v in meta.items()
                if k not in {"title", "tags", "created_at", "updated_at"}
            }
            return NoteRecord(
                note_id=note_id,
                title=title,
                content=body,
                tags=tags,
                source_path=str(path),
                format="markdown",
                created_at=created_at,
                updated_at=updated_at,
                metadata=extra_meta,
                word_count=len(_tokenize(body)),
            )

        data = json.loads(raw_text)
        if not isinstance(data, dict):
            raise ValueError(f"JSON note must be an object: {path}")

        resolved_id = str(data.get("id") or note_id)
        title = str(data.get("title") or path.stem).strip()
        content = str(data.get("content") or data.get("body") or data.get("text") or "")
        tags = _normalize_tags(data.get("tags"))
        created_at = str(data.get("created_at") or default_ts)
        updated_at = str(data.get("updated_at") or default_ts)
        raw_meta = data.get("metadata")
        extra_meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
        reserved = {"id", "title", "content", "body", "text", "tags", "created_at", "updated_at", "metadata"}
        for k, v in data.items():
            if k not in reserved:
                extra_meta[k] = v

        return NoteRecord(
            note_id=resolved_id,
            title=title,
            content=content,
            tags=tags,
            source_path=str(path),
            format="json",
            created_at=created_at,
            updated_at=updated_at,
            metadata=extra_meta,
            word_count=len(_tokenize(content)),
        )

    def index_file(self, file_path: str | Path, note_id: str | None = None) -> NoteRecord:
        """Index or re-index a single Markdown or JSON note file."""
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"Note file not found: {path}")

        resolved_id = note_id
        if resolved_id is None:
            if self.vault_dir is not None:
                try:
                    resolved_id = path.resolve().relative_to(self.vault_dir.resolve()).as_posix()
                except ValueError:
                    resolved_id = path.name
            else:
                resolved_id = path.name

        record = self._parse_file(path, resolved_id)
        self._add_to_index(record)
        return record

    def index_directory(
        self,
        directory: str | Path | None = None,
        ignore_errors: bool = True,
    ) -> dict[str, Any]:
        """Recursively index all Markdown and JSON notes in a directory."""
        target = Path(directory) if directory is not None else self.vault_dir
        if target is None:
            raise ValueError("No directory specified for indexing.")
        if not target.is_dir():
            raise FileNotFoundError(f"Vault directory not found: {target}")

        indexed = 0
        skipped = 0
        errors: list[dict[str, str]] = []

        for path in sorted(target.rglob("*")):
            if not path.is_file():
                continue
            if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                skipped += 1
                continue
            rel_id = path.relative_to(target).as_posix()
            try:
                record = self._parse_file(path, rel_id)
                self._add_to_index(record)
                indexed += 1
            except Exception as exc:
                if not ignore_errors:
                    raise
                errors.append({"path": str(path), "error": str(exc)})

        return {"indexed": indexed, "skipped": skipped, "errors": errors}

    def reindex(self, ignore_errors: bool = True) -> dict[str, Any]:
        """Clear the index and rebuild it from `vault_dir`."""
        if self.vault_dir is None:
            raise ValueError("Cannot reindex without a configured vault_dir.")
        self._notes.clear()
        self._keyword_index.clear()
        self._title_index.clear()
        self._tag_index.clear()
        self._note_tokens.clear()
        self._note_title_tokens.clear()
        return self.index_directory(self.vault_dir, ignore_errors=ignore_errors)

    def add_note(
        self,
        title: str,
        content: str,
        tags: Iterable[str] | None = None,
        note_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        persist: bool = False,
        fmt: str = "markdown",
    ) -> NoteRecord:
        """Add or update a note in the vault, optionally persisting it to disk."""
        fmt_lower = fmt.lower()
        if fmt_lower not in {"markdown", "json"}:
            raise ValueError(f"Unsupported note format: {fmt}")

        now = _utc_now_iso()
        norm_tags = _normalize_tags(tags)
        meta_copy = dict(metadata) if metadata else {}

        if note_id is None:
            slug = _sanitize_note_id(title.lower().replace(" ", "-"))
            ext = ".md" if fmt_lower == "markdown" else ".json"
            resolved_id = f"{slug}{ext}"
        else:
            resolved_id = note_id

        existing = self._notes.get(resolved_id)
        created_at = existing.created_at if existing is not None else now
        source_path = existing.source_path if existing is not None else ""

        if persist:
            if self.vault_dir is None:
                raise ValueError("Cannot persist note without a configured vault_dir.")
            self.vault_dir.mkdir(parents=True, exist_ok=True)
            target_path = self.vault_dir / resolved_id
            target_path.parent.mkdir(parents=True, exist_ok=True)
            if fmt_lower == "markdown":
                frontmatter_lines = ["---", f"title: {json.dumps(title)}"]
                if norm_tags:
                    frontmatter_lines.append(f"tags: [{', '.join(norm_tags)}]")
                frontmatter_lines.append(f"created_at: {json.dumps(created_at)}")
                frontmatter_lines.append(f"updated_at: {json.dumps(now)}")
                for k, v in meta_copy.items():
                    frontmatter_lines.append(f"{k}: {json.dumps(v)}")
                frontmatter_lines.append("---")
                payload = "\n".join(frontmatter_lines) + "\n\n" + content
                target_path.write_text(payload, encoding="utf-8")
            else:
                json_payload = {
                    "id": resolved_id,
                    "title": title,
                    "content": content,
                    "tags": list(norm_tags),
                    "created_at": created_at,
                    "updated_at": now,
                    "metadata": meta_copy,
                }
                target_path.write_text(json.dumps(json_payload, indent=2), encoding="utf-8")
            source_path = str(target_path)

        record = NoteRecord(
            note_id=resolved_id,
            title=title,
            content=content,
            tags=norm_tags,
            source_path=source_path,
            format=fmt_lower,
            created_at=created_at,
            updated_at=now,
            metadata=meta_copy,
            word_count=len(_tokenize(content)),
        )
        self._add_to_index(record)
        return record

    def get_note(self, note_id: str) -> NoteRecord | None:
        """Return a note by ID, or None if not present."""
        return self._notes.get(note_id)

    def remove_note(self, note_id: str, delete_file: bool = False) -> bool:
        """Remove a note from the index and optionally delete its backing file."""
        existing = self._notes.get(note_id)
        if existing is None:
            return False
        self._remove_from_index(note_id)
        if delete_file and existing.source_path:
            path = Path(existing.source_path)
            if path.is_file():
                path.unlink()
        return True

    def list_tags(self) -> dict[str, int]:
        """Return all indexed tags mapped to their note counts."""
        return {tag: len(ids) for tag, ids in sorted(self._tag_index.items())}

    def list_notes(self, tag: str | None = None) -> list[NoteRecord]:
        """List all indexed notes, optionally filtered by a single tag."""
        if tag is not None:
            norm = tag.strip().lstrip("#").lower()
            ids = self._tag_index.get(norm, set())
            notes = [self._notes[nid] for nid in ids]
        else:
            notes = list(self._notes.values())
        return sorted(notes, key=lambda n: (n.updated_at, n.note_id), reverse=True)

    def search(
        self,
        query: str = "",
        tags: Iterable[str] | None = None,
        match_all_tags: bool = True,
        match_all_terms: bool = False,
        limit: int = 20,
    ) -> list[SearchResult]:
        """Search notes using fast inverted tag and keyword indexes."""
        if limit <= 0 or not self._notes:
            return []

        norm_tags = _normalize_tags(tags)
        query_terms = list(dict.fromkeys(_tokenize(query)))

        candidate_ids: set[str]
        if norm_tags:
            tag_sets = [self._tag_index.get(t, set()) for t in norm_tags]
            if match_all_tags:
                candidate_ids = set.intersection(*tag_sets) if tag_sets else set()
            else:
                candidate_ids = set.union(*tag_sets) if tag_sets else set()
            if not candidate_ids:
                return []
        else:
            candidate_ids = set(self._notes.keys())

        if query_terms:
            term_note_sets: list[set[str]] = []
            for term in query_terms:
                matching = (
                    set(self._keyword_index.get(term, {}).keys())
                    | self._title_index.get(term, set())
                    | self._tag_index.get(term, set())
                )
                term_note_sets.append(matching)

            if match_all_terms:
                term_candidates = set.intersection(*term_note_sets)
            else:
                term_candidates = set.union(*term_note_sets)
            candidate_ids &= term_candidates
            if not candidate_ids:
                return []

        total_docs = len(self._notes)
        results: list[SearchResult] = []

        for note_id in candidate_ids:
            note = self._notes[note_id]
            matched_tags = tuple(t for t in norm_tags if t in note.tags)
            matched_terms: list[str] = []
            score = 0.0

            for term in query_terms:
                content_tf = self._keyword_index.get(term, {}).get(note_id, 0)
                in_title = note_id in self._title_index.get(term, set())
                in_tags = note_id in self._tag_index.get(term, set())
                if not (content_tf or in_title or in_tags):
                    continue
                matched_terms.append(term)
                df = len(
                    set(self._keyword_index.get(term, {}).keys())
                    | self._title_index.get(term, set())
                    | self._tag_index.get(term, set())
                )
                idf = math.log(1.0 + total_docs / (1.0 + df))
                if content_tf > 0:
                    score += (1.0 + math.log(content_tf)) * idf
                if in_title:
                    score += 3.0 * idf
                if in_tags:
                    score += 2.5 * idf

            if not query_terms:
                score = float(len(matched_tags)) if matched_tags else 1.0

            snippet = _build_snippet(note.content, query_terms)
            results.append(
                SearchResult(
                    note=note,
                    score=round(score, 6),
                    matched_terms=tuple(matched_terms),
                    matched_tags=matched_tags,
                    snippet=snippet,
                )
            )

        results.sort(key=lambda r: (r.score, r.note.updated_at, r.note.note_id), reverse=True)
        return results[:limit]

    def related_notes(self, note_id: str, limit: int = 5) -> list[SearchResult]:
        """Find notes related to `note_id` by shared tags and overlapping keywords."""
        anchor = self._notes.get(note_id)
        if anchor is None:
            raise KeyError(f"Unknown note_id: {note_id}")
        if limit <= 0 or len(self._notes) <= 1:
            return []

        anchor_tokens = self._note_tokens.get(note_id, set()) | self._note_title_tokens.get(note_id, set())
        anchor_tags = set(anchor.tags)
        candidates: list[SearchResult] = []

        for other_id, other in self._notes.items():
            if other_id == note_id:
                continue
            shared_tags = tuple(t for t in other.tags if t in anchor_tags)
            other_tokens = self._note_tokens.get(other_id, set()) | self._note_title_tokens.get(other_id, set())
            shared_terms = tuple(sorted(anchor_tokens & other_tokens))
            if not shared_tags and not shared_terms:
                continue
            score = len(shared_tags) * 3.0 + len(shared_terms) * 0.5
            candidates.append(
                SearchResult(
                    note=other,
                    score=round(score, 6),
                    matched_terms=shared_terms,
                    matched_tags=shared_tags,
                    snippet=_build_snippet(other.content, list(shared_terms)),
                )
            )

        candidates.sort(key=lambda r: (r.score, r.note.updated_at, r.note.note_id), reverse=True)
        return candidates[:limit]

    def stats(self) -> dict[str, Any]:
        """Return summary statistics for the indexed vault."""
        format_counts: Counter[str] = Counter(n.format for n in self._notes.values())
        return {
            "total_notes": len(self._notes),
            "total_tags": len(self._tag_index),
            "indexed_terms": len(self._keyword_index),
            "total_words": sum(n.word_count for n in self._notes.values()),
            "formats": dict(format_counts),
        }

    def export_snapshot(self) -> dict[str, Any]:
        """Export a JSON-serializable snapshot of all indexed notes and stats."""
        return {
            "stats": self.stats(),
            "notes": [
                {
                    "note_id": n.note_id,
                    "title": n.title,
                    "content": n.content,
                    "tags": list(n.tags),
                    "source_path": n.source_path,
                    "format": n.format,
                    "created_at": n.created_at,
                    "updated_at": n.updated_at,
                    "metadata": n.metadata,
                    "word_count": n.word_count,
                }
                for n in self.list_notes()
            ],
        }