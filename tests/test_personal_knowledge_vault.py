import json
from pathlib import Path

import pytest

from personal_knowledge_vault import NoteRecord, PersonalKnowledgeVault, SearchResult


def _create_sample_vault(root: Path) -> Path:
    (root / "projects").mkdir(parents=True, exist_ok=True)

    (root / "python_tips.md").write_text(
        "---\n"
        "title: \"Python Performance Tips\"\n"
        "tags: [python, performance]\n"
        "author: Daksh\n"
        "---\n"
        "Use generators and built-in collections for fast iteration. #optimization\n",
        encoding="utf-8",
    )

    (root / "projects" / "milo_roadmap.md").write_text(
        "---\n"
        "tags:\n"
        "  - milo\n"
        "  - architecture\n"
        "---\n"
        "# MILO Companion Roadmap\n\n"
        "Local knowledge vault with fast inverted index search and #python helpers.\n",
        encoding="utf-8",
    )

    (root / "reading_list.json").write_text(
        json.dumps(
            {
                "id": "reading-list",
                "title": "Systems Reading List",
                "content": "Designing Data-Intensive Applications and search engine indexing.",
                "tags": ["books", "architecture"],
                "priority": "high",
            }
        ),
        encoding="utf-8",
    )

    (root / "ignored.txt").write_text("plain text should be skipped", encoding="utf-8")
    return root


def test_index_directory_loads_markdown_and_json(tmp_path: Path) -> None:
    vault_dir = _create_sample_vault(tmp_path)
    vault = PersonalKnowledgeVault(vault_dir)

    stats = vault.stats()
    assert stats["total_notes"] == 3
    assert stats["formats"] == {"markdown": 2, "json": 1}

    md_note = vault.get_note("python_tips.md")
    assert isinstance(md_note, NoteRecord)
    assert md_note.title == "Python Performance Tips"
    assert md_note.tags == ("python", "performance", "optimization")
    assert md_note.metadata["author"] == "Daksh"

    nested_note = vault.get_note("projects/milo_roadmap.md")
    assert nested_note is not None
    assert nested_note.title == "MILO Companion Roadmap"
    assert nested_note.tags == ("milo", "architecture", "python")

    json_note = vault.get_note("reading-list")
    assert json_note is not None
    assert json_note.format == "json"
    assert json_note.metadata["priority"] == "high"


def test_tag_search_and_normalization(tmp_path: Path) -> None:
    vault = PersonalKnowledgeVault(_create_sample_vault(tmp_path))

    all_python = vault.search(tags=["#Python"])
    assert {r.note.note_id for r in all_python} == {"python_tips.md", "projects/milo_roadmap.md"}
    assert all(isinstance(r, SearchResult) for r in all_python)

    strict_match = vault.search(tags=["python", "architecture"], match_all_tags=True)
    assert [r.note.note_id for r in strict_match] == ["projects/milo_roadmap.md"]

    any_match = vault.search(tags=["books", "performance"], match_all_tags=False)
    assert {r.note.note_id for r in any_match} == {"reading-list", "python_tips.md"}

    assert vault.search(tags=["nonexistent"]) == []


def test_keyword_search_ranking_and_filters(tmp_path: Path) -> None:
    vault = PersonalKnowledgeVault(_create_sample_vault(tmp_path))

    # Title match should rank "Python Performance Tips" above body/tag-only match
    results = vault.search(query="python")
    assert len(results) == 2
    assert results[0].note.note_id == "python_tips.md"
    assert "python" in results[0].matched_terms

    # Combined keyword + tag filter
    filtered = vault.search(query="indexing", tags=["architecture"])
    assert [r.note.note_id for r in filtered] == ["reading-list"]

    # match_all_terms=True requires every term
    all_terms = vault.search(query="generators iteration", match_all_terms=True)
    assert [r.note.note_id for r in all_terms] == ["python_tips.md"]

    none_terms = vault.search(query="generators nonexistent", match_all_terms=True)
    assert none_terms == []

    assert vault.search(limit=0) == []


def test_add_update_persist_and_remove_note(tmp_path: Path) -> None:
    vault = PersonalKnowledgeVault(tmp_path)

    created = vault.add_note(
        title="Daily Journal",
        content="Reflected on deep work habits and focus blocks.",
        tags=["journal", "habits"],
        note_id="daily/journal.md",
        persist=True,
        fmt="markdown",
    )
    assert (tmp_path / "daily" / "journal.md").is_file()
    assert created.word_count == 8

    # Reload in a fresh vault from disk
    reloaded = PersonalKnowledgeVault(tmp_path)
    loaded_note = reloaded.get_note("daily/journal.md")
    assert loaded_note is not None
    assert loaded_note.title == "Daily Journal"
    assert loaded_note.tags == ("journal", "habits")

    # Update note and verify old tags/tokens are purged from index
    vault.add_note(
        title="Daily Journal",
        content="Switched focus to morning exercise.",
        tags=["health"],
        note_id="daily/journal.md",
        persist=True,
        fmt="markdown",
    )
    assert vault.search(tags=["habits"]) == []
    assert vault.search(query="reflection") == []
    assert [r.note.note_id for r in vault.search(tags=["health"])] == ["daily/journal.md"]

    # JSON persistence
    vault.add_note(
        title="Bookmarks",
        content="Useful standard library references.",
        tags=["reference"],
        note_id="bookmarks.json",
        persist=True,
        fmt="json",
    )
    assert (tmp_path / "bookmarks.json").is_file()

    # Removal with file deletion
    assert vault.remove_note("daily/journal.md", delete_file=True) is True
    assert not (tmp_path / "daily" / "journal.md").exists()
    assert vault.get_note("daily/journal.md") is None
    assert vault.remove_note("does-not-exist") is False


def test_related_notes_list_tags_and_snapshot(tmp_path: Path) -> None:
    vault = PersonalKnowledgeVault(_create_sample_vault(tmp_path))

    tag_counts = vault.list_tags()
    assert tag_counts["python"] == 2
    assert tag_counts["architecture"] == 2

    related = vault.related_notes("projects/milo_roadmap.md", limit=5)
    assert len(related) == 2
    related_ids = {r.note.note_id for r in related}
    assert related_ids == {"python_tips.md", "reading-list"}

    with pytest.raises(KeyError):
        vault.related_notes("missing-note")

    snapshot = vault.export_snapshot()
    assert snapshot["stats"]["total_notes"] == 3
    assert len(snapshot["notes"]) == 3


def test_error_handling_for_invalid_paths_and_malformed_json(tmp_path: Path) -> None:
    vault = PersonalKnowledgeVault()
    with pytest.raises(FileNotFoundError):
        vault.index_directory(tmp_path / "missing_dir")

    bad_json = tmp_path / "broken.json"
    bad_json.write_text("{not valid json", encoding="utf-8")

    report = vault.index_directory(tmp_path, ignore_errors=True)
    assert report["indexed"] == 0
    assert len(report["errors"]) == 1

    with pytest.raises(json.JSONDecodeError):
        vault.index_directory(tmp_path, ignore_errors=False)

    with pytest.raises(ValueError):
        vault.add_note("Title", "Body", fmt="xml")