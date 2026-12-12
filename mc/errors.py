"""Exception taxonomy for Media Compressor v2.

Every error the engine raises derives from :class:`McError` so callers can
separate "the tool told us no" (``TranscodeError``, ``ProbeError``) from
"user asked for something impossible" (``PlanError``, ``ImageFormatError``)
from "the run was interrupted" (``CancelledError``). Built-in exceptions
(``FileExistsError``, ``ValueError``) are still used where the standard
library semantics are the point (atomic-replace safety).
"""
from __future__ import annotations


class McError(Exception):
    """Base class for all Media Compressor errors."""


class ToolNotFound(McError):
    """ffmpeg or ffprobe is not available on PATH."""


class ProbeError(McError):
    """ffprobe failed, timed out, or returned unreadable output."""


class TranscodeError(McError):
    """ffmpeg exited non-zero; the message carries the stderr tail."""


class CancelledError(McError):
    """The run was cancelled and the in-flight process was killed.

    Distinct from a generic failure: the file on disk is untouched and the
    item is counted as "cancelled", not "failed".
    """


class PlanError(McError, ValueError):
    """Unsupported codec/container/mode combination, or an invalid plan."""


class ImageFormatError(McError, ValueError):
    """The image output cannot preserve the source (frames, pages, alpha)."""
