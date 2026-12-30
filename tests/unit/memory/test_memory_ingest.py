"""Document ingestion: deterministic chunking, bounds, provenance, idempotence."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from greatsage.configuration.loader import load_config
from greatsage.configuration.model import SageConfig
from greatsage.events.models import MEMORY_CREATED
from greatsage.exceptions import MemoryValidationError
from greatsage.memory.ingest import DocumentIngester, chunk_text
from greatsage.memory.models import MemoryType
from greatsage.memory.service import MemoryService


@pytest.fixture
def config(valid_config_yaml: Path) -> SageConfig:
    return load_config(valid_config_yaml).config


@pytest.fixture
def memory(config: SageConfig):
    svc = MemoryService()
    svc.start(config)
    yield svc
    svc.shutdown()


def _docs(tmp_path: Path) -> Path:
    docs = tmp_path / "docs"
    docs.mkdir(exist_ok=True)
    return docs


def test_chunk_text_packs_lines_within_limit() -> None:
    text = "\r\n".join(
        ["alpha beta gamma delta " * 6, "", "epsilon zeta eta theta " * 6]
    )
    chunks = chunk_text(text, max_chars=200)
    assert len(chunks) >= 2
    assert all(chunk and len(chunk) <= 200 for chunk in chunks)
    assert "alpha" in chunks[0]
    assert "epsilon" in chunks[-1]
    assert chunks == chunk_text(text, max_chars=200)


def test_chunk_text_splits_oversized_lines_on_spaces() -> None:
    long_line = " ".join(f"word{index}" for index in range(120))
    chunks = chunk_text(long_line, max_chars=200)
    assert len(chunks) > 2
    assert all(len(chunk) <= 200 for chunk in chunks)
    assert all(not chunk.startswith(" ") and not chunk.endswith(" ") for chunk in chunks)


def test_chunk_text_empty_and_invalid_limit() -> None:
    assert chunk_text("") == []
    assert chunk_text("   \n\n  ") == []
    assert chunk_text("short") == ["short"]
    with pytest.raises(MemoryValidationError, match="chunk_chars"):
        chunk_text("text", max_chars=50)
    with pytest.raises(MemoryValidationError, match="chunk_chars"):
        chunk_text("text", max_chars=5000)


def test_ingest_document_creates_semantic_chunks_with_provenance(
    tmp_path: Path, memory: MemoryService, config: SageConfig
) -> None:
    events: list = []
    memory.publisher = events.append
    doc = _docs(tmp_path) / "notes.md"
    body = "\n".join(
        f"Paragraph {index}: " + ("sage memory ingestion " * 10) for index in range(4)
    )
    doc.write_text(body, encoding="utf-8")

    report = DocumentIngester(memory, config).ingest(
        str(doc), chunk_chars=200, max_chunks=50
    )

    assert report.files_scanned == 1
    assert report.files_ingested == 1
    assert report.files_skipped == 0
    assert report.chunks_added >= 2
    assert report.chunks_skipped == 0
    assert report.errors == ()
    stored = memory.retrieve(
        memory_type=MemoryType.SEMANTIC,
        provenance="document",
        source=doc.resolve().as_posix(),
        limit=None,
    )
    assert stored.total == report.chunks_added
    indexes = []
    for item in stored.items:
        entry = item.memory
        assert entry.memory_type is MemoryType.SEMANTIC
        assert entry.provenance == "document"
        assert entry.metadata["document"] == doc.resolve().as_posix()
        assert entry.metadata["document_name"] == "notes.md"
        assert entry.metadata["chunk_count"] == report.chunks_added
        assert entry.metadata["extension"] == ".md"
        assert len(entry.metadata["content_hash"]) == 16
        assert isinstance(entry.content, str) and entry.content
        indexes.append(entry.metadata["chunk_index"])
    assert sorted(indexes) == list(range(1, report.chunks_added + 1))
    created = [event for event in events if event.type == MEMORY_CREATED]
    assert len(created) == report.chunks_added
    for event in created:
        assert "content" not in event.payload
        assert "sage memory ingestion" not in str(event.payload)


def test_ingest_skips_protected_binary_unsupported_and_large_files(
    tmp_path: Path, memory: MemoryService, config: SageConfig
) -> None:
    docs = _docs(tmp_path)
    (docs / "good.txt").write_text("zephyr notes", encoding="utf-8")
    (docs / "sage.yaml").write_text("protected: true", encoding="utf-8")
    (docs / "binary.txt").write_bytes(b"\x00\x01\x02binary")
    (docs / "image.png").write_bytes(b"\x89PNG\r\n")
    (docs / "large.txt").write_text("x" * 500, encoding="utf-8")
    (docs / ".hidden.md").write_text("hidden", encoding="utf-8")

    report = DocumentIngester(memory, config).ingest(
        str(docs), max_file_bytes=100, chunk_chars=200
    )

    assert report.files_ingested == 1
    assert report.chunks_added == 1
    # Hidden files are not candidates; the other skips are reported by reason.
    assert report.files_scanned == 5
    assert report.skipped_reasons == {
        "binary": 1,
        "protected": 1,
        "too_large": 1,
        "unsupported": 1,
    }


def test_ingest_rejects_outside_roots_denied_roots_and_bad_bounds(
    tmp_path: Path, memory: MemoryService, config: SageConfig
) -> None:
    docs = _docs(tmp_path)
    doc = docs / "note.md"
    doc.write_text("allowed content", encoding="utf-8")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    narrowed = replace(
        config,
        tools=replace(config.tools, allowed_roots=(allowed,), denied_roots=()),
    )
    with pytest.raises(MemoryValidationError, match="outside allowed roots"):
        DocumentIngester(memory, narrowed).ingest(str(doc))

    denied = replace(
        config,
        tools=replace(config.tools, denied_roots=(docs,)),
    )
    with pytest.raises(MemoryValidationError, match="denied root"):
        DocumentIngester(memory, denied).ingest(str(doc))

    ingester = DocumentIngester(memory, config)
    with pytest.raises(MemoryValidationError, match="not found"):
        ingester.ingest(str(tmp_path / "missing.md"))
    with pytest.raises(MemoryValidationError, match="max_files"):
        ingester.ingest(str(doc), max_files=0)
    with pytest.raises(MemoryValidationError, match="max_file_bytes"):
        ingester.ingest(str(doc), max_file_bytes=0)
    with pytest.raises(MemoryValidationError, match="chunk_chars"):
        ingester.ingest(str(doc), chunk_chars=50)
    with pytest.raises(MemoryValidationError, match="max_chunks"):
        ingester.ingest(str(doc), max_chunks=0)
    with pytest.raises(MemoryValidationError, match="confidence"):
        ingester.ingest(str(doc), confidence=2.0)


def test_ingest_is_idempotent_and_adds_only_new_chunks(
    tmp_path: Path, memory: MemoryService, config: SageConfig
) -> None:
    doc = _docs(tmp_path) / "notes.md"
    first = "Paragraph alpha " + ("content " * 25)
    second = "Paragraph beta " + ("content " * 25)
    doc.write_text(f"{first}\n{second}\n", encoding="utf-8")
    ingester = DocumentIngester(memory, config)

    first_report = ingester.ingest(str(doc), chunk_chars=300)
    assert first_report.chunks_added == 2

    repeat_report = ingester.ingest(str(doc), chunk_chars=300)
    assert repeat_report.chunks_added == 0
    assert repeat_report.chunks_skipped == 2
    assert repeat_report.files_ingested == 0
    assert repeat_report.files_skipped == 1
    assert repeat_report.skipped_reasons == {"unchanged": 1}

    third = "Paragraph gamma " + ("content " * 25)
    doc.write_text(f"{first}\n{second}\n{third}\n", encoding="utf-8")
    update_report = ingester.ingest(str(doc), chunk_chars=300)
    assert update_report.chunks_added == 1
    assert update_report.chunks_skipped == 2
    assert update_report.files_ingested == 1
    stored = memory.retrieve(
        memory_type=MemoryType.SEMANTIC,
        provenance="document",
        source=doc.resolve().as_posix(),
        limit=None,
    )
    assert stored.total == 3


def test_ingest_replace_soft_deletes_old_chunks(
    tmp_path: Path, memory: MemoryService, config: SageConfig
) -> None:
    doc = _docs(tmp_path) / "replace.md"
    doc.write_text("old first paragraph\nold second paragraph", encoding="utf-8")
    ingester = DocumentIngester(memory, config)
    first = ingester.ingest(str(doc), chunk_chars=200, max_chunks=10)
    assert first.chunks_added >= 1
    old_count = first.chunks_added

    doc.write_text("new single paragraph", encoding="utf-8")
    report = ingester.ingest(str(doc), chunk_chars=200, replace=True)
    assert report.chunks_removed == old_count
    assert report.chunks_added == 1
    active = memory.retrieve(
        memory_type=MemoryType.SEMANTIC,
        provenance="document",
        source=doc.resolve().as_posix(),
        limit=None,
    )
    assert active.total == 1
    assert active.items[0].memory.content == "new single paragraph"
    everything = memory.retrieve(
        memory_type=MemoryType.SEMANTIC,
        provenance="document",
        source=doc.resolve().as_posix(),
        include_deleted=True,
        limit=None,
    )
    assert everything.total == old_count + 1


def test_ingest_recursive_file_limit_and_chunk_budget(
    tmp_path: Path, memory: MemoryService, config: SageConfig
) -> None:
    docs = _docs(tmp_path)
    (docs / "top.md").write_text("top level note", encoding="utf-8")
    nested = docs / "nested"
    nested.mkdir()
    (nested / "deep.md").write_text("deep note", encoding="utf-8")
    vendor = docs / "node_modules"
    vendor.mkdir()
    (vendor / "ignored.md").write_text("ignored", encoding="utf-8")
    ingester = DocumentIngester(memory, config)

    shallow = ingester.ingest(str(docs), recursive=False)
    assert shallow.files_scanned == 1
    assert shallow.files_ingested == 1

    deep = ingester.ingest(str(docs), recursive=True, replace=True)
    assert deep.files_ingested == 2
    assert deep.files_scanned == 2  # node_modules is never traversed

    (docs / "second.md").write_text("second top level note", encoding="utf-8")
    limited = ingester.ingest(str(docs), recursive=True, max_files=1, replace=True)
    assert limited.truncated is True
    assert limited.files_scanned == 1

    budget_doc = tmp_path / "budget.md"
    budget_doc.write_text(
        "\n".join(f"line {index} " + ("word " * 40) for index in range(4)),
        encoding="utf-8",
    )
    budget = DocumentIngester(memory, config).ingest(
        str(budget_doc), chunk_chars=200, max_chunks=1
    )
    assert budget.chunks_added == 1
    assert budget.truncated is True
    assert budget.skipped_reasons.get("chunk_budget") == 1
