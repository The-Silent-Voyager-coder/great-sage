"""Interactive code terminal package (``greatsage code``).

The terminal is a presentation layer over the existing controlled delegation
system: it stores local session history, collects one-shot approvals through
the Phase 4 ApprovalBroker, and never calls an executor tool directly. The
full-screen Textual app (``app.py``/``widgets.py``) and the line-oriented
fallback share ``CodeTerminal`` and the same security pipeline.
"""

from greatsage.code.terminal import CodeTerminal

__all__ = ["CodeTerminal"]
