from __future__ import annotations

from pathlib import Path

from core.context.memory_index import MemoryIndex


def test_list_namespaces_empty_and_bounded(tmp_path: Path) -> None:
    idx = MemoryIndex(str(tmp_path / "memory.db"))
    assert idx.list_namespaces() == []

    idx.upsert_record(namespace="zebra", source_path="a.txt", content="alpha")
    idx.upsert_record(namespace="alpha", source_path="b.txt", content="beta")
    idx.upsert_record(namespace="alpha", source_path="c.txt", content="gamma")
    idx.upsert_record(namespace="middle", source_path="d.txt", content="delta")

    assert idx.list_namespaces() == ["alpha", "middle", "zebra"]
    assert idx.list_namespaces(limit=2) == ["alpha", "middle"]
    assert idx.list_namespaces(limit=0) == ["alpha"]
