"""CLI integration: explicit document ingestion into semantic memory."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from greatsage.cli import EXIT_INVALID, EXIT_OK, main


def _docs(tmp_path: Path) -> Path:
    docs = tmp_path / "docs"
    docs.mkdir(exist_ok=True)
    return docs


def test_memory_ingest_cli_json_search_and_no_content_echo(
    tmp_path: Path,
    valid_config_yaml: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    doc = _docs(tmp_path) / "guide.md"
    doc.write_text(
        "# Guide\n\nZephyr installation steps: " + ("repeat the setup check " * 20),
        encoding="utf-8",
    )

    code = main(
        [
            "memory", "ingest", str(doc),
            "--chunk-chars", "200",
            "--json",
            "--config", str(valid_config_yaml),
        ]
    )
    out = capsys.readouterr().out
    assert code == EXIT_OK
    data = json.loads(out)
    assert data["files_scanned"] == 1
    assert data["files_ingested"] == 1
    assert data["files_skipped"] == 0
    assert data["chunks_added"] >= 1
    assert data["skipped_reasons"] == {}
    assert data["errors"] == []
    assert "zephyr" not in out.lower()
    assert "content" not in data

    code = main(
        ["memory", "search", "zephyr", "--json", "--config", str(valid_config_yaml)]
    )
    out = capsys.readouterr().out
    assert code == EXIT_OK
    result = json.loads(out)
    assert result["total"] >= 1
    assert "content" not in result["items"][0]
    assert result["items"][0]["provenance"] == "document"

    code = main(
        [
            "memory", "search", "zephyr", "--json", "--content",
            "--config", str(valid_config_yaml),
        ]
    )
    out = capsys.readouterr().out
    assert code == EXIT_OK
    assert "Zephyr installation steps" in out


def test_memory_ingest_cli_text_and_idempotent_second_run(
    tmp_path: Path,
    valid_config_yaml: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    doc = _docs(tmp_path) / "notes.md"
    doc.write_text("plain notes for ingestion", encoding="utf-8")

    code = main(
        ["memory", "ingest", str(doc), "--config", str(valid_config_yaml)]
    )
    out = capsys.readouterr().out
    assert code == EXIT_OK
    assert "Great Sage Memory Ingest" in out
    assert "files       scanned 1, ingested 1, skipped 0" in out
    assert "chunks      added 1, skipped 0, removed 0" in out
    assert "plain notes" not in out

    code = main(
        ["memory", "ingest", str(doc), "--config", str(valid_config_yaml)]
    )
    out = capsys.readouterr().out
    assert code == EXIT_OK
    assert "files       scanned 1, ingested 0, skipped 1" in out
    assert "chunks      added 0, skipped 1, removed 0" in out
    assert "skipped     unchanged=1" in out


def test_memory_ingest_cli_recursive_and_replace(
    tmp_path: Path,
    valid_config_yaml: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    docs = _docs(tmp_path)
    (docs / "top.md").write_text("top document", encoding="utf-8")
    nested = docs / "nested"
    nested.mkdir()
    (nested / "deep.md").write_text("nested document", encoding="utf-8")

    code = main(
        ["memory", "ingest", str(docs), "--json", "--config", str(valid_config_yaml)]
    )
    data = json.loads(capsys.readouterr().out)
    assert code == EXIT_OK
    assert data["files_ingested"] == 1
    assert data["files_scanned"] == 1

    code = main(
        [
            "memory", "ingest", str(docs), "--recursive", "--replace", "--json",
            "--config", str(valid_config_yaml),
        ]
    )
    data = json.loads(capsys.readouterr().out)
    assert code == EXIT_OK
    assert data["files_ingested"] == 2
    assert data["files_scanned"] == 2
    assert data["chunks_removed"] == 1
    assert data["chunks_added"] == 2


def test_memory_ingest_cli_validation_errors(
    tmp_path: Path,
    valid_config_yaml: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    doc = _docs(tmp_path) / "note.md"
    doc.write_text("content", encoding="utf-8")

    code = main(
        ["memory", "ingest", str(doc), "--chunk-chars", "50", "--config", str(valid_config_yaml)]
    )
    assert code == EXIT_INVALID
    assert "chunk_chars" in capsys.readouterr().err

    code = main(
        ["memory", "ingest", str(tmp_path / "missing.md"), "--config", str(valid_config_yaml)]
    )
    assert code == EXIT_INVALID
    assert "not found" in capsys.readouterr().err

    allowed = tmp_path / "allowed"
    allowed.mkdir()
    d = str(tmp_path).replace("\\", "/")
    narrowed = tmp_path / "narrow.yaml"
    narrowed.write_text(
        valid_config_yaml.read_text(encoding="utf-8").replace(
            f'allowed_roots: ["{d}"]',
            f'allowed_roots: ["{allowed.as_posix()}"]',
        ),
        encoding="utf-8",
    )
    code = main(
        ["memory", "ingest", str(doc), "--config", str(narrowed)]
    )
    assert code == EXIT_INVALID
    assert "outside allowed roots" in capsys.readouterr().err


def test_memory_requires_subcommand_after_ingest_added() -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["memory"])
    assert excinfo.value.code == 2
