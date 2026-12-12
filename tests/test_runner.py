"""runner: real subprocess execution, forceful cancel, typed errors."""
from __future__ import annotations

import sys
import threading
import time

import pytest

from mc.errors import CancelledError, ToolNotFound, TranscodeError
from mc.ffmpeg_runner import run_ffmpeg

PY = sys.executable


def test_success_runs_to_completion():
    run_ffmpeg([PY, "-c", "pass"], poll_interval=0.01)   # must not raise


def test_nonzero_exit_raises_transcode_error_with_stderr_tail():
    with pytest.raises(TranscodeError) as ei:
        run_ffmpeg([PY, "-c",
                    "import sys; sys.stderr.write('boom' * 200); sys.exit(3)"],
                   poll_interval=0.01)
    assert "boom" in str(ei.value)
    assert len(str(ei.value)) < 700          # stderr tail capped ~500 chars


def test_large_stderr_does_not_deadlock():
    # 2 MB of stderr far exceeds the pipe buffer; the drain thread must
    # keep the process alive until it exits 0.
    run_ffmpeg([PY, "-c",
                "import sys; sys.stderr.write('x' * (2 * 1024 * 1024))"],
               poll_interval=0.01)


def test_cancel_kills_promptly(tmp_path):
    event = threading.Event()
    threading.Timer(0.3, event.set).start()
    start = time.monotonic()
    with pytest.raises(CancelledError):
        run_ffmpeg([PY, "-c", "import time; time.sleep(60)"],
                   cancel_event=event, poll_interval=0.02)
    assert time.monotonic() - start < 5      # killed, not waited out


def test_missing_executable_raises_tool_not_found():
    with pytest.raises(ToolNotFound):
        run_ffmpeg(["/nonexistent/ffmpeg-x9", "-i", "x"], poll_interval=0.01)
