"""Filesystem tools (spec §18-20): read/non-destructive by default.

There is intentionally NO delete tool in Phase 4 (spec §20); writes are
MEDIUM risk, honor the protected-file policy, and use atomic replacement.
All paths are canonicalized and root-checked by the security policy before
reaching these tools.
"""

from __future__ import annotations

import fnmatch
import os
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from greatsage.exceptions import ToolExecutionError
from greatsage.tools.models import BaseTool, ToolContext, ToolResult, ToolRisk
from greatsage.tools.pathsecurity import is_protected_path, is_within
from greatsage.tools.redaction import redact_secrets

MAX_LIST_ENTRIES = 5000
MAX_SEARCH_RESULTS = 200
MAX_SEARCH_FILES = 2000
MAX_SEARCH_FILE_BYTES = 262144
MAX_SEARCH_TOTAL_BYTES = 8 * 1024 * 1024
MAX_SEARCH_SECONDS = 10.0
MAX_RANGED_LINE_BYTES = 1024 * 1024
_SEARCH_SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        "site-packages",
        "dist",
        "build",
    }
)


def _iso(mtime: float | None) -> str | None:
    if mtime is None:
        return None
    return datetime.fromtimestamp(mtime, tz=UTC).isoformat()


_EXTENDED_PREFIX = "\\\\?\\"
_EXTENDED_UNC_PREFIX = "\\\\?\\UNC\\"
_NT_PREFIX = "\\??\\"


def _display_link_target(raw: str) -> str:
    """Strip Windows extended-length / NT prefixes from a readlink target.

    Link targets created through the Win32 API are commonly stored as
    ``\\\\?\\C:\\path`` (or ``\\??\\C:\\path``); reporting that raw form is
    both unreadable and unequal to the path the user supplied.
    """
    if raw.startswith(_EXTENDED_UNC_PREFIX):
        return "\\\\" + raw[len(_EXTENDED_UNC_PREFIX) :]
    if raw.startswith(_EXTENDED_PREFIX):
        return raw[len(_EXTENDED_PREFIX) :]
    if raw.startswith(_NT_PREFIX):
        return raw[len(_NT_PREFIX) :]
    return raw


def _resolve(arguments: dict[str, Any], context: ToolContext) -> Path:
    raw = str(arguments["path"])
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = context.working_directory / candidate
    return candidate.resolve()


def _resolve_entry(arguments: dict[str, Any], context: ToolContext) -> Path:
    """Resolve the parent while keeping the final entry itself unresolved.

    ``Path.resolve()`` follows a symlink, which would make it impossible to
    report that the argument *is* a link. The security policy already resolves
    the raw argument before evaluating roots, so the target has been checked;
    this only preserves the link for reporting.
    """
    raw = str(arguments["path"])
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = context.working_directory / candidate
    if candidate.name in ("", ".", ".."):
        return candidate.resolve()
    return candidate.parent.resolve() / candidate.name


def _entry(path: Path, is_dir: bool) -> dict[str, Any]:
    return {
        "name": path.name,
        "path": str(path),
        "is_dir": is_dir,
        "size_bytes": None if is_dir else path.stat().st_size,
        "modified_at": _iso(path.stat().st_mtime),
    }


