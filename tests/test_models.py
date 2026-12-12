"""Models: enum/constant parity with v1, Settings validation and I/O."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from mc.models import (
    AC3_VALID_BITRATES,
    AVCHD_CONTAINERS,
    DEFAULT_CRF,
    FINISHED_STATUSES,
    MP4_SUBTITLE_CODECS,
    PNG_LOSSY_COLORS,
    QUALITY_PRESETS,
    SUFFIX_TO_PIL_FORMAT,
    SUPPORTED_AUDIO,
    SUBTITLE_CONTAINER_SUPPORT,
    VIDEO_EXTS,
    IMAGE_EXTS,
    X264_PRESETS,
    Container,
    ImageOutput,
    ItemStatus,
    MediaInfo,
    MediaItem,
    MediaKind,
    QualityPreset,
    RateMode,
    RunResult,
    Settings,
    VideoCodec,
)


# -- enums: values are the v1 magic strings ----------------------------------

def test_enum_values_match_v1_strings():
    assert VideoCodec.H264_NVENC == "h264_nvenc"
    assert VideoCodec.HEVC_NVENC == "hevc_nvenc"
    assert VideoCodec.AV1_NVENC == "av1_nvenc"
    assert VideoCodec.LIBX264 == "libx264"
    assert VideoCodec.LIBX265 == "libx265"
    assert VideoCodec.LIBSVTAV1 == "libsvtav1"
    assert Container.KEEP == "keep" and Container.MKV == "mkv"
    assert QualityPreset.BALANCED == "balanced"
    assert RateMode.PERCENT == "percent"
    assert ImageOutput.WEBP == "webp"
    assert MediaKind.VIDEO == "video" and MediaKind.IMAGE == "image"
    assert ItemStatus.PROCESSING == "processing"


def test_enum_stringifies_to_value():
    assert str(VideoCodec.H264_NVENC) == "h264_nvenc"
    assert f"{ItemStatus.DONE}" == "done"
    assert "%s" % Container.MP4 == "mp4"


def test_codec_properties():
    assert VideoCodec.H264_NVENC.family == "h264"
    assert VideoCodec.HEVC_NVENC.family == "hevc"
    assert VideoCodec.AV1_NVENC.family == "av1"
    assert VideoCodec.LIBX264.family == "libx264"
    assert VideoCodec.H264_NVENC.is_nvenc
    assert not VideoCodec.LIBX264.is_nvenc


def test_finished_statuses():
    assert FINISHED_STATUSES == {ItemStatus.DONE, ItemStatus.FAILED,
                                 ItemStatus.SKIPPED, ItemStatus.CANCELLED}


# -- constant tables: parity --------------------------------------------------

def test_quality_preset_tables():
    assert QUALITY_PRESETS[QualityPreset.HIGH] == {"h264": 18, "hevc": 20, "av1": 25}
    assert QUALITY_PRESETS[QualityPreset.BALANCED] == {"h264": 23, "hevc": 24, "av1": 30}
    assert QUALITY_PRESETS[QualityPreset.SMALLEST] == {"h264": 28, "hevc": 28, "av1": 35}
    assert DEFAULT_CRF == {"libx264": 23, "libx265": 24, "libsvtav1": 30}


def test_extension_sets_parity():
    for ext in (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv",
                ".wmv", ".mpg", ".mpeg", ".ts", ".m2ts", ".mts", ".3gp"):
        assert ext in VIDEO_EXTS
    for ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff",
                ".gif", ".avif", ".heic", ".heif"):
        assert ext in IMAGE_EXTS


def test_audio_and_subtitle_support_tables():
    assert SUPPORTED_AUDIO["mp4"] == {"aac", "ac3", "mp3", "alac"}
    assert "opus" not in SUPPORTED_AUDIO["mp4"]
    assert {"aac", "opus", "vorbis", "flac"} <= SUPPORTED_AUDIO["mkv"]
    assert SUPPORTED_AUDIO["m2ts"] == {"ac3"}
    assert MP4_SUBTITLE_CODECS == {"mov_text", "subrip", "text"}
    assert SUBTITLE_CONTAINER_SUPPORT["webm"] == {"webvtt"}
    assert SUBTITLE_CONTAINER_SUPPORT["m2ts"] == {"hdmv_pgs_subtitle"}
    assert AVCHD_CONTAINERS == {"mts", "m2ts"}


def test_png_lossy_color_table():
    assert PNG_LOSSY_COLORS[1] == 256 and PNG_LOSSY_COLORS[9] == 16
    assert len(PNG_LOSSY_COLORS) == 9


def test_suffix_to_pil_format():
    assert SUFFIX_TO_PIL_FORMAT[".jpg"] == "JPEG"
    assert SUFFIX_TO_PIL_FORMAT[".jpeg"] == "JPEG"
    assert SUFFIX_TO_PIL_FORMAT[".heic"] == "HEIF"
    assert SUFFIX_TO_PIL_FORMAT[".tif"] == "TIFF"


def test_x264_preset_list():
    assert X264_PRESETS[0] == "ultrafast" and X264_PRESETS[-1] == "veryslow"
    assert "medium" in X264_PRESETS and len(X264_PRESETS) == 9


# -- Settings -----------------------------------------------------------------

def test_settings_defaults_match_v1():
    s = Settings()
    assert s.video_codec == "h264_nvenc"
    assert s.container == "keep"
    assert s.quality == "balanced"
    assert s.mode == "crf"
    assert s.target_bitrate == 8
    assert s.target_percent == 50
    assert s.custom_crf_enabled is False
    assert s.custom_crf == 23
    assert s.encoder_preset == "medium"
    assert s.audio_bitrate == 192
    assert s.max_height == 0
    assert s.image_out == "keep"
    assert s.image_quality == 95
    assert s.png_lossy == 0
    assert s.output_template == ""
    assert s.video_workers == 3
    assert s.image_workers == 16
    assert s.backup is False
    assert s.recursive is True
    assert s.skip_larger is True
    assert s.remove_metadata is False
    assert s.include_video is True
    assert s.include_image is True
    assert s.ext_filter == ""


def test_settings_coerces_plain_strings_to_enums():
    s = Settings(video_codec="libx264", container="mkv", quality="high",
                 mode="bitrate", image_out="webp")
    assert isinstance(s.video_codec, VideoCodec)
    assert isinstance(s.container, Container)
    assert isinstance(s.image_out, ImageOutput)
    assert s.image_out is ImageOutput.WEBP


@pytest.mark.parametrize("kwargs", [
    dict(target_bitrate=0), dict(target_bitrate=101),
    dict(target_percent=4), dict(target_percent=101),
    dict(custom_crf=-1), dict(custom_crf=64),
    dict(audio_bitrate=31), dict(audio_bitrate=513),
    dict(max_height=-1), dict(max_height=2161),
    dict(image_quality=0), dict(image_quality=101),
    dict(png_lossy=-1), dict(png_lossy=10),
    dict(video_workers=0), dict(video_workers=9),
    dict(image_workers=0), dict(image_workers=33),
    dict(encoder_preset="bogus"),
])
def test_settings_rejects_out_of_range(kwargs):
    with pytest.raises(ValueError):
        Settings(**kwargs)


def test_settings_boundary_values_accepted():
    s = Settings(target_bitrate=100, target_percent=5, custom_crf=0,
                 audio_bitrate=32, max_height=2160, image_quality=1,
                 png_lossy=9, video_workers=1, image_workers=32,
                 encoder_preset="veryslow")
    assert s.max_height == 2160


def test_settings_rejects_bad_enums():
    with pytest.raises(ValueError):
        Settings(video_codec="libx999")
    with pytest.raises(ValueError):
        Settings(container="avi")
    with pytest.raises(ValueError):
        Settings(mode="turbo")


def test_settings_rejects_bad_template():
    with pytest.raises(ValueError):
        Settings(output_template="{bogus}")
    with pytest.raises(ValueError):
        Settings(output_template="{stem")
    Settings(output_template="{stem}_small.{ext}")  # fine


def test_settings_is_frozen():
    s = Settings()
    with pytest.raises(Exception):
        s.quality = QualityPreset.HIGH  # type: ignore[misc]


def test_settings_roundtrip_via_json():
    s = Settings(video_codec="hevc_nvenc", container="mkv",
                 quality="smallest", mode="percent", target_percent=70,
                 output_template="{stem}_small.{ext}", backup=True,
                 skip_larger=False, png_lossy=5, ext_filter=".png,.jpg",
                 video_workers=5, image_workers=24)
    payload = json.loads(s.to_json())
    assert payload["video_codec"] == "hevc_nvenc"      # JSON-safe strings
    assert payload["ext_filter"] == ".png,.jpg"
    s2 = Settings.from_dict(payload)
    assert s2 == s


def test_settings_from_dict_rejects_unknown_key():
    with pytest.raises(ValueError, match="unknown settings keys"):
        Settings.from_dict({"quality": "high", "nope": 1})


def test_settings_ext_allowlist():
    assert Settings().ext_allowlist is None
    assert Settings(ext_filter="  ").ext_allowlist is None
    assert Settings(ext_filter=".PNG, .jpg").ext_allowlist == {".png", ".jpg"}


# -- MediaItem / MediaInfo / RunResult ----------------------------------------

def test_media_item_kind_coercion_and_final_path():
    item = MediaItem(path=Path("/a/b.mp4"), kind="video", size=10)
    assert isinstance(item.kind, MediaKind)
    assert item.status is ItemStatus.PENDING
    assert item.final_path == Path("/a/b.mp4")
    item.out_path = Path("/a/b.mkv")
    assert item.final_path == Path("/a/b.mkv")
    assert item.path == Path("/a/b.mp4")  # source never mutated


def test_media_item_status_coercion():
    item = MediaItem(path=Path("/a.png"), kind="image", size=1, status="done")
    assert item.status is ItemStatus.DONE


def test_media_info_defaults_and_frozen():
    info = MediaInfo()
    assert info.video_codec is None and info.interlaced is False
    assert info.subtitle_codecs == ()
    with pytest.raises(Exception):
        info.audio_codec = "aac"  # type: ignore[misc]


def test_run_result_defaults():
    r = RunResult()
    assert r.total == 0 and r.failed_files == [] and r.stats == []
    r2 = RunResult()
    r2.failed_files.append("x")
    assert r.failed_files == []  # no shared mutable default
