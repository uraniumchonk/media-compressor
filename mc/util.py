"""Small shared helpers (single source of truth; v1 had four copies)."""
from __future__ import annotations


def fmt_size(nbytes: int) -> str:
    """Format a byte count as a human-readable string."""
    if nbytes < 1024:
        return f"{nbytes} B"
    if nbytes < 1024 ** 2:
        return f"{nbytes / 1024:.1f} KB"
    if nbytes < 1024 ** 3:
        return f"{nbytes / 1024 ** 2:.1f} MB"
    return f"{nbytes / 1024 ** 3:.2f} GB"


def pct_delta(orig: int, new: int) -> str:
    """Signed percentage change from ``orig`` to ``new`` (test-levels log)."""
    if not orig:
        return "+0.0%"
    pct = (new - orig) / orig * 100
    sign = "+" if pct > 0 else ""
    return f"{sign}{pct:.1f}%"


def sanitize_label(label: str) -> str:
    """Filesystem-safe label for generated file names (Test levels)."""
    return label.replace(" ", "_").replace("(", "").replace(")", "")
