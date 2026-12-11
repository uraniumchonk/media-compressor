"""Any-to-any conversion matrix: every source container x target container.

Video: 3 source containers (mp4/mov/mkv) x 3 target containers = 9 combos.
Image: 2 source formats (png/jpg) x 2 output formats (png/jpg) = 4 combos.

Each combo runs the real pipeline (ffmpeg / Pillow) with real dummy files
and asserts the output exists, is a valid media file, the old name is gone
when the name changed, and no _tmp files are left behind.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from src.ffmpeg_util import probe
from src.models import FileItem, Settings
from src.pipeline import run_pipeline
from src.scanner import scan_folder
from tests.test_replace_scenarios import (
    assert_no_tmp_leftovers,
    assert_valid_image,
    assert_valid_video,
    make_image,
    make_video,
)

SRC_CONTAINERS = ["mp4", "mov", "mkv"]
DST_CONTAINERS = ["mp4", "mov", "mkv"]


@pytest.fixture(scope="module")
def source_videos(tmp_path_factory) -> dict[str, Path]:
    """Generate one real dummy video per source container (once per module)."""
    d = tmp_path_factory.mktemp("sources")
    vids: dict[str, Path] = {}
    for ext in SRC_CONTAINERS:
        p = d / f"src.{ext}"
        make_video(p)
        vids[ext] = p
    return vids


@pytest.mark.parametrize("src_ext,dst_ext",
                         [(s, d) for s in SRC_CONTAINERS for d in DST_CONTAINERS])
def test_video_any_to_any(tmp_path, source_videos, src_ext, dst_ext):
    src = tmp_path / f"clip.{src_ext}"
    shutil.copyfile(source_videos[src_ext], src)
    items = [FileItem(path=src, kind="video", size=src.stat().st_size)]
    s = Settings(
        video_codec="libx264", container=dst_ext, quality="balanced",
        mode="crf", skip_larger=False, backup=False,
        video_workers=1, image_workers=1,
    )
    result = run_pipeline(items, s, progress_cb=lambda a, b: None,
                          log_cb=lambda m: None)

    assert result["success"] == 1 and result["failed"] == 0, \
        f"{src_ext}->{dst_ext} failed: {result}"
    final = tmp_path / f"clip.{dst_ext}"
    assert final.exists(), f"{src_ext}->{dst_ext}: output file missing"
    assert_valid_video(final)
    if src_ext != dst_ext:
        assert not src.exists(), f"{src_ext}->{dst_ext}: old name still there"
    assert items[0].path == final
    assert_no_tmp_leftovers(tmp_path)


@pytest.mark.parametrize("suffix,container,audio_codec",
                         [(".MTS", "keep", "ac3"), (".M2TS", "mp4", "aac")])
def test_avchd_with_bluray_pcm(tmp_path, suffix, container, audio_codec):
    src = tmp_path / f"clip{suffix}"
    subprocess.run([
        "ffmpeg", "-v", "error",
        "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=50",
        "-f", "lavfi", "-i", "sine=sample_rate=48000",
        "-t", "1", "-vf", "tinterlace=interleave_top", "-c:v", "libx264",
        "-flags:v", "+ilme+ildct", "-c:a", "pcm_bluray",
        "-mpegts_m2ts_mode", "1", str(src),
    ], check=True)
    source_info = probe(src)
    assert source_info["audio_codec"] == "pcm_bluray"
    assert source_info["interlaced"] is True
    items = scan_folder(tmp_path)
    assert len(items) == 1 and items[0].kind == "video"

    settings = Settings(video_codec="libx264", container=container,
                        skip_larger=False, max_height=180)
    logs = []
    result = run_pipeline(items, settings, progress_cb=lambda *_: None,
                          log_cb=logs.append)

    assert result["success"] == 1, logs
    output = src if container == "keep" else src.with_suffix(".mp4")
    assert items[0].path == output
    output_info = probe(output)
    assert output_info["audio_codec"] == audio_codec
    assert output_info["interlaced"] is False
    assert any("Deinterlacing:" in line for line in logs)
    assert_no_tmp_leftovers(tmp_path)


@pytest.mark.parametrize("has_existing_mp4", [False, True])
def test_webm_h264_fallback(tmp_path, has_existing_mp4):
    src = tmp_path / "clip.webm"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi",
        "-i", "testsrc2=size=160x120:rate=15:duration=1",
        "-c:v", "libvpx-vp9", str(src),
    ], check=True)
    destination = tmp_path / "clip.mp4"
    if has_existing_mp4:
        destination.write_bytes(b"existing video")
    items = scan_folder(tmp_path)
    items = [item for item in items if item.path == src]
    settings = Settings(video_codec="libx264", container="keep", skip_larger=False)
    logs = []
    result = run_pipeline(items, settings, progress_cb=lambda *_: None, log_cb=logs.append)
    assert any("using MP4" in msg for msg in logs)
    if has_existing_mp4:
        assert result["failed"] == 1
        assert src.is_file() and destination.read_bytes() == b"existing video"
    else:
        assert result["success"] == 1
        assert probe(destination)["video_codec"] == "h264"
    assert_no_tmp_leftovers(tmp_path)


@pytest.mark.parametrize("subtitle_codec,expected_extension,expected_codec",
                         [("srt", ".mp4", "mov_text"), ("ass", ".mkv", "ass")])
def test_video_preserves_embedded_subtitles(tmp_path, subtitle_codec, expected_extension,
                                           expected_codec):
    captions = tmp_path / "captions.srt"
    captions.write_text("1\n00:00:00,100 --> 00:00:00,900\nCaption\n", encoding="utf-8")
    src = tmp_path / "clip.mkv"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi",
        "-i", "testsrc2=size=160x120:rate=15:duration=1", "-i", str(captions),
        "-c:v", "libx264", "-c:s", subtitle_codec, str(src),
    ], check=True)
    items = scan_folder(tmp_path)
    items = [item for item in items if item.kind == "video"]
    logs = []
    result = run_pipeline(items, Settings(video_codec="libx264", container="mp4",
                                          skip_larger=False),
                          progress_cb=lambda *_: None, log_cb=logs.append)
    assert result["success"] == 1, logs
    output = items[0].path
    assert output.suffix == expected_extension
    assert probe(output)["subtitle_codecs"] == (expected_codec,)
    extracted = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(output), "-map", "0:s:0", "-f", "srt", "-"
    ])
    assert b"Caption" in extracted
    assert_no_tmp_leftovers(tmp_path)


@pytest.mark.parametrize("src_fmt,dst_out",
                         [("png", "png"), ("png", "jpg"),
                          ("jpg", "png"), ("jpg", "jpg")])
def test_image_any_to_any(tmp_path, src_fmt, dst_out):
    src = tmp_path / f"photo.{src_fmt}"
    make_image(src, "PNG" if src_fmt == "png" else "JPEG")
    items = [FileItem(path=src, kind="image", size=src.stat().st_size)]
    s = Settings(
        image_out=dst_out, image_quality=90, skip_larger=False, backup=False,
        video_workers=1, image_workers=1,
    )
    result = run_pipeline(items, s, progress_cb=lambda a, b: None,
                          log_cb=lambda m: None)

    assert result["success"] == 1 and result["failed"] == 0, \
        f"png/jpg {src_fmt}->{dst_out} failed: {result}"
    final = tmp_path / f"photo.{dst_out}"
    assert final.exists(), f"{src_fmt}->{dst_out}: output file missing"
    assert_valid_image(final, "PNG" if dst_out == "png" else "JPEG")
    if src_fmt != dst_out:
        assert not src.exists(), f"{src_fmt}->{dst_out}: old name still there"
    assert items[0].path == final
    assert_no_tmp_leftovers(tmp_path)
