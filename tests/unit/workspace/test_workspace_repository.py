"""Workspace SQLite repository: persistence and cross-thread control-plane reads."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from greatsage.workspace.models import ProjectType, WorkspaceInfo
from greatsage.workspace.sqlite_repository import SqliteWorkspaceRepository


def test_workspace_reads_from_another_thread(tmp_path: Path) -> None:
    repository = SqliteWorkspaceRepository(tmp_path / "workspace.db")
    repository.initialize()
    try:
        info = WorkspaceInfo(
            root=(tmp_path / "demo").resolve(),
            name="demo",
            project_type=ProjectType.PYTHON,
        )
        repository.save(info)

        # The control plane reads HUD sections from HTTP handler threads while
        # the runtime initialized the repository on its own thread.
        with ThreadPoolExecutor(max_workers=1) as pool:
            listed = pool.submit(repository.list).result()
            fetched = pool.submit(repository.get, info.id).result()
            health = pool.submit(repository.health).result()

        assert [item.id for item in listed] == [info.id]
        assert fetched is not None and fetched.id == info.id
        assert health.accessible is True
    finally:
        repository.close()
