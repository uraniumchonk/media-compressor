"""Runs a resolved ffmpeg argv with forceful cancellation.

The runner owns exactly one concern: execute ``argv`` (``argv[0]`` must
already be the resolved ffmpeg executable path), kill it the moment
``cancel_event`` is set, and translate the outcome into the typed error
family. All decisions live in :mod:`mc.plans`.
"""
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

from .errors import CancelledError, ToolNotFound, TranscodeError

# How often (seconds) the run loop polls the ffmpeg process / cancel event.
_POLL_INTERVAL = 0.1


def run_ffmpeg(argv: list[str], *,
               cancel_event: threading.Event | None = None,
               poll_interval: float = _POLL_INTERVAL) -> None:
    """Execute ``argv`` and wait for ffmpeg to finish.

    The process is polled in a loop instead of using the blocking
    ``subprocess.run``: when ``cancel_event`` is set, ffmpeg is killed
    immediately (forceful cancel) and :class:`CancelledError` is raised,
    so a stuck file can no longer block the pipeline.

    stderr is captured as bytes and decoded with ``errors="replace"`` —
    ffmpeg emits UTF-8, but on Traditional-Chinese Windows the locale
    codec is cp950 and a text-mode pipe would raise UnicodeDecodeError,
    killing the stderr reader thread and deadlocking the pipe (no output
    file). A background drain thread keeps a full pipe buffer from
    stalling the encoder while we poll.

    Raises :class:`CancelledError` when cancelled, :class:`TranscodeError`
    (with the last 500 chars of stderr) when ffmpeg exits non-zero, and
    :class:`ToolNotFound` when the executable does not exist.
    """
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE)
    except FileNotFoundError:
        raise ToolNotFound(f"ffmpeg executable not found: {argv[0]}") from None
    except OSError as exc:
        raise TranscodeError(f"ffmpeg could not start: {exc}") from exc

    # Drain stderr in a background thread (like subprocess.run does) so a
    # full pipe buffer can never deadlock the encoder while we poll.
    box: dict = {}

    def _drain() -> None:
        box["stderr"] = proc.communicate()[1]

    drain = threading.Thread(target=_drain, daemon=True)
    drain.start()
    killed = False
    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                proc.kill()
                killed = True
                break
            time.sleep(poll_interval)
        proc.wait()
    finally:
        drain.join(timeout=5)

    stderr = (box.get("stderr") or b"").decode("utf-8", errors="replace")
    if killed:
        raise CancelledError(f"ffmpeg cancelled for {Path(argv[-1]).name}")
    if proc.returncode != 0:
        raise TranscodeError(f"ffmpeg failed: {stderr[-500:]}")
