"""CLI console hardening: model text must never crash the report."""

from __future__ import annotations

import io
import sys

import greatsage.cli as cli_module


def test_harden_console_replaces_unencodable_characters(monkeypatch) -> None:
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", stream)

    cli_module._harden_console()
    print("files\u202fmodified")  # narrow no-break space, not in cp1252
    stream.flush()

    assert stream.errors == "replace"
    assert raw.getvalue().strip() == b"files?modified"


def test_harden_console_tolerates_plain_streams(monkeypatch) -> None:
    class NoReconfigure:
        def write(self, text: str) -> int:  # pragma: no cover - never used
            return len(text)

    monkeypatch.setattr(sys, "stdout", NoReconfigure())
    cli_module._harden_console()  # must not raise
