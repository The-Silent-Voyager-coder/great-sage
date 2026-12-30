"""Bounded local document ingestion into semantic-memory chunks.

Explicit operator action only (`greatsage memory ingest PATH`), never an
automatic conversation write. Every path is canonicalized and checked against
the configured allowed/denied roots and protected-file rules before reading.
Hidden/vendor/cache directories and binary files are skipped, reads are
bounded by file count and byte budgets, and chunking is deterministic so
re-ingesting an unchanged document skips existing chunks by content hash.
Chunks are stored as SEMANTIC memories with provenance=document and metadata
identifying the source document and chunk position; content and file text are
never placed in events or logs.
"""

from __future__ import annotations

import hashlib
import os
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from greatsage.configuration.model import SageConfig
from greatsage.exceptions import MemoryValidationError
from greatsage.memory.models import MemoryType, Provenance
from greatsage.memory.service import MemoryService
from greatsage.tools.pathsecurity import canonicalize, is_protected_path, is_within
from greatsage.tools.redaction import redact_secrets

DEFAULT_CHUNK_CHARS = 1200
MIN_CHUNK_CHARS = 200
MAX_CHUNK_CHARS = 4000
DEFAULT_MAX_FILES = 50
MAX_FILES_CEILING = 200
DEFAULT_MAX_FILE_BYTES = 512 * 1024
MAX_FILE_BYTES_CEILING = 2 * 1024 * 1024
DEFAULT_MAX_CHUNKS = 500
MAX_CHUNKS_CEILING = 2000
MAX_TOTAL_BYTES = 8 * 1024 * 1024
MAX_ERRORS = 20

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".md", ".markdown", ".mdx", ".txt", ".rst",
        ".py", ".js", ".ts", ".tsx", ".jsx", ".json",
        ".yaml", ".yml", ".toml", ".ini", ".cfg", ".properties",
        ".csv", ".tsv", ".html", ".htm", ".xml", ".sql",
        ".sh", ".ps1", ".cmd", ".bat",
        ".c", ".h", ".cc", ".cpp", ".hpp",
        ".java", ".kt", ".go", ".rs", ".rb", ".php",
        ".css", ".scss", ".vue", ".svelte", ".gradle",
    }
)

_SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git", ".hg", ".svn",
        ".mypy_cache", ".pytest_cache", ".ruff_cache", ".idea", ".vscode",
        ".venv", "venv", "env", "node_modules", "__pycache__", "site-packages",
        "dist", "build", "target", ".next", ".nuxt", ".tox", ".eggs",
    }
)


def chunk_text(text: str, *, max_chars: int = DEFAULT_CHUNK_CHARS) -> list[str]:
    """Split text into deterministic line-packed chunks of at most max_chars."""
    if max_chars < MIN_CHUNK_CHARS or max_chars > MAX_CHUNK_CHARS:
        raise MemoryValidationError(
            f"chunk_chars must be in {MIN_CHUNK_CHARS}..{MAX_CHUNK_CHARS}"
        )
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    def flush() -> None:
        nonlocal current, current_len
        chunk = "\n".join(current).strip()
        if chunk:
            chunks.append(chunk)
        current = []
        current_len = 0

    if len(normalized) <= max_chars:
        stripped = normalized.strip()
        return [stripped] if stripped else []

    for raw_line in normalized.split("\n"):
        line = raw_line.rstrip()
        while len(line) > max_chars:
            if current:
                flush()
            piece = line[:max_chars]
            cut = piece.rfind(" ")
            if cut >= max_chars // 2:
                piece = piece[:cut]
            stripped_piece = piece.strip()
            if stripped_piece:
                chunks.append(stripped_piece)
            line = line[len(piece):].lstrip()
        if not current and not line.strip():
            continue
        needed = len(line) + (1 if current else 0)
        if current and current_len + needed > max_chars:
            flush()
            if not line.strip():
                continue
            needed = len(line)
        current.append(line)
        current_len += needed
    flush()
    return chunks


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class IngestReport:
    path: str
    recursive: bool
    files_scanned: int
    files_ingested: int
    files_skipped: int
    chunks_added: int
    chunks_skipped: int
    chunks_removed: int
    truncated: bool
    skipped_reasons: dict[str, int]
    errors: tuple[dict[str, str], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "recursive": self.recursive,
            "files_scanned": self.files_scanned,
            "files_ingested": self.files_ingested,
            "files_skipped": self.files_skipped,
            "chunks_added": self.chunks_added,
            "chunks_skipped": self.chunks_skipped,
            "chunks_removed": self.chunks_removed,
            "truncated": self.truncated,
            "skipped_reasons": dict(sorted(self.skipped_reasons.items())),
            "errors": list(self.errors),
        }


