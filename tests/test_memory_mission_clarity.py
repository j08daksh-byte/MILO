


def test_memory_index_summarize_namespace(tmp_path):
    from core.context.memory_index import MemoryIndex

    db_file = str(tmp_path / "memory_index.db")
    idx = MemoryIndex(db_path=db_file)
    empty = idx.summarize_namespace("nonexistent")
    assert empty["record_count"] == 0
    assert empty["total_chars"] == 0
    assert empty["sources"] == []
    assert empty["returned_sources"] == 0
    assert empty["truncated"] is False

    idx.upsert_record(namespace="pilot", source_path="docs/a.md", content="hello")
    idx.upsert_record(namespace="pilot", source_path="docs/b.md", content="world!")
    idx.upsert_record(namespace="other", source_path="docs/c.md", content="skip")

    summary = idx.summarize_namespace("pilot")
    assert summary["namespace"] == "pilot"
    assert summary["record_count"] == 2
    assert summary["total_chars"] == 11
    assert summary["returned_sources"] == 2
    assert summary["truncated"] is False
    assert "docs/a.md" in summary["sources"]
    assert "docs/b.md" in summary["sources"]


def test_memory_index_summarize_namespace_bounded_cap(tmp_path):
    from core.context.memory_index import MemoryIndex

    db_file = str(tmp_path / "memory_index.db")
    idx = MemoryIndex(db_path=db_file)
    for i in range(5):
        idx.upsert_record(namespace="bounded", source_path=f"docs/{i}.md", content=f"item{i}")
    idx.upsert_record(namespace="isolated", source_path="docs/other.md", content="ignore_me")

    capped = idx.summarize_namespace("bounded", max_sources=2)
    assert capped["namespace"] == "bounded"
    assert capped["record_count"] == 5
    assert capped["total_chars"] == 25
    assert capped["max_sources"] == 2
    assert capped["returned_sources"] == 2
    assert len(capped["sources"]) == 2
    assert capped["truncated"] is True