class FilesystemListTool(BaseTool):
    id = "filesystem.list"
    name = "List directory entries"
    description = "List files and directories inside a path (optionally recursive)."
    version = "1.0.0"
    risk_level = ToolRisk.SAFE
    capabilities = ("list", "read_metadata")
    PATH_ARGUMENTS = ("path",)
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "directory to list"},
            "recursive": {
                "type": "boolean",
                "description": "recurse into subdirectories (default false)",
            },
        },
        "required": ["path"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "entries": {"type": "array"},
        },
        "required": ["path", "entries"],
    }

    def execute(
        self, arguments: dict[str, Any], context: ToolContext
    ) -> ToolResult:
        path = _resolve(arguments, context)
        if not path.exists():
            raise ToolExecutionError(f"path does not exist: {path}")
        if not path.is_dir():
            raise ToolExecutionError(f"path is not a directory: {path}")
        recursive = bool(arguments.get("recursive", False))
        entries: list[dict[str, Any]] = []
        if recursive:
            for root, dirs, files in os.walk(path):
                dirs.sort()
                for name in sorted(files):
                    entries.append(_entry(Path(root) / name, False))
                    if len(entries) >= MAX_LIST_ENTRIES:
                        break
                if len(entries) >= MAX_LIST_ENTRIES:
                    break
        else:
            with os.scandir(path) as scanner:
                for item in sorted(scanner, key=lambda entry: entry.name):
                    entries.append(_entry(Path(item.path), item.is_dir()))
                    if len(entries) >= MAX_LIST_ENTRIES:
                        break
        metadata: dict[str, Any] = {}
        if len(entries) >= MAX_LIST_ENTRIES:
            metadata["truncated"] = True
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output={"path": str(path), "entries": entries},
            metadata=metadata,
        )


class FilesystemStatTool(BaseTool):
    id = "filesystem.stat"
    name = "File metadata"
    description = (
        "Report existence and metadata for a file or directory, including "
        "symlink target information."
    )
    version = "1.1.0"
    risk_level = ToolRisk.SAFE
    capabilities = ("read_metadata",)
    PATH_ARGUMENTS = ("path",)
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "file or directory to stat"},
        },
        "required": ["path"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "exists": {"type": "boolean"},
            "is_symlink": {"type": "boolean"},
            "link_target": {"type": "string"},
            "target_exists": {"type": "boolean"},
        },
        "required": ["path", "exists"],
    }

    def execute(
        self, arguments: dict[str, Any], context: ToolContext
    ) -> ToolResult:
        path = _resolve_entry(arguments, context)
        is_symlink = path.is_symlink()
        link_target: str | None = None
        target_exists: bool | None = None
        if is_symlink:
            try:
                link_target = _display_link_target(os.readlink(path))
            except OSError:
                link_target = None
            if link_target is not None:
                target = Path(link_target)
                if not target.is_absolute():
                    target = path.parent / target
                target_exists = target.exists()
        if not path.exists():
            return ToolResult(
                request_id="",
                tool_id=self.id,
                success=True,
                output={
                    "path": str(path),
                    "exists": False,
                    "is_dir": False,
                    "is_file": False,
                    "is_symlink": is_symlink,
                    "link_target": link_target,
                    "target_exists": target_exists,
                    "size_bytes": None,
                    "modified_at": None,
                },
            )
        stat = path.stat()
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output={
                "path": str(path),
                "exists": True,
                "is_dir": path.is_dir(),
                "is_file": path.is_file(),
                "is_symlink": is_symlink,
                "link_target": link_target,
                "target_exists": target_exists,
                "size_bytes": stat.st_size if path.is_file() else None,
                "modified_at": _iso(stat.st_mtime),
                "created_at": _iso(getattr(stat, "st_ctime", None)),
            },
        )


