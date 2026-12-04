"""Shared building blocks for every IdeaGate module.

Each module is its own container, but all of them exchange the same JSON
records (guide Section 2). The schemas live here once, so a field renamed in
one service fails type checks and tests everywhere instead of drifting.
"""

__version__ = "1.0.0"
