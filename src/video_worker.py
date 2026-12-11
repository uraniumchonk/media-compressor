"""Video transcoding worker wrapping the ffmpeg subprocess."""
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

from src.cancel import CancelledError
from src.ffmpeg_util import build_video_cmd

# How often (seconds) the run loop polls the ffmpeg process / cancel event.
_POLL_INTERVAL = 0.1


def compress_video(
    src: Path,
    dst: Path,
    ffmpeg_path: str,
    codec: str,
    container: str,
    crf: int,
    audio_codec: str | None,
    mode: str = "crf",
    target_bitrate_k: int | None = None,
    preset: str = "medium",
    audio_bitrate: int = 192,
    max_height: int = 0,
    cancel_event: threading.Event | None = None,
    deinterlace: bool = False,
    subtitles: tuple[str, ...] = (),
) -> None:
    """Transcode ``src`` to ``dst`` using ffmpeg.

    Builds the command via :func:`src.ffmpeg_util.build_video_cmd`, swaps the
    leading ``ffmpeg`` token for ``ffmpeg_path``, and runs it.

    The process is polled in a loop instead of using the blocking
    ``subprocess.run``: when ``cancel_event`` is set, ffmpeg is killed
    immediately (forceful cancel) and :class:`CancelledError` is raised, so
    a stuck file can no longer block the pipeline.

    Raises :class:`CancelledError` when cancelled, ``RuntimeError`` with the
    tail of stderr when ffmpeg exits non-zero.
    """
    cmd = build_video_cmd(
        src, dst, codec, container, crf, audio_codec,
        mode=mode, target_bitrate_k=target_bitrate_k,
        preset=preset, audio_bitrate=audio_bitrate, max_height=max_height,
        deinterlace=deinterlace, subtitles=subtitles,
    )
    cmd[0] = ffmpeg_path
    # NOTE: stderr is captured as bytes and decoded with errors="replace" —
    # ffmpeg emits UTF-8, but on Traditional-Chinese Windows the locale codec
    # is cp950 and a text-mode pipe would raise UnicodeDecodeError, killing
    # the stderr reader thread and deadlocking the pipe (no output file).
    proc = subprocess.Popen(
        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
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
            time.sleep(_POLL_INTERVAL)
        proc.wait()
    finally:
        drain.join(timeout=5)
    stderr = (box.get("stderr") or b"").decode("utf-8", errors="replace")
    if killed:
        raise CancelledError(f"ffmpeg cancelled for {src.name}")
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {stderr[-500:]}")