class FilesystemReadTool(BaseTool):
    id = "filesystem.read"
    name = "Read a text file"
    description = (
        "Read a text file, bounded by the configured output limit; optional "
        "start_line/end_line select a 1-based line range."
    )
    version = "1.1.0"
    risk_level = ToolRisk.LOW
    capabilities = ("read",)
    PATH_ARGUMENTS = ("path",)
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "file to read"},
            "max_bytes": {
                "type": "integer",
                "description": "optional read cap (defaults to the tool limit)",
            },
            "start_line": {
                "type": "integer",
                "description": "optional first line to return (1-based, default 1)",
            },
            "end_line": {
                "type": "integer",
                "description": "optional last line to return (inclusive)",
            },
        },
        "required": ["path"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
            "bytes_read": {"type": "integer"},
            "truncated": {"type": "boolean"},
            "line_start": {"type": "integer"},
            "line_end": {"type": "integer"},
        },
        "required": ["path", "content", "bytes_read", "truncated"],
    }

    def execute(
        self, arguments: dict[str, Any], context: ToolContext
    ) -> ToolResult:
        path = _resolve(arguments, context)
        if not path.exists():
            raise ToolExecutionError(f"path does not exist: {path}")
        if not path.is_file():
            raise ToolExecutionError(f"path is not a file: {path}")
        requested = arguments.get("max_bytes")
        if requested is None:
            limit = context.max_output_bytes
        else:
            try:
                requested_int = int(requested)
            except (TypeError, ValueError) as exc:
                raise ToolExecutionError("max_bytes must be a positive integer") from exc
            if requested_int <= 0:
                raise ToolExecutionError("max_bytes must be a positive integer")
            limit = min(requested_int, context.max_output_bytes)
        # Never let a bad context value turn read() into "read everything":
        # negative sizes are unbounded in Python's file API.
        limit = max(1, limit)

        start_line = arguments.get("start_line", 1)
        if (
            isinstance(start_line, bool)
            or not isinstance(start_line, int)
            or start_line < 1
        ):
            raise ToolExecutionError("start_line must be an integer >= 1")
        end_line = arguments.get("end_line")
        if end_line is not None:
            if isinstance(end_line, bool) or not isinstance(end_line, int):
                raise ToolExecutionError("end_line must be an integer")
            if end_line < start_line:
                raise ToolExecutionError("end_line must be >= start_line")

        if start_line == 1 and end_line is None:
            with path.open("rb") as handle:
                data = handle.read(limit + 1)
            if b"\x00" in data[:4096]:
                raise ToolExecutionError(f"refusing to read binary file: {path}")
            truncated = len(data) > limit
            content = data[:limit].decode("utf-8", errors="replace")
            return ToolResult(
                request_id="",
                tool_id=self.id,
                success=True,
                output={
                    "path": str(path),
                    "content": content,
                    "bytes_read": len(data[:limit]),
                    "truncated": truncated,
                },
            )

        selected: list[str] = []
        bytes_read = 0
        line_end = start_line - 1
        truncated = False
        with path.open("rb") as handle:
            probe = handle.read(4096)
            if b"\x00" in probe:
                raise ToolExecutionError(f"refusing to read binary file: {path}")
            handle.seek(0)
            line_number = 0
            while True:
                raw_line = handle.readline(MAX_RANGED_LINE_BYTES + 1)
                if not raw_line:
                    break
                line_number += 1
                if len(raw_line) > MAX_RANGED_LINE_BYTES and not raw_line.endswith(b"\n"):
                    truncated = True
                    break
                if line_number < start_line:
                    continue
                if end_line is not None and line_number > end_line:
                    break
                if bytes_read + len(raw_line) > limit:
                    truncated = True
                    break
                selected.append(raw_line.decode("utf-8", errors="replace"))
                bytes_read += len(raw_line)
                line_end = line_number
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output={
                "path": str(path),
                "content": "".join(selected),
                "bytes_read": bytes_read,
                "truncated": truncated,
                "line_start": start_line,
                "line_end": line_end,
            },
        )