class DocumentIngester:
    """Ingest local text documents into semantic memory chunks (explicit only)."""

    def __init__(self, memory: MemoryService, config: SageConfig) -> None:
        self._memory = memory
        self._config = config

    def ingest(
        self,
        path: str,
        *,
        recursive: bool = False,
        replace: bool = False,
        max_files: int = DEFAULT_MAX_FILES,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
        chunk_chars: int = DEFAULT_CHUNK_CHARS,
        max_chunks: int = DEFAULT_MAX_CHUNKS,
        confidence: float | None = None,
    ) -> IngestReport:
        """Chunk and store documents under ``path`` with provenance metadata."""
        if max_files < 1 or max_files > MAX_FILES_CEILING:
            raise MemoryValidationError(
                f"max_files must be an integer in 1..{MAX_FILES_CEILING}"
            )
        if max_file_bytes < 1 or max_file_bytes > MAX_FILE_BYTES_CEILING:
            raise MemoryValidationError(
                f"max_file_bytes must be in 1..{MAX_FILE_BYTES_CEILING}"
            )
        if chunk_chars < MIN_CHUNK_CHARS or chunk_chars > MAX_CHUNK_CHARS:
            raise MemoryValidationError(
                f"chunk_chars must be in {MIN_CHUNK_CHARS}..{MAX_CHUNK_CHARS}"
            )
        if max_chunks < 1 or max_chunks > MAX_CHUNKS_CEILING:
            raise MemoryValidationError(
                f"max_chunks must be in 1..{MAX_CHUNKS_CEILING}"
            )
        if confidence is not None and not 0.0 <= float(confidence) <= 1.0:
            raise MemoryValidationError("confidence must be between 0.0 and 1.0")
        root = self._authorize(path)
        allowed = self._config.tools.allowed_roots
        denied = self._config.tools.denied_roots

        candidates: list[Path] = []
        truncated = False
        if root.is_file():
            candidates = [root]
            root_dir = root.parent
        else:
            root_dir = root
            for current, dirs, files in os.walk(root, followlinks=False):
                dirs[:] = sorted(
                    name
                    for name in dirs
                    if not name.startswith(".") and name not in _SKIP_DIRS
                )
                for name in sorted(files):
                    if name.startswith("."):
                        continue
                    candidates.append(Path(current) / name)
                    if len(candidates) > max_files:
                        candidates.pop()
                        truncated = True
                        break
                if truncated:
                    break
                if not recursive:
                    break

        skipped: Counter[str] = Counter()
        errors: list[dict[str, str]] = []
        files_scanned = 0
        files_ingested = 0
        files_skipped = 0
        chunks_added = 0
        chunks_skipped = 0
        chunks_removed = 0
        total_bytes = 0

        for candidate in candidates:
            files_scanned += 1
            try:
                resolved = candidate.resolve()
            except OSError as exc:
                files_skipped += 1
                skipped["error"] += 1
                self._add_error(errors, candidate, exc)
                continue
            reason = self._skip_reason(
                resolved,
                root_dir=root_dir,
                allowed=allowed,
                denied=denied,
                max_file_bytes=max_file_bytes,
            )
            if reason is not None:
                files_skipped += 1
                skipped[reason] += 1
                continue
            try:
                size = resolved.stat().st_size
                if total_bytes + size > MAX_TOTAL_BYTES:
                    truncated = True
                    files_skipped += 1
                    skipped["byte_budget"] += 1
                    continue
                data = resolved.read_bytes()
            except OSError as exc:
                files_skipped += 1
                skipped["error"] += 1
                self._add_error(errors, resolved, exc)
                continue
            total_bytes += len(data)
            if b"\x00" in data[:4096]:
                files_skipped += 1
                skipped["binary"] += 1
                continue
            text = data.decode("utf-8", errors="replace")
            chunks = chunk_text(text, max_chars=chunk_chars)
            if not chunks:
                files_skipped += 1
                skipped["empty"] += 1
                continue

            source = resolved.as_posix()
            existing = self._memory.retrieve(
                memory_type=MemoryType.SEMANTIC,
                provenance=Provenance.DOCUMENT.value,
                source=source,
                limit=None,
            )
            existing_items = list(existing.items)
            existing_hashes: set[str] = set()
            if replace and existing_items:
                for item in existing_items:
                    self._memory.forget(item.memory.id)
                    chunks_removed += 1
            else:
                for item in existing_items:
                    value = item.memory.metadata.get("content_hash")
                    if isinstance(value, str) and value:
                        existing_hashes.add(value)

            added_for_file = 0
            skipped_for_file = 0
            hit_budget = False
            chunk_count = len(chunks)
            for index, chunk in enumerate(chunks, start=1):
                digest = _content_hash(chunk)
                if digest in existing_hashes:
                    chunks_skipped += 1
                    skipped_for_file += 1
                    continue
                if chunks_added >= max_chunks:
                    truncated = True
                    hit_budget = True
                    break
                metadata = {
                    "document": source,
                    "document_name": resolved.name,
                    "chunk_index": index,
                    "chunk_count": chunk_count,
                    "content_hash": digest,
                    "extension": resolved.suffix.lower(),
                }
                self._memory.add_semantic(
                    chunk,
                    source=source,
                    provenance=Provenance.DOCUMENT.value,
                    confidence=confidence,
                    metadata=metadata,
                )
                chunks_added += 1
                added_for_file += 1
            if hit_budget:
                skipped["chunk_budget"] += 1
            if added_for_file:
                files_ingested += 1
            elif hit_budget:
                files_skipped += 1
            elif skipped_for_file:
                files_skipped += 1
                skipped["unchanged"] += 1
            else:
                files_skipped += 1
                skipped["empty"] += 1

        return IngestReport(
            path=root.as_posix(),
            recursive=recursive,
            files_scanned=files_scanned,
            files_ingested=files_ingested,
            files_skipped=files_skipped,
            chunks_added=chunks_added,
            chunks_skipped=chunks_skipped,
            chunks_removed=chunks_removed,
            truncated=truncated,
            skipped_reasons=dict(skipped),
            errors=tuple(errors),
        )

    def _authorize(self, path: str) -> Path:
        if not isinstance(path, str) or not path.strip():
            raise MemoryValidationError("ingest path must be a non-empty string")
        base = self._config.tools.working_directory
        resolved = canonicalize(path.strip(), base)
        if not any(is_within(resolved, root) for root in self._config.tools.allowed_roots):
            raise MemoryValidationError(
                f"ingest path is outside allowed roots: {resolved}"
            )
        if any(is_within(resolved, root) for root in self._config.tools.denied_roots):
            raise MemoryValidationError(f"ingest path is inside a denied root: {resolved}")
        if not resolved.exists():
            raise MemoryValidationError(f"ingest path not found: {resolved}")
        return resolved

    @staticmethod
    def _skip_reason(
        resolved: Path,
        *,
        root_dir: Path,
        allowed: tuple[Path, ...],
        denied: tuple[Path, ...],
        max_file_bytes: int,
    ) -> str | None:
        if not resolved.is_file():
            return "unsupported"
        if not is_within(resolved, root_dir):
            return "outside_root"
        if any(is_within(resolved, root) for root in denied):
            return "denied_root"
        if not any(is_within(resolved, root) for root in allowed):
            return "outside_root"
        if is_protected_path(resolved):
            return "protected"
        if resolved.suffix.lower() not in SUPPORTED_EXTENSIONS:
            return "unsupported"
        try:
            size = resolved.stat().st_size
        except OSError:
            return "error"
        if size > max_file_bytes:
            return "too_large"
        return None

    @staticmethod
    def _add_error(
        errors: list[dict[str, str]], path: Path, exc: BaseException
    ) -> None:
        if len(errors) >= MAX_ERRORS:
            return
        errors.append(
            {
                "path": path.as_posix()[:500],
                "error": (redact_secrets(str(exc)) or "")[:200],
            }
        )
