"""Interactive code terminal package (``greatsage code``).

The terminal is a presentation layer over the existing controlled delegation
system: it stores local session history, collects inline approvals through
the Phase 4 ApprovalBroker, and never calls an executor tool directly.
"""

from greatsage.code.terminal import CodeTerminal

__all__ = ["CodeTerminal"]