class FilesystemSearchTool(BaseTool):
    """Bounded literal/regex search over text files under one path."""

    id = "filesystem.search"
    name = "Search file contents"
    description = (
        "Search text files under a path for a literal or regex query "
        "(bounded; optional file-name glob; skips hidden, binary, and "
        "protected files)."
    )
    version = "1.1.0"
    risk_level = ToolRisk.LOW
    capabilities = ("read", "search")
    PATH_ARGUMENTS = ("path",)
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "file or directory to search"},
            "query": {"type": "string", "description": "literal text or regex"},
            "mode": {"type": "string", "description": "literal (default) or regex"},
            "case_sensitive": {"type": "boolean"},
            "max_results": {"type": "integer"},
            "max_files": {"type": "integer"},
            "path_glob": {
                "type": "string",
                "description": "optional file-name glob filter, e.g. '*.py'",
            },
        },
        "required": ["path", "query"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "query": {"type": "string"},
            "path_glob": {"type": "string"},
            "matches": {"type": "array"},
            "files_scanned": {"type": "integer"},
            "truncated": {"type": "boolean"},
        },
        "required": ["path", "query", "matches", "files_scanned", "truncated"],
    }

    def execute(
        self, arguments: dict[str, Any], context: ToolContext
    ) -> ToolResult:
        path = _resolve(arguments, context)
        if not path.exists():
            raise ToolExecutionError(f"path does not exist: {path}")
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ToolExecutionError("query must be a non-empty string")
        query = query.strip()
        if len(query) > 500:
            raise ToolExecutionError("query is capped at 500 characters")
        mode = str(arguments.get("mode", "literal")).strip().lower()
        if mode not in ("literal", "regex"):
            raise ToolExecutionError("mode must be literal or regex")
        case_sensitive = arguments.get("case_sensitive", False)
        if not isinstance(case_sensitive, bool):
            raise ToolExecutionError("case_sensitive must be a boolean")
        max_results = arguments.get("max_results", 50)
        if (
            isinstance(max_results, bool)
            or not isinstance(max_results, int)
            or not 1 <= max_results <= MAX_SEARCH_RESULTS
        ):
            raise ToolExecutionError(
                f"max_results must be an integer in 1..{MAX_SEARCH_RESULTS}"
            )
        max_files = arguments.get("max_files", 500)
        if (
            isinstance(max_files, bool)
            or not isinstance(max_files, int)
            or not 1 <= max_files <= MAX_SEARCH_FILES
        ):
            raise ToolExecutionError(
                f"max_files must be an integer in 1..{MAX_SEARCH_FILES}"
            )
        raw_glob = arguments.get("path_glob")
        path_glob: str | None = None
        if raw_glob is not None:
            if not isinstance(raw_glob, str) or not raw_glob.strip():
                raise ToolExecutionError("path_glob must be a non-empty string")
            path_glob = raw_glob.strip()
            if len(path_glob) > 200:
                raise ToolExecutionError("path_glob is capped at 200 characters")

        def matches_glob(name: str) -> bool:
            return path_glob is None or fnmatch.fnmatch(name, path_glob)

        pattern: re.Pattern[str] | None = None
        if mode == "regex":
            try:
                pattern = re.compile(
                    query, 0 if case_sensitive else re.IGNORECASE
                )
            except re.error as exc:
                raise ToolExecutionError(f"invalid regex: {exc}") from exc
        needle = query if case_sensitive else query.casefold()

        root = path.resolve()
        candidates: list[Path] = []
        truncated = False
        if path.is_file():
            if matches_glob(path.name):
                candidates.append(path)
        else:
            for current, dirs, files in os.walk(path, followlinks=False):
                dirs[:] = sorted(
                    name
                    for name in dirs
                    if not name.startswith(".") and name not in _SEARCH_SKIP_DIRS
                )
                for name in sorted(files):
                    if name.startswith(".") or not matches_glob(name):
                        continue
                    candidates.append(Path(current) / name)
                    if len(candidates) >= max_files:
                        truncated = True
                        break
                if len(candidates) >= max_files:
                    break

        matches: list[dict[str, Any]] = []
        files_scanned = 0
        bytes_scanned = 0
        deadline = time.monotonic() + MAX_SEARCH_SECONDS
        for candidate in candidates:
            if len(matches) >= max_results or time.monotonic() > deadline:
                truncated = True
                break
            try:
                resolved = candidate.resolve()
                if not is_within(resolved, root):
                    continue
                if is_protected_path(resolved) or not resolved.is_file():
                    continue
                size = resolved.stat().st_size
                if size > MAX_SEARCH_FILE_BYTES:
                    continue
                if bytes_scanned + size > MAX_SEARCH_TOTAL_BYTES:
                    truncated = True
                    break
                data = resolved.read_bytes()
            except OSError:
                continue
            files_scanned += 1
            bytes_scanned += len(data)
            if b"\x00" in data[:4096]:
                continue
            text = data.decode("utf-8", errors="replace")
            for line_number, line in enumerate(text.splitlines(), 1):
                if pattern is not None:
                    hit = pattern.search(line) is not None
                else:
                    hit = needle in (line if case_sensitive else line.casefold())
                if not hit:
                    continue
                matches.append(
                    {
                        "path": str(resolved),
                        "line": line_number,
                        "text": (redact_secrets(line.strip()) or "")[:300],
                    }
                )
                if len(matches) >= max_results:
                    truncated = True
                    break
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output={
                "path": str(root),
                "query": query,
                "path_glob": path_glob,
                "matches": matches,
                "files_scanned": files_scanned,
                "truncated": truncated,
            },
            metadata={
                "truncated": truncated,
                "files_scanned": files_scanned,
                "bytes_scanned": bytes_scanned,
                "path_glob": path_glob,
            },
        )


class FilesystemMkdirTool(BaseTool):
    id = "filesystem.mkdir"
    name = "Create a directory"
    description = "Create a directory tree (idempotent; never removes anything)."
    version = "1.0.0"
    risk_level = ToolRisk.LOW
    capabilities = ("write",)
    PATH_ARGUMENTS = ("path",)
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "directory to create"},
            "parents": {
                "type": "boolean",
                "description": "create missing parents (default false)",
            },
        },
        "required": ["path"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "created": {"type": "boolean"},
        },
        "required": ["path", "created"],
    }

    def execute(
        self, arguments: dict[str, Any], context: ToolContext
    ) -> ToolResult:
        path = _resolve(arguments, context)
        if path.exists():
            if path.is_dir():
                return ToolResult(
                    request_id="",
                    tool_id=self.id,
                    success=True,
                    output={"path": str(path), "created": False},
                )
            raise ToolExecutionError(f"path exists and is not a directory: {path}")
        parents = bool(arguments.get("parents", False))
        try:
            path.mkdir(parents=parents)
        except OSError as exc:
            raise ToolExecutionError(f"could not create directory {path}: {exc}") from exc
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output={"path": str(path), "created": True},
        )


class FilesystemWriteTool(BaseTool):
    id = "filesystem.write"
    name = "Write a text file"
    description = "Write a text file (atomic replace by default; content capped)."
    version = "1.0.0"
    risk_level = ToolRisk.MEDIUM
    capabilities = ("write",)
    PATH_ARGUMENTS = ("path",)
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "file to write"},
            "content": {"type": "string", "description": "file content"},
            "atomic": {
                "type": "boolean",
                "description": "write to a temp file and replace (default true)",
            },
        },
        "required": ["path", "content"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "bytes_written": {"type": "integer"},
            "existed_before": {"type": "boolean"},
        },
        "required": ["path", "bytes_written", "existed_before"],
    }

    def execute(
        self, arguments: dict[str, Any], context: ToolContext
    ) -> ToolResult:
        path = _resolve(arguments, context)
        content = str(arguments["content"])
        encoded = content.encode("utf-8")
        if len(encoded) > context.max_output_bytes:
            raise ToolExecutionError(
                f"content exceeds the {context.max_output_bytes}-byte tool limit "
                f"({len(encoded)} bytes)"
            )
        parent = path.parent
        if not parent.exists():
            raise ToolExecutionError(f"parent directory does not exist: {parent}")
        existed_before = path.exists()
        atomic = bool(arguments.get("atomic", True))
        import tempfile

        try:
            if atomic:
                with tempfile.NamedTemporaryFile(
                    dir=str(parent), prefix=".sage-write-", delete=False
                ) as handle:
                    handle.write(encoded)
                    temp_path = Path(handle.name)
                os.replace(temp_path, path)
            else:
                with path.open("wb") as handle:
                    handle.write(encoded)
        except OSError as exc:
            raise ToolExecutionError(f"could not write {path}: {exc}") from exc
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output={
                "path": str(path),
                "bytes_written": len(encoded),
                "existed_before": existed_before,
            },
        )
